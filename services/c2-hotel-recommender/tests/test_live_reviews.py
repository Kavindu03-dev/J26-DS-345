"""Reviews of recommended hotels that Component 1 has not checked yet (src/c2/live/reviews.py). Component 1 is never
started here: a stand-in answers like its live_update.py."""
import csv
import json
import time
from datetime import datetime, timedelta, timezone

from src.c2 import settings
from src.c2.c1_client import FileC1
from src.c2.live import reviews
from src.c2.live.reviews import ReviewCollector, answer_for, set_collector
from src.c2.ranker import recommend
from tests.helpers import make_request


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class FakeC1:
    """Answers like Component 1's live_update.py and remembers what it was asked (and the hotel row it got)."""

    def __init__(self, answers=None):
        self.answers, self.calls, self.rows = answers or {}, [], {}

    def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "--add-hotels":
            return {"status": "hotels_added", "new_hotels": 3}
        hid, path = args[1], args[3]
        with open(path, encoding="utf-8-sig", newline="") as f:
            self.rows[hid] = next(csv.DictReader(f))
        return dict({"status": "added", "trusted_reviews": 20, "suspicious_reviews": 4}, **self.answers.get(hid, {}))


def finish(collector, timeout=10):
    """Wait until the background worker has done every job."""
    end = time.time() + timeout
    while time.time() < end:
        with collector.lock:
            idle = not collector.queue and not (collector.thread and collector.thread.is_alive())
        if idle:
            return
        time.sleep(0.02)
    raise AssertionError("the worker did not finish")


def hotel(hid):
    return hid, {"booking_hotel_id": hid, "hotel_name": hid.title(), "latitude": 7.29, "longitude": 80.63,
                 "town": "Kandy", "district": "Kandy", "province": "Central", "page_rating": 8.4,
                 "page_review_count": 120}


