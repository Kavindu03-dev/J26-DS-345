"""
Live update, step 1 of 2: collect the reviews of ONE hotel and add them to the master research dataset.
Added 2026-12-09 for Component 2: when it recommends a hotel that Component 1 has no reviews for yet, Component 1's
own scraper collects that hotel's reviews now, instead of waiting for the next full run.

It uses the same parts as the full run, only for one hotel:
  1. hotels_seed.csv      the hotel is added if it is not there yet (same columns as add_c2_hotels.py; a backup of
                          the seed file is made once a day, before the first live addition)
  2. random sample        the Booking.com review scraper with --random-sample, only for this hotel
                          (booking_extractor.py, only_urls) -> data/raw/reviews_raw_booking_random.csv
  3. normalizer           the hotel's raw reviews are unified with the SAME function as the full export
                          (normalizer.unify_review_row) and only the new ones are appended to
                          data/processed/research_dataset_unified.csv
The hotel's rows of the master dataset are also written to data/processed/live/<booking id>_reviews.csv for step 2
(src/04_aggregation_alerts/06_live_hotel_update.py: trust check, aspect scores, export for Component 2).

Nothing is removed or rewritten: the next full run (scraper_main.py --phase export, stage 04, stage 05) makes the
same files again from the raw files, which now include this hotel. reviews_by_hotel.json is only made by the full run.

Normally started by ../live_update.py (both steps). Run alone from services/c1-review-engine/scraper/:
    python live_hotel.py --booking-id cinnamon-red-colombo --c2-hotels "<Component 2's hotels_booking.csv>"
The last line printed is the result as JSON, starting with RESULT_JSON.
"""

import argparse
import csv
import json
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import (  # noqa: E402
    CHECKPOINT_FILE, HOTEL_ENTITY_FIELDS, HOTELS_SEED_FILE, MASTER_DATASET_FILE, PROCESSED_DIR,
    RESEARCH_DATASET_FIELDS, REVIEWS_BOOKING_FILE, REVIEWS_BOOKING_RANDOM_FILE, REVIEWS_GOOGLEMAPS_FILE,
    REVIEWS_TRIPADVISOR_FILE,
)
from src.processing.normalizer import (  # noqa: E402
    load_booking_score_fixes, load_hotel_entities_map, unify_review_row,
)
from src.utils import clean_text  # noqa: E402
from add_c2_hotels import booking_id, read_csv, seed_row  # noqa: E402

LIVE_DIR = PROCESSED_DIR / "live"
DEFAULT_MAX_REVIEWS = 50          # the same random sample per hotel as the full run (--random-sample --max-reviews 50)

# the same files, in the same order, as normalize_and_export_dataset()
RAW_FILES = [
    ("Booking.com (random sample)", REVIEWS_BOOKING_RANDOM_FILE),
    ("Booking.com", REVIEWS_BOOKING_FILE),
    ("TripAdvisor", REVIEWS_TRIPADVISOR_FILE),
    ("Google Maps", REVIEWS_GOOGLEMAPS_FILE),
]


def _big_fields():
    csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


def _ends_with_newline(path):
    """Does the file end with a line end? (reads only the last byte; the master dataset is about 100 MB)"""
    with open(path, "rb") as f:
        f.seek(0, 2)
        if f.tell() == 0:
            return True
        f.seek(-1, 2)
        return f.read(1) == b"\n"


def find_c2_hotel(c2_hotels_file, bid):
    """The hotel's row in Component 2's hotel list (hotels_booking.csv columns), or None."""
    for row in read_csv(Path(c2_hotels_file)):
        if row.get("booking_hotel_id") == bid:
            return row
    return None


def find_in_seed(bid, seed_file=HOTELS_SEED_FILE):
    """The hotel's row in hotels_seed.csv (same Booking.com id in hotel_url), or None."""
    for row in read_csv(seed_file):
        if booking_id(row.get("hotel_url")) == bid:
            return row
    return None


