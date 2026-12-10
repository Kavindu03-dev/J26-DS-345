"""
Live update of Component 1 for Component 2 (added 2026-12-09). Component 1's concept stays the same: its own
scraper, normalizer, trust engine and aspect scores, the same code as the full run, only for one hotel at a time.

Two jobs:
  1. ONE hotel's reviews - when Component 2 recommends a hotel that Component 1 has no reviews for yet:
        python live_update.py --booking-id cinnamon-red-colombo --c2-hotels "<Component 2's hotels_booking.csv>"
     step 1  scraper/live_hotel.py                             hotel list + its reviews + master dataset
     step 2  src/04_aggregation_alerts/06_live_hotel_update.py  trust check + aspect scores + c2_hotels.json
     Component 2 reads c2_hotels.json again for every request, so its next request already uses the reviews.
     --no-scrape: only reviews already in the raw files (e.g. collected by the full scraper, not exported yet).
  2. NEW HOTELS of Component 2's weekly data -> Component 1's hotel list (hotels_seed.csv), without reviews yet
     (their reviews are collected when Component 2 recommends them, or by the next full run):
        python live_update.py --add-hotels --c2-hotels "<Component 2's hotels_booking.csv>"
     = scraper/add_c2_hotels.py --append (it makes a backup of hotels_seed.csv first)

The steps run as separate programs because the scraper and the trust engine each have their own `src` package.
Only one live update runs at a time (data/processed/live/live_update.lock). Every job is written to
data/processed/live/live_updates.csv; the programs' own output goes to data/processed/live/live_update_<day>.log
(data/processed/ is not in git).
The last line printed is the result as JSON, starting with RESULT_JSON.
Do not run the full scraper at the same time: both write the scraper's checkpoint file.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
SCRAPER_DIR = ENGINE_DIR / "scraper"
LIVE_DIR = ENGINE_DIR / "data" / "processed" / "live"
LOG_DIR = LIVE_DIR                 # (data/processed/ is not in git)
LEDGER = LIVE_DIR / "live_updates.csv"
LOCK = LIVE_DIR / "live_update.lock"
LEDGER_FIELDS = ["time_utc", "job", "booking_hotel_id", "c1_hotel_id", "hotel_name", "status", "reviews_scraped",
                 "new_master_rows", "hotel_master_rows", "trusted_reviews", "suspicious_reviews", "new_hotels",
                 "seconds", "note"]
STALE_LOCK_S = 3600               # a lock older than this is left over from a stopped run
STEP_TIMEOUT_S = {"collect": 1800, "trust": 900, "add_hotels": 600}


class Busy(RuntimeError):
    pass


class Lock:
    """One live update at a time (a file that only one program can create)."""

    def __init__(self, path=LOCK, stale_s=STALE_LOCK_S):
        self.path, self.stale_s = Path(path), stale_s

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in (1, 2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}".encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    continue
                if attempt == 1 and age > self.stale_s:
                    try:
                        os.remove(self.path)
                    except OSError:
                        pass
                    continue
                raise Busy(f"Another live update is running ({self.path.name}, {age:.0f} s old).")
        raise Busy("Could not take the live update lock.")

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except OSError:
            pass


def run_step(name, cmd, cwd, log_file):
    """Run one step as its own program; its output goes to the log. Returns (result dict or None, output text)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    started = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=STEP_TIMEOUT_S[name])
        text, code = p.stdout.decode("utf-8", errors="replace"), p.returncode
    except subprocess.TimeoutExpired as e:
        text, code = (e.stdout or b"").decode("utf-8", errors="replace") + f"\n[timeout after {e.timeout} s]", -1
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} {name}: {' '.join(map(str, cmd))}\n{text}\n"
                f"===== exit {code}, {time.time() - started:.0f} s\n")
    result = None
    for line in reversed(text.splitlines()):
        if line.startswith("RESULT_JSON "):
            try:
                result = json.loads(line[len("RESULT_JSON "):])
            except ValueError:
                pass
            break
    if result is None:
        last = [ln for ln in text.splitlines() if ln.strip()][-3:]
        result = {"status": "error", "note": f"{name} step stopped (exit {code}): " + " | ".join(last)[-400:]}
    return result, text


