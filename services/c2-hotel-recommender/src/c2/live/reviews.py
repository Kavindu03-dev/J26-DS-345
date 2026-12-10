"""
Guest reviews for recommended hotels that Component 1 has not checked yet (added 2026-12-09).

The master data of the reviews is Component 1's: its hotel list (hotels_seed.csv), its master review dataset and
its trusted results for C2 (c2_hotels.json). Collecting and checking reviews stays Component 1's job; C2 only asks
for it, in two cases:

  1. C2 recommends a hotel that has no Component 1 record (a new hotel of the weekly data, or one the live search
     found): C2 asks Component 1 to collect that hotel's reviews NOW with its own scraper and check them with its own
     trust engine (Component 1's live_update.py --booking-id). This runs in the background, one hotel at a time,
     so C2's answer is never slower. Component 1 adds the hotel to c2_hotels.json, which C2 reads again for every
     request: from the NEXT request on, the hotel is ranked with its trusted reviews.
  2. Once for every weekly export: the export's new hotels are added to Component 1's hotel list, without reviews
     yet (live_update.py --add-hotels); their reviews come when they are recommended, or with Component 1's next
     full run.

Limits (settings.py): at most LIVE_REVIEWS_PER_REQUEST hotels of one answer, LIVE_REVIEWS_PER_HOUR hotels an hour
(Booking.com must not be asked too often), a hotel is tried again only after LIVE_REVIEWS_RETRY_DAYS days. When
Booking.com shows its bot page (CAPTCHA / 403), nothing more is asked for LIVE_REVIEWS_BLOCK_PAUSE_MIN minutes.
Every job is written to <live folder>/review_collection.csv (C2's own record; Component 1 keeps its own too).

On when Component 1's live_update.py is in the team repo, C2 reads Component 1's own c2_hotels.json (C1_MODE=file)
and the live search is on. C2_LIVE_REVIEWS=0 switches it off (the tests do), =1 forces it on.
"""
import csv
import json
import os
import subprocess
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import settings

LEDGER_FIELDS = ["time_utc", "job", "booking_hotel_id", "hotel_name", "state", "c1_status", "trusted_reviews",
                 "suspicious_reviews", "new_hotels", "seconds", "note"]
# Component 1's answers (live_update.py) -> C2's state of the hotel
DONE_OK = {"added", "updated", "unchanged", "kept_other_record"}
NOTHING_TO_READ = {"no_english_reviews", "no_reviews", "unknown_hotel", "no_booking_id", "no_profile"}
# columns of C2's hotel list that Component 1's hotel list uses (add_c2_hotels.seed_row)
HOTEL_COLUMNS = ["booking_hotel_id", "hotel_name", "latitude", "longitude", "address_region", "town",
                 "destination_cluster", "district", "province", "star_rating", "page_rating", "page_review_count"]

SENTENCES = {
    "queued": "Component 1 will collect and check this hotel's guest reviews in the next few minutes; your next "
              "search uses them.",
    "collecting": "Component 1 is collecting and checking this hotel's guest reviews now; your next search uses them.",
    "done": "Component 1 has just checked this hotel's guest reviews; your next search uses them.",
    "no_reviews": "Booking.com shows no written English guest reviews for this hotel yet.",
    "failed": "This hotel's guest reviews could not be collected this time; they will be tried again later.",
    "waiting": "This hotel's guest reviews will be collected after the hotels already waiting.",
    "paused": "Booking.com is not answering review requests right now; this hotel's guest reviews will be collected "
              "later.",
}


def _now():
    return datetime.now(timezone.utc)