def add_to_seed(c2_row, seed_file=HOTELS_SEED_FILE, today=None):
    """Append the hotel to hotels_seed.csv (the same row add_c2_hotels.py --append would add). Returns the row."""
    seed = read_csv(seed_file)
    row = seed_row(c2_row, {r.get("hotel_id") for r in seed})
    if seed_file.exists():
        backup = seed_file.with_name(f"hotels_seed_backup_live_{(today or datetime.now()):%Y%m%d}.csv")
        if not backup.exists():                       # one backup a day, before the first live addition
            shutil.copy2(seed_file, backup)
        if not _ends_with_newline(seed_file):
            with open(seed_file, "a", encoding="utf-8", newline="") as f:
                f.write("\r\n")                       # the last row had no line end
    is_new_file = not seed_file.exists()
    with open(seed_file, "a", encoding="utf-8-sig" if is_new_file else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HOTEL_ENTITY_FIELDS)
        if is_new_file:
            w.writeheader()
        w.writerow(row)
    return row


def is_sampled(hotel_url, checkpoint_file=CHECKPOINT_FILE):
    """Has the random sample been taken for this hotel (the scraper's done-list)?"""
    if not Path(checkpoint_file).exists():
        return False
    try:
        with open(checkpoint_file, "r", encoding="utf-8") as f:
            return hotel_url in json.load(f).get("random_sample_hotels", [])
    except (ValueError, OSError):
        return False


def random_rows(hotel_url, random_file=REVIEWS_BOOKING_RANDOM_FILE):
    """How many rows of this hotel the random-sample file has."""
    if not Path(random_file).exists():
        return 0
    _big_fields()
    with open(random_file, "r", encoding="utf-8-sig", newline="") as f:
        return sum(1 for r in csv.DictReader(f) if r.get("hotel_url") == hotel_url)