def write_ledger(row, ledger=LEDGER):
    ledger.parent.mkdir(parents=True, exist_ok=True)
    is_new = not ledger.exists()
    with open(ledger, "a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS, extrasaction="ignore")
        if is_new:
            w.writeheader()
        w.writerow(row)


def collect_hotel(bid, c2_hotels, max_reviews=None, show_browser=False, scrape=True, python=sys.executable,
                  log_file=None):
    log_file = log_file or LOG_DIR / f"live_update_{datetime.now():%Y-%m-%d}.log"
    cmd = [python, "live_hotel.py", "--booking-id", bid]
    if c2_hotels:
        cmd += ["--c2-hotels", str(Path(c2_hotels).resolve())]
    if max_reviews:
        cmd += ["--max-reviews", str(max_reviews)]
    if show_browser:
        cmd.append("--show-browser")
    if not scrape:
        cmd.append("--no-scrape")
    out, _ = run_step("collect", cmd, SCRAPER_DIR, log_file)
    out.setdefault("booking_hotel_id", bid)
    if out.get("status") != "collected":
        return out
    second, _ = run_step("trust", [python, str(Path("src") / "04_aggregation_alerts" / "06_live_hotel_update.py"),
                                   "--rows-file", out["rows_file"], "--c1-hotel-id", out["c1_hotel_id"],
                                   "--booking-id", bid], ENGINE_DIR, log_file)
    merged = dict(out)
    merged.update(second)                     # the trust step's status, counts and note
    merged.update({k: out[k] for k in ("hotel_name", "hotel_url", "added_to_seed", "reviews_scraped", "raw_rows",
                                       "new_master_rows", "hotel_master_rows", "skipped_non_english") if k in out})
    merged["collect_note"] = out.get("note", "")
    return merged


def add_hotels(c2_hotels, python=sys.executable, log_file=None):
    log_file = log_file or LOG_DIR / f"live_update_{datetime.now():%Y-%m-%d}.log"
    cmd = [python, "add_c2_hotels.py", "--c2-hotels", str(Path(c2_hotels).resolve()), "--append"]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    p = subprocess.run(cmd, cwd=SCRAPER_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=STEP_TIMEOUT_S["add_hotels"])
    text = p.stdout.decode("utf-8", errors="replace")
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} add_hotels: {' '.join(cmd)}\n{text}\n===== exit {p.returncode}\n")
    m = re.search(r"\| new: (\d+)", text)
    if p.returncode != 0 or not m:
        return {"status": "error", "note": " | ".join(text.strip().splitlines()[-3:])[-400:]}
    return {"status": "hotels_added", "new_hotels": int(m.group(1)), "c2_hotels_file": str(c2_hotels)}


def main():
    ap = argparse.ArgumentParser(description="Live update of Component 1 for Component 2 (one hotel, or new hotels)")
    ap.add_argument("--booking-id", help="collect this hotel's reviews (its Booking.com id)")
    ap.add_argument("--add-hotels", action="store_true", help="add the new hotels of --c2-hotels to hotels_seed.csv")
    ap.add_argument("--c2-hotels", help="Component 2's hotels_booking.csv (or a file with just the one hotel)")
    ap.add_argument("--max-reviews", type=int, default=None, help="reviews per hotel (default: as the full run, 50)")
    ap.add_argument("--show-browser", action="store_true")
    ap.add_argument("--no-scrape", action="store_true",
                    help="do not open Booking.com: only use reviews already in the raw files (e.g. collected by the "
                         "full scraper but not exported yet)")
    a = ap.parse_args()
    if bool(a.booking_id) == bool(a.add_hotels):
        ap.error("give --booking-id <id> or --add-hotels")
    if a.add_hotels and not a.c2_hotels:
        ap.error("--add-hotels needs --c2-hotels")

    started = time.time()
    job = "add_hotels" if a.add_hotels else "hotel_reviews"
    try:
        with Lock():
            out = add_hotels(a.c2_hotels) if a.add_hotels else \
                collect_hotel(a.booking_id, a.c2_hotels, a.max_reviews, a.show_browser, scrape=not a.no_scrape)
    except Busy as e:
        print("RESULT_JSON " + json.dumps({"status": "busy", "note": str(e)}))
        sys.exit(3)
    out["seconds"] = round(time.time() - started)
    note = " ".join(x for x in (out.get("collect_note"), out.get("note")) if x)
    write_ledger(dict(out, job=job, note=note, time_utc=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    print("RESULT_JSON " + json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