_sleep = time.sleep                     # (the tests replace it)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text):
    try:
        return datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def run_c1(args, c1_dir, python, timeout):
    """Run Component 1's live_update.py; returns its result (the RESULT_JSON line) as a dict."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        p = subprocess.run([python, "live_update.py", *args], cwd=c1_dir, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return {"status": "error", "note": f"Component 1's live update took longer than {timeout} s and was stopped."}
    except OSError as e:
        return {"status": "error", "note": f"Component 1's live update could not start ({e})."}
    text = p.stdout.decode("utf-8", errors="replace")
    for line in reversed(text.splitlines()):
        if line.startswith("RESULT_JSON "):
            try:
                return json.loads(line[len("RESULT_JSON "):])
            except ValueError:
                break
    last = " | ".join([ln for ln in text.splitlines() if ln.strip()][-3:])
    return {"status": "error", "note": f"Component 1's live update stopped (exit {p.returncode}): {last[-300:]}"}


class ReviewCollector:
    """A queue of Component 1 jobs and one background worker. `runner(args) -> dict` runs Component 1 (the tests pass
    a stand-in); `clock() -> datetime` gives the time."""

    def __init__(self, live_dir, c1_dir=None, python=None, runner=None, clock=_now,
                 per_request=None, per_hour=None, retry_days=None, timeout=None):
        self.live_dir = Path(live_dir)
        self.c1_dir = Path(c1_dir or settings.c1_dir())
        self.python = python or settings.c1_python()
        self.per_request = per_request or settings.LIVE_REVIEWS_PER_REQUEST
        self.per_hour = per_hour or settings.LIVE_REVIEWS_PER_HOUR
        self.retry_days = settings.LIVE_REVIEWS_RETRY_DAYS if retry_days is None else retry_days
        self.timeout = timeout or settings.LIVE_REVIEWS_TIMEOUT_S
        self.runner = runner or (lambda args: run_c1(args, self.c1_dir, self.python, self.timeout))
        self.clock = clock
        self.ledger = self.live_dir / "review_collection.csv"
        self.lock = threading.Lock()
        self.queue = deque()
        self.thread = None
        self.started = deque()                  # start times of hotel jobs in the last hour
        self.state = {}                         # booking id -> {"state", "time", "note", ...} (newest job)
        self.paused_until = None                # Booking.com showed its bot page: nothing is asked until then
        self.synced = set()                     # hotel lists already added to Component 1's hotel list
        self._load()

    # ---------- C2's own record of the jobs ----------
    def _load(self):
        if not self.ledger.exists():
            return
        with open(self.ledger, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("job") == "add_hotels" and r.get("state") == "done":
                    self.synced.add(r.get("note", "").split(" | ")[0])
                elif r.get("booking_hotel_id"):
                    self.state[r["booking_hotel_id"]] = {"state": r.get("state"), "time": _parse(r.get("time_utc")),
                                                         "c1_status": r.get("c1_status"), "note": r.get("note", "")}

    def _write(self, row):
        self.live_dir.mkdir(parents=True, exist_ok=True)
        is_new = not self.ledger.exists()
        with open(self.ledger, "a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as f:
            w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS, extrasaction="ignore")
            if is_new:
                w.writeheader()
            w.writerow(row)

    # ---------- what C2 asks for ----------
    def _wanted(self, hid, now):
        st = self.state.get(hid)
        if st is None:
            return True
        if st["state"] in ("queued", "collecting"):
            return False
        if st["state"] == "busy":               # Component 1 was busy with another update: soon again
            return st["time"] is None or now - st["time"] > timedelta(minutes=10)
        if st["state"] == "blocked":            # Booking.com's bot page: after the pause
            return st["time"] is None or now - st["time"] > timedelta(minutes=settings.LIVE_REVIEWS_BLOCK_PAUSE_MIN)
        days = 30 if st["state"] in ("done", "no_reviews") else self.retry_days
        return st["time"] is None or now - st["time"] > timedelta(days=days)

    def ask(self, hotels):
        """hotels = [(booking id, hotel row as a dict), ...] in rank order: recommended hotels WITHOUT a Component 1
        record. Up to per_request of them are queued. Returns {booking id: state} for the answer."""
        now = self.clock()
        answer = {}
        with self.lock:
            asked = 0
            paused = self.paused_until is not None and now < self.paused_until
            for hid, row in hotels:
                if paused and self._wanted(hid, now):
                    answer[hid] = "blocked"
                    continue
                if self._wanted(hid, now):
                    if asked >= self.per_request:
                        answer[hid] = "waiting"
                        continue
                    asked += 1
                    self.state[hid] = {"state": "queued", "time": now, "note": ""}
                    self.queue.append(("hotel", hid, {c: row.get(c) for c in HOTEL_COLUMNS if c in row}))
                answer[hid] = self.state[hid]["state"]
            self._start()
        return answer

    def sync_hotels(self, hotels_file):
        """Add the new hotels of C2's hotel list (hotels_booking.csv of the export) to Component 1's hotel list, once
        for every version of the file."""
        path = Path(hotels_file)
        if not path.is_file():
            return False
        key = f"{path.resolve()}@{int(path.stat().st_mtime)}"
        with self.lock:
            if key in self.synced or any(j[0] == "add_hotels" and j[1] == key for j in self.queue):
                return False
            self.queue.appendleft(("add_hotels", key, str(path)))
            self._start()
        return True

    def status(self):
        with self.lock:
            return {"queue": [j[1] for j in self.queue if j[0] == "hotel"],
                    "working": bool(self.thread and self.thread.is_alive()),
                    "hotels_last_hour": len(self.started), "per_hour": self.per_hour,
                    "paused_until": _iso(self.paused_until) if self.paused_until else None,
                    "states": {h: dict(s, time=_iso(s["time"]) if s.get("time") else None)
                               for h, s in self.state.items()}}

    # ---------- the background worker ----------
    def _start(self):
        if self.queue and not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._work, name="c1-review-collection", daemon=True)
            self.thread.start()

    def _wait_for_hour_limit(self):
        while True:
            now = self.clock()
            with self.lock:
                while self.started and now - self.started[0] > timedelta(hours=1):
                    self.started.popleft()
                if len(self.started) < self.per_hour:
                    self.started.append(now)
                    return
                wait = (self.started[0] + timedelta(hours=1) - now).total_seconds()
            _sleep(max(1.0, min(wait, 60.0)))

    def _work(self):
        while True:
            with self.lock:
                if not self.queue:
                    return
                job = self.queue.popleft()
            try:
                if job[0] == "add_hotels":
                    self._add_hotels(job[1], job[2])
                elif self.paused_until is not None and self.clock() < self.paused_until:
                    with self.lock:                                 # Booking.com's bot page: not now
                        self.state[job[1]] = {"state": "blocked", "time": self.clock(), "note": "paused"}
                else:
                    self._wait_for_hour_limit()
                    self._collect(job[1], job[2])
            except Exception as e:                                  # never stop the worker
                self._write({"time_utc": _iso(self.clock()), "job": job[0], "state": "failed",
                             "booking_hotel_id": job[1] if job[0] == "hotel" else "",
                             "note": f"{type(e).__name__}: {str(e)[:200]}"})
                if job[0] == "hotel":
                    with self.lock:
                        self.state[job[1]] = {"state": "failed", "time": self.clock(), "note": str(e)[:200]}

    def _add_hotels(self, key, path):
        started = time.time()
        out = self.runner(["--add-hotels", "--c2-hotels", path])
        ok = out.get("status") == "hotels_added"
        if ok:
            with self.lock:
                self.synced.add(key)
        self._write({"time_utc": _iso(self.clock()), "job": "add_hotels", "state": "done" if ok else "failed",
                     "c1_status": out.get("status"), "new_hotels": out.get("new_hotels"),
                     "seconds": round(time.time() - started),
                     "note": key + ("" if ok else " | " + str(out.get("note", ""))[:200])})

    def _collect(self, hid, row):
        started = time.time()
        with self.lock:
            self.state[hid] = {"state": "collecting", "time": self.clock(), "note": ""}
        fd, tmp = tempfile.mkstemp(prefix="c2_hotel_", suffix=".csv")
        try:
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(row))
                w.writeheader()
                w.writerow(row)
            out = self.runner(["--booking-id", hid, "--c2-hotels", tmp])
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        c1_status = out.get("status", "error")
        state = ("done" if c1_status in DONE_OK else "no_reviews" if c1_status in NOTHING_TO_READ
                 else c1_status if c1_status in ("busy", "blocked") else "failed")
        if state == "blocked":
            self.paused_until = self.clock() + timedelta(minutes=settings.LIVE_REVIEWS_BLOCK_PAUSE_MIN)
        note = " ".join(x for x in (out.get("collect_note"), out.get("note")) if x)
        with self.lock:
            self.state[hid] = {"state": state, "time": self.clock(), "c1_status": c1_status, "note": note}
        self._write({"time_utc": _iso(self.clock()), "job": "hotel", "booking_hotel_id": hid,
                     "hotel_name": row.get("hotel_name", ""), "state": state, "c1_status": c1_status,
                     "trusted_reviews": out.get("trusted_reviews"), "suspicious_reviews": out.get("suspicious_reviews"),
                     "seconds": round(time.time() - started), "note": note[:300]})


def answer_for(state):
    """What the answer says about a hotel's review collection ({"status", "sentence"}), or None."""
    if state in ("queued", "collecting", "waiting", "no_reviews", "failed"):
        return {"status": state, "sentence": SENTENCES[state]}
    if state == "done":
        return {"status": "done", "sentence": SENTENCES["done"]}
    if state == "busy":
        return {"status": "waiting", "sentence": SENTENCES["waiting"]}
    if state == "blocked":
        return {"status": "paused", "sentence": SENTENCES["paused"]}
    return None


_collector = None
_collector_lock = threading.Lock()


def get_collector(live_dir):
    """The one collector of this C2 process, or None when the live review collection is off."""
    global _collector
    if not settings.live_reviews_enabled():
        return None
    with _collector_lock:
        if _collector is None or _collector.live_dir != Path(live_dir):
            _collector = ReviewCollector(live_dir)
        return _collector


def set_collector(collector):
    """For the tests: use this collector (None = make a new one when needed)."""
    global _collector
    with _collector_lock:
        _collector = collector
