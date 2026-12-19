"""
Tests for the live update of ONE hotel for Component 2 (added 2026-12-09): live_update.py, scraper/live_hotel.py,
src/04_aggregation_alerts/06_live_hotel_update.py. Component 1's concept is unchanged: the live update runs the same
normalizer, trust engine, aspect scores and export as the full run, only for one hotel.
The main test checks exactly that: a hotel added live gets the same results as a full run of all the stages.
Everything runs in a copy of the engine in a temporary folder (the real data files are not touched).
"""

import csv
import gzip
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

SEED_FIELDS = ["hotel_id", "hotel_name", "hotel_url", "latitude", "longitude", "address_street", "city", "district",
               "province", "property_type", "star_rating", "price_tier", "avg_price_per_night", "amenities",
               "platform_overall_rating", "platform_total_reviews_count"]
RAW_FIELDS = ["hotel_id", "hotel_name", "hotel_url", "review_id", "source_platform", "review_date", "rating_score",
              "review_title", "positive_text", "negative_text", "review_text", "author_id", "author_country",
              "author_total_reviews", "is_verified_stay", "traveler_type", "room_type"]
C2_FIELDS = ["booking_hotel_id", "hotel_name", "latitude", "longitude", "address_region", "town", "district",
             "province", "page_rating", "page_review_count"]

TEXTS = [
    "The room was very clean and the staff were friendly and helpful. Breakfast had fresh fruit and good coffee.",
    "Great location close to the beach and the old fort. The wifi was slow in the evening but the pool was lovely.",
    "We stayed three nights with our children. The food at the restaurant was tasty and the rooms were spacious.",
    "The bed was comfortable and the air conditioning worked well. Staff at the front desk helped us book a tour.",
    "Noisy road outside at night and the bathroom was a little old, but the hosts were kind and the price was fair.",
    "Lovely garden and a quiet room. The breakfast was excellent and the manager gave us good advice on trains.",
]
A_URL = "https://www.booking.com/hotel/lk/test-old-hotel-galle.html"
N_ID = "test-new-hotel-galle"
N_URL = f"https://www.booking.com/hotel/lk/{N_ID}.html"


def _write(path, rows, fields, bom=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _read(path, opener=open):
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _reviews(hotel_id, name, url, prefix, n):
    return [{"hotel_id": hotel_id, "hotel_name": name, "hotel_url": url, "review_id": f"{prefix}{i}",
             "source_platform": "Booking.com", "review_date": f"Reviewed: {10 + i} March 2026",
             "rating_score": str(7 + i % 3), "review_title": "Good stay", "positive_text": TEXTS[i % len(TEXTS)],
             "negative_text": "", "review_text": "", "author_id": f"guest{prefix}{i}", "author_country": "Germany",
             "author_total_reviews": str(i + 1), "is_verified_stay": "True", "traveler_type": "Couple",
             "room_type": "Double Room"} for i in range(n)]


def _engine(tmp):
    """A copy of the engine's code with a small made-up dataset: hotel A (in the seed file, sampled). Hotels N and
    "third" are only in Component 2's hotel list (c2_hotels.csv)."""
    eng = tmp / "engine"
    skip = shutil.ignore_patterns("data", "__pycache__", ".pytest_cache")
    for d in ("scraper", "src", "models"):
        if (ROOT / d).exists():
            shutil.copytree(ROOT / d, eng / d, ignore=skip)
    shutil.copy2(ROOT / "live_update.py", eng / "live_update.py")
    data = eng / "data"
    for d in ("raw", "processed", "checkpoints", "logs"):
        (data / d).mkdir(parents=True, exist_ok=True)
    a = {"hotel_id": "HTL_GAL_TESTOLDH_0001", "hotel_name": "Test Old Hotel Galle", "hotel_url": A_URL,
         "latitude": "6.03", "longitude": "80.21", "address_street": "Galle Fort", "city": "Galle Fort",
         "district": "Galle", "province": "Southern", "property_type": "Hotel", "star_rating": "3.0",
         "price_tier": "Mid-Range", "avg_price_per_night": "55.0", "amenities": "Free Wi-Fi",
         "platform_overall_rating": "8.6", "platform_total_reviews_count": "120"}
    _write(data / "raw" / "hotels_seed.csv", [a], SEED_FIELDS)
    _write(data / "raw" / "reviews_raw_booking_random.csv", _reviews(a["hotel_id"], a["hotel_name"], A_URL, "a", 5),
           RAW_FIELDS)
    json.dump({"completed_hotels": [], "random_sample_hotels": [A_URL]},
              open(data / "checkpoints" / "scraper_state.json", "w"))
    _write(eng / "c2_hotels.csv", [
        {"booking_hotel_id": N_ID, "hotel_name": "Test New Hotel Galle", "latitude": "6.0275", "longitude": "80.217",
         "address_region": "Galle Fort, Galle", "town": "Galle Fort", "district": "Galle", "province": "Southern",
         "page_rating": "9.1", "page_review_count": "321"},
        {"booking_hotel_id": "test-third-hotel", "hotel_name": "Test Third Hotel", "latitude": "6.04",
         "longitude": "80.22", "address_region": "", "town": "Galle", "district": "Galle", "province": "Southern",
         "page_rating": "8.0", "page_review_count": "50"}], C2_FIELDS)
    return eng


def _run(cmd, cwd, ok=True):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    if ok:
        assert p.returncode == 0, (p.stdout[-1500:], p.stderr[-2500:])
    return p


def _result(p):
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("RESULT_JSON ")][-1]
    return json.loads(line[len("RESULT_JSON "):])