def ledger(collector):
    with open(collector.ledger, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_queue_limits_states_and_retry(tmp_path):
    clock = Clock()
    c1 = FakeC1({"h2": {"status": "no_english_reviews"}, "h3": {"status": "error", "note": "page did not load"}})
    col = ReviewCollector(tmp_path, c1_dir=tmp_path, python="python", runner=c1, clock=clock, per_request=3,
                          per_hour=50, retry_days=7)
    first = col.ask([hotel(h) for h in ("h1", "h2", "h3", "h4", "h5")])
    assert first == {"h1": "queued", "h2": "queued", "h3": "queued", "h4": "waiting", "h5": "waiting"}
    finish(col)
    assert [c[1] for c in c1.calls] == ["h1", "h2", "h3"]                 # one at a time, best-ranked first
    assert c1.rows["h1"]["booking_hotel_id"] == "h1" and c1.rows["h1"]["town"] == "Kandy"   # the hotel's row for C1
    states = {r["booking_hotel_id"]: r["state"] for r in ledger(col)}
    assert states == {"h1": "done", "h2": "no_reviews", "h3": "failed"}

    again = col.ask([hotel(h) for h in ("h1", "h2", "h3", "h4", "h5")])     # finished hotels are not asked again
    assert again == {"h1": "done", "h2": "no_reviews", "h3": "failed", "h4": "queued", "h5": "queued"}
    finish(col)
    clock.advance(8 * 24 * 3600)                                             # 8 days later: the failed one again
    assert col.ask([hotel("h1"), hotel("h3")]) == {"h1": "done", "h3": "queued"}
    finish(col)
    assert [c[1] for c in c1.calls] == ["h1", "h2", "h3", "h4", "h5", "h3"]

    restarted = ReviewCollector(tmp_path, c1_dir=tmp_path, python="python", runner=c1, clock=clock)
    assert restarted.ask([hotel("h1"), hotel("h2")]) == {"h1": "done", "h2": "no_reviews"}   # remembered


def test_busy_component1_is_asked_again_soon(tmp_path):
    clock = Clock()
    c1 = FakeC1({"h1": {"status": "busy"}})
    col = ReviewCollector(tmp_path, runner=c1, clock=clock, python="python", per_hour=50)
    col.ask([hotel("h1")])
    finish(col)
    assert col.ask([hotel("h1")]) == {"h1": "busy"} and answer_for("busy")["status"] == "waiting"
    clock.advance(11 * 60)
    assert col.ask([hotel("h1")]) == {"h1": "queued"}
    finish(col)


def test_bot_page_pauses_everything(tmp_path):
    clock = Clock()
    c1 = FakeC1({"h1": {"status": "blocked", "note": "Booking.com showed its bot page"}})
    col = ReviewCollector(tmp_path, runner=c1, clock=clock, python="python", per_request=3, per_hour=50)
    col.ask([hotel(h) for h in ("h1", "h2", "h3")])
    finish(col)
    assert [c[1] for c in c1.calls] == ["h1"]                             # h2, h3 not asked after the bot page
    assert col.ask([hotel("h4")]) == {"h4": "blocked"} and answer_for("blocked")["status"] == "paused"
    assert col.status()["paused_until"] is not None
    clock.advance((settings.LIVE_REVIEWS_BLOCK_PAUSE_MIN + 1) * 60)
    assert col.ask([hotel(h) for h in ("h1", "h2", "h4")]) == {"h1": "queued", "h2": "queued", "h4": "queued"}
    finish(col)


def test_hour_limit(tmp_path, monkeypatch):
    clock = Clock()
    started = []
    c1 = FakeC1()

    def runner(args):
        started.append(clock())
        return c1(args)

    monkeypatch.setattr(reviews, "_sleep", lambda s: clock.advance(s))    # waiting moves the made-up clock
    col = ReviewCollector(tmp_path, runner=runner, clock=clock, python="python", per_request=5, per_hour=2)
    col.ask([hotel(h) for h in ("h1", "h2", "h3")])
    finish(col)
    assert len(started) == 3 and started[2] - started[0] >= timedelta(hours=1)


def test_new_hotels_of_the_export_are_added_once(tmp_path):
    clock = Clock()
    c1 = FakeC1()
    hotels_file = tmp_path / "hotels_booking.csv"
    hotels_file.write_text("booking_hotel_id,hotel_name\nh1,H1\n", encoding="utf-8")
    col = ReviewCollector(tmp_path / "live", runner=c1, clock=clock, python="python")
    assert col.sync_hotels(hotels_file) is True
    finish(col)
    assert col.sync_hotels(hotels_file) is False
    assert c1.calls == [["--add-hotels", "--c2-hotels", str(hotels_file)]]
    again = ReviewCollector(tmp_path / "live", runner=c1, clock=clock, python="python")   # after a restart too
    assert again.sync_hotels(hotels_file) is False
    assert again.sync_hotels(tmp_path / "missing.csv") is False


def test_switch(monkeypatch, tmp_path):
    monkeypatch.setenv("C2_LIVE_REVIEWS", "0")
    assert settings.live_reviews_enabled() is False
    monkeypatch.setenv("C2_LIVE_REVIEWS", "1")
    assert settings.live_reviews_enabled() is True
    monkeypatch.delenv("C2_LIVE_REVIEWS")
    monkeypatch.setenv("C1_MODE", "file")
    c1_dir = tmp_path / "c1"
    (c1_dir / "data").mkdir(parents=True)
    (c1_dir / "data" / "c2_hotels.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("C1_DIR", str(c1_dir))
    monkeypatch.setenv("C1_FILE", str(c1_dir / "data" / "c2_hotels.json"))
    assert settings.live_reviews_enabled() is False                         # no live_update.py in Component 1
    (c1_dir / "live_update.py").write_text("", encoding="utf-8")
    assert settings.live_reviews_enabled() is True
    monkeypatch.setenv("C1_FILE", str(tmp_path / "another.json"))           # C2 reads another file: no use
    assert settings.live_reviews_enabled() is False


def test_answer_says_it_for_hotels_without_c1(data, tmp_path, monkeypatch):
    path = tmp_path / "c2_hotels.json"
    path.write_text(json.dumps({}), encoding="utf-8")                       # Component 1 has none of the hotels
    c1 = FakeC1()
    col = ReviewCollector(tmp_path / "live", runner=c1, python="python", per_request=2, per_hour=50)
    monkeypatch.setenv("C2_LIVE_REVIEWS", "1")
    set_collector(col)
    try:
        monkeypatch.setattr(data, "live_dir", tmp_path / "live")
        result = recommend(make_request(), top_k=4, data=data, c1=FileC1(str(path)))
        finish(col)
    finally:
        set_collector(None)
    ranked = result["results"][0]["ranked_hotels"]
    states = [h["review_collection"]["status"] for h in ranked]
    assert states[:2] == ["queued", "queued"] and set(states[2:]) == {"waiting"}
    assert "Component 1 will collect and check this hotel's guest reviews" in ranked[0]["explanation"]
    assert [c[1] for c in c1.calls if c[0] == "--booking-id"] == [h["hotel_id"] for h in ranked[:2]]

    # C1 dummy (no export file): nothing is asked
    monkeypatch.setenv("C1_MODE", "dummy")
    plain = recommend(make_request(), top_k=4, data=data)
    assert all("review_collection" not in h for h in plain["results"][0]["ranked_hotels"])