def master_review_ids(hotel_id, master_file=MASTER_DATASET_FILE):
    """(every review_id in the master dataset, this hotel's rows in it)."""
    ids, rows = set(), []
    if Path(master_file).exists():
        _big_fields()
        with open(master_file, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                ids.add(row.get("review_id"))
                if row.get("hotel_id") == hotel_id:
                    rows.append(row)
    return ids, rows


def unify_hotel_reviews(hotel, seen_review_ids, raw_files=RAW_FILES, random_file=REVIEWS_BOOKING_RANDOM_FILE,
                        checkpoint_file=CHECKPOINT_FILE):
    """The hotel's raw reviews -> master dataset rows, with the same function and in the same file order as the full
    export. Only rows that name this hotel (its hotel_url or name) are read; a row is kept when it unifies to this
    hotel's id and its review_id is not in `seen_review_ids` (updated). Returns (rows, counts)."""
    _big_fields()
    url, name = hotel.get("hotel_url", ""), clean_text(hotel.get("hotel_name", "")).lower()
    entities_map = load_hotel_entities_map()
    score_fixes = load_booking_score_fixes()
    raw = []
    for source_name, f_path in raw_files:
        if not Path(f_path).exists():
            continue
        with open(f_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("hotel_url", "") == url or clean_text(row.get("hotel_name", "")).lower() == name:
                    raw.append((source_name, f_path, row))
    # a hotel with a random sample uses it INSTEAD of its older Booking.com reviews (as in the full export)
    sampled = is_sampled(url, checkpoint_file) or any(p == random_file and r.get("hotel_url") == url
                                                      for _, p, r in raw)
    random_hotels = {url} if sampled else set()
    counts, rows = Counter(), []
    for source_name, f_path, row in raw:
        unified = unify_review_row(row, source_name, f_path, entities_map, score_fixes, random_hotels,
                                   seen_review_ids, counts)
        if unified is not None and unified["hotel_id"] == hotel["hotel_id"]:
            rows.append(unified)
    counts["raw_rows"] = len(raw)
    return rows, counts


def append_rows(path, rows, fields=RESEARCH_DATASET_FIELDS):
    """Append rows to a CSV made with csv.DictWriter (header written only for a new file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists() or path.stat().st_size == 0
    if not is_new and not _ends_with_newline(path):
        with open(path, "a", encoding="utf-8", newline="") as f:
            f.write("\r\n")
    with open(path, "a", encoding="utf-8-sig" if is_new else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if is_new:
            w.writeheader()
        w.writerows(rows)


def write_rows(path, rows, fields=RESEARCH_DATASET_FIELDS):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def run(bid, c2_hotels_file, max_reviews=DEFAULT_MAX_REVIEWS, headless=True, scrape=True, scraper=None,
        master_file=MASTER_DATASET_FILE, live_dir=LIVE_DIR):
    """Steps 1-3 for one hotel. `scraper(max_reviews, headless, hotel_url)` collects the reviews and returns how many
    (or (how many, blocked)); the default is the Booking.com random-sample scraper. The tests pass a stand-in."""
    out = {"booking_hotel_id": bid, "step": "collect"}
    hotel = find_in_seed(bid)
    out["added_to_seed"] = hotel is None
    if hotel is None:
        c2_row = find_c2_hotel(c2_hotels_file, bid) if c2_hotels_file else None
        if c2_row is None:
            return dict(out, status="unknown_hotel", added_to_seed=False,
                        note="The hotel is not in Component 2's hotel list given with --c2-hotels.")
        hotel = add_to_seed(c2_row)
        print(f"Added to {HOTELS_SEED_FILE.name}: {hotel['hotel_name']} ({hotel['hotel_id']})")
    out.update(c1_hotel_id=hotel["hotel_id"], hotel_name=hotel.get("hotel_name", ""), hotel_url=hotel["hotel_url"])

    out["sampled_before"] = is_sampled(hotel["hotel_url"])
    # a hotel on the done-list whose sample saved no review is sampled again: on 9 Dec 2026, 131 sampled hotels with
    # 50 or more Booking.com reviews had none saved (e.g. Booking.com's bot page was taken as "0 reviews" before)
    out["rows_before"] = random_rows(hotel["hotel_url"]) if out["sampled_before"] else 0
    blocked = False
    if scrape and not (out["sampled_before"] and out["rows_before"]):
        if scraper is None:
            from src.extractors.booking_extractor import BookingReviewExtractor

            def scraper(n, show, u):
                extractor = BookingReviewExtractor(output_file=REVIEWS_BOOKING_RANDOM_FILE)
                got = extractor.extract_all(max_reviews_per_hotel=n, headless=show, random_sample=True, only_urls=[u])
                return got, extractor.blocked
        got = scraper(max_reviews, headless, hotel["hotel_url"])
        got, blocked = got if isinstance(got, tuple) else (got, False)
        out["reviews_scraped"] = int(got or 0)
    out["sampled"] = is_sampled(hotel["hotel_url"])

    seen, existing = master_review_ids(hotel["hotel_id"], master_file)
    new_rows, counts = unify_hotel_reviews(hotel, seen)
    if new_rows and Path(master_file).exists():   # (no master dataset yet: the full export makes it from the raw files)
        append_rows(master_file, new_rows)
    hotel_rows = existing + new_rows
    out.update(raw_rows=counts["raw_rows"], new_master_rows=len(new_rows), hotel_master_rows=len(hotel_rows),
               skipped_non_english=counts["skipped_non_english"], skipped_duplicates=counts["skipped_duplicates"])
    if hotel_rows:
        rows_file = Path(live_dir) / f"{bid}_reviews.csv"
        write_rows(rows_file, hotel_rows)
        out.update(status="collected", rows_file=str(rows_file))
    elif blocked:
        out.update(status="blocked", note="Booking.com showed its bot page (CAPTCHA / 403) instead of the hotel; "
                                          "nothing was marked as done, try again later.")
    elif out["sampled"]:
        out.update(status="no_english_reviews",
                   note="Booking.com shows no written English reviews for this hotel (or none with text).")
    else:
        out.update(status="not_collected",
                   note="The hotel page did not load or Booking.com asked for a human check; try again later.")
    return out


def main():
    ap = argparse.ArgumentParser(description="Collect one hotel's reviews and add them to the master dataset")
    ap.add_argument("--booking-id", required=True, help="the hotel's Booking.com id, e.g. cinnamon-red-colombo")
    ap.add_argument("--c2-hotels", default=None,
                    help="Component 2's hotels_booking.csv (needed when the hotel is not in hotels_seed.csv yet)")
    ap.add_argument("--max-reviews", type=int, default=DEFAULT_MAX_REVIEWS)
    ap.add_argument("--show-browser", action="store_true", help="open a visible browser window")
    ap.add_argument("--no-scrape", action="store_true", help="only unify reviews already in the raw files")
    a = ap.parse_args()
    out = run(a.booking_id, a.c2_hotels, a.max_reviews, headless=not a.show_browser, scrape=not a.no_scrape)
    print("RESULT_JSON " + json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