def _full_run(eng):
    """The full run of Component 1: export (normalizer), stage 04, stage 05."""
    _run([PY, "-c", "from src.processing.normalizer import normalize_and_export_dataset as n; n()"], eng / "scraper")
    _run([PY, "src/04_aggregation_alerts/04_batch_precompute_profiles.py"], eng)
    _run([PY, "src/04_aggregation_alerts/05_export_c2_inputs.py"], eng)


def _no_time(d):
    return {k: v for k, v in d.items() if k != "last_updated"}


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    eng = _engine(tmp_path_factory.mktemp("live"))
    _full_run(eng)                                   # Component 1's results before: hotel A only
    return eng


def test_live_update_adds_the_hotel(engine):
    hotels_before = json.load(open(engine / "data" / "c2_hotels.json"))
    assert N_ID not in hotels_before and "test-old-hotel-galle" in hotels_before
    # 1. the weekly job: Component 2's new hotels -> the hotel list (no reviews yet)
    out = _result(_run([PY, "live_update.py", "--add-hotels", "--c2-hotels", "c2_hotels.csv"], engine))
    assert out["status"] == "hotels_added" and out["new_hotels"] == 2
    assert _result(_run([PY, "live_update.py", "--add-hotels", "--c2-hotels", "c2_hotels.csv"], engine))["new_hotels"] == 0
    seed = _read(engine / "data" / "raw" / "hotels_seed.csv")
    n_seed = next(r for r in seed if r["hotel_url"] == N_URL)
    # 2. the scraper collects hotel N's reviews (as the real one writes them: the seed's hotel_id, marked as sampled)
    with open(engine / "data" / "raw" / "reviews_raw_booking_random.csv", "a", encoding="utf-8", newline="") as f:
        csv.DictWriter(f, fieldnames=RAW_FIELDS).writerows(_reviews(n_seed["hotel_id"], n_seed["hotel_name"], N_URL, "n", 6))
    state = json.load(open(engine / "data" / "checkpoints" / "scraper_state.json"))
    state["random_sample_hotels"].append(N_URL)
    json.dump(state, open(engine / "data" / "checkpoints" / "scraper_state.json", "w"))
    # 3. the live update of hotel N (--no-scrape: its reviews are already collected)
    p = _run([PY, "live_update.py", "--booking-id", N_ID, "--c2-hotels", "c2_hotels.csv", "--no-scrape"], engine)
    out = _result(p)
    assert out["status"] == "added" and out["added_to_seed"] is False and out["c1_hotel_id"] == n_seed["hotel_id"]
    assert out["new_master_rows"] == 6 and out["trusted_reviews"] + out["suspicious_reviews"] == 6
    hotels = json.load(open(engine / "data" / "c2_hotels.json"))
    assert N_ID in hotels and hotels["test-old-hotel-galle"] == hotels_before["test-old-hotel-galle"]
    assert hotels[N_ID]["c1_hotel_id"] == out["c1_hotel_id"]
    trusted = _read(engine / "data" / "processed" / "c2_trusted_reviews.csv.gz", gzip.open)
    assert sum(r["booking_hotel_id"] == N_ID for r in trusted) == out["trusted_reviews"]
    assert all(r["review_id"] != "review_id" for r in trusted)          # no second header row
    ledger = _read(engine / "data" / "processed" / "live" / "live_updates.csv")
    assert ledger[-1]["status"] == "added" and ledger[-1]["booking_hotel_id"] == N_ID
    assert not (engine / "data" / "processed" / "live" / "live_update.lock").exists()

    # the same hotel again: nothing new, nothing rewritten
    before = (engine / "data" / "c2_hotels.json").read_bytes()
    again = _result(_run([PY, "live_update.py", "--booking-id", N_ID, "--no-scrape"], engine))
    assert again["status"] == "unchanged" and again["new_master_rows"] == 0
    assert (engine / "data" / "c2_hotels.json").read_bytes() == before

    # Component 1's concept unchanged: a full run of all the stages gives the same results for every hotel
    live = {"hotels": hotels, "profiles": json.load(open(engine / "data" / "hotel_aspect_profiles.json")),
            "trusted": sorted(map(json.dumps, trusted)),
            "enriched": sorted(map(json.dumps, _read(engine / "data" / "processed" / "reviews_enriched.csv")))}
    _full_run(engine)
    full_trusted = _read(engine / "data" / "processed" / "c2_trusted_reviews.csv.gz", gzip.open)
    assert {k: _no_time(v) for k, v in json.load(open(engine / "data" / "c2_hotels.json")).items()} == \
        {k: _no_time(v) for k, v in live["hotels"].items()}
    assert {k: _no_time(v) for k, v in json.load(open(engine / "data" / "hotel_aspect_profiles.json")).items()} == \
        {k: _no_time(v) for k, v in live["profiles"].items()}
    assert sorted(map(json.dumps, full_trusted)) == live["trusted"]
    assert sorted(map(json.dumps, _read(engine / "data" / "processed" / "reviews_enriched.csv"))) == live["enriched"]


def test_one_update_at_a_time(engine):
    lock = engine / "data" / "processed" / "live" / "live_update.lock"
    lock.write_text("1 test")
    try:
        p = _run([PY, "live_update.py", "--booking-id", N_ID, "--no-scrape"], engine, ok=False)
        assert p.returncode == 3 and _result(p)["status"] == "busy"
    finally:
        lock.unlink()
    assert _result(_run([PY, "live_update.py", "--booking-id", "not-a-hotel", "--c2-hotels", "c2_hotels.csv",
                         "--no-scrape"], engine))["status"] == "unknown_hotel"


def test_collect_statuses_and_only_this_hotel(tmp_path):
    """live_hotel.run with a stand-in for the Booking.com scraper (page not loaded / no English reviews / bot page);
    Booking.com's 403 bot page is not taken as "0 reviews"; the scraper opens nothing when the hotel asked for is not
    in the seed file (only_urls)."""
    eng = _engine(tmp_path)
    script = textwrap.dedent("""
        import json
        import live_hotel as lh
        calls = []
        def nothing(n, headless, url):          # page did not load: the hotel is not marked as sampled
            calls.append(url); return 0
        st = json.load(open(lh.CHECKPOINT_FILE)); st["random_sample_hotels"] = []; json.dump(st, open(lh.CHECKPOINT_FILE, "w"))
        a = lh.run("test-third-hotel", "../c2_hotels.csv", scraper=nothing)
        def none_english(n, headless, url):     # sampled, but no English reviews
            st = json.load(open(lh.CHECKPOINT_FILE)); st["random_sample_hotels"].append(url)
            json.dump(st, open(lh.CHECKPOINT_FILE, "w")); return 0
        b = lh.run("test-third-hotel", "../c2_hotels.csv", scraper=none_english)
        d = lh.run("test-third-hotel", "../c2_hotels.csv", scraper=nothing)   # sampled, none saved: sampled again
        st = json.load(open(lh.CHECKPOINT_FILE)); st["random_sample_hotels"] = []; json.dump(st, open(lh.CHECKPOINT_FILE, "w"))
        c = lh.run("test-third-hotel", "../c2_hotels.csv", scraper=lambda n, headless, url: (0, True))   # bot page
        class Page:
            url = "https://www.booking.com/hotel/lk/x.html"
            def __init__(self, title, text): self._t, self._x = title, text
            def title(self): return self._t
            def content(self): return self._x
        from src.extractors.booking_extractor import BookingReviewExtractor as B
        bot = [B._blocked_page(Page("403 Access Forbidden", "You have been detected as a robot")),
               B._blocked_page(Page("Hotel X, Galle", "<html>Guest reviews</html>"))]
        from src.extractors.booking_extractor import BookingReviewExtractor
        got = BookingReviewExtractor(output_file=lh.REVIEWS_BOOKING_RANDOM_FILE).extract_all(
            random_sample=True, only_urls=["https://www.booking.com/hotel/lk/not-in-the-seed.html"])
        import src.extractors.booking_extractor as be
        class NoBrowser(Exception): pass
        def no_browser():
            raise NoBrowser()
        be.sync_playwright = no_browser          # reaching the browser = the hotel was picked
        st = json.load(open(lh.CHECKPOINT_FILE))
        st["random_sample_hotels"] = ["https://www.booking.com/hotel/lk/test-old-hotel-galle.html"]
        json.dump(st, open(lh.CHECKPOINT_FILE, "w"))
        try:
            BookingReviewExtractor(output_file=lh.REVIEWS_BOOKING_RANDOM_FILE).extract_all(
                random_sample=True, only_urls=["https://www.booking.com/hotel/lk/test-old-hotel-galle.html"])
            picked_again = False
        except NoBrowser:
            picked_again = True
        print(json.dumps({"a": a["status"], "b": b["status"], "c": c["status"], "c_sampled": c["sampled"],
                          "d": d["status"],
                          "bot": bot, "calls": calls, "seeded": a["added_to_seed"],
                          "seeded_again": b["added_to_seed"], "got": got, "picked_again": picked_again}))
    """)
    p = _run([PY, "-c", script], eng / "scraper")
    r = json.loads(p.stdout.strip().splitlines()[-1])
    assert r["a"] == "not_collected" and r["b"] == "no_english_reviews"
    assert r["c"] == "blocked" and r["c_sampled"] is False and r["bot"] == [True, False]
    assert r["d"] == "no_english_reviews"
    assert r["calls"] == ["https://www.booking.com/hotel/lk/test-third-hotel.html"] * 2
    assert r["seeded"] is True and r["seeded_again"] is False
    seed = _read(eng / "data" / "raw" / "hotels_seed.csv")
    assert [r["hotel_url"] for r in seed] == [A_URL, "https://www.booking.com/hotel/lk/test-third-hotel.html"]
    assert list((eng / "data" / "raw").glob("hotels_seed_backup_live_*.csv"))      # backup before the first addition
    assert r["got"] == 0 and r["picked_again"] is True       # hotel A is on the done-list, asked for by name
