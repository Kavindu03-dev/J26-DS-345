"""
Live update, step 2 of 2: Component 1's trust check and aspect scores for ONE hotel, and its export for Component 2.
Added 2026-12-09. Step 1 (scraper/live_hotel.py) collected the hotel's reviews and added them to the master dataset;
this step runs the SAME code as the full run on that one hotel:
    stage 04  BatchEnricher.enrich_reviews            trust score + suspicious flag + 6 aspects for every review
              BatchEnricher.precompute_hotel_profiles  the hotel's aspect scores, trust, time-decay rating, facts
    stage 05  C2InputsExporter.hotel_export            the hotel's record and trusted reviews for Component 2
Every review is enriched from the master dataset row, as in the full run (the steps are per review and per hotel,
so one hotel alone gives the same result as the whole dataset).

Inputs:
    --rows-file   data/processed/live/<booking id>_reviews.csv (step 1: the hotel's rows of the master dataset)
    --c1-hotel-id the hotel's Component 1 id (hotel_id in hotels_seed.csv)
Changed only for this hotel (the rest stays as the full run made it):
    data/processed/reviews_enriched.csv        the hotel's NEW reviews appended
    data/hotel_aspect_profiles.json / .csv     the hotel's profile added or replaced
    data/c2_hotels.json                        the hotel's record added or replaced (key: Booking.com id)
    data/processed/c2_trusted_reviews.csv.gz   the hotel's NEW trusted reviews appended (one more gzip part, which
                                               gzip and pandas read as one file)
The JSON files are replaced in one step (written to a temporary file first), so Component 2 never reads half a file.
The next full run (stages 04 and 05) makes all these files again from the master dataset.

Normally started by ../../live_update.py. Run alone from services/c1-review-engine:
    python src/04_aggregation_alerts/06_live_hotel_update.py --rows-file data/processed/live/<id>_reviews.csv --c1-hotel-id <id>
The last line printed is the result as JSON, starting with RESULT_JSON.
"""

import argparse
import csv
import gzip
import importlib.util
import io
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import (  # noqa: E402
    C2_HOTELS_JSON, C2_TRUSTED_REVIEWS_CSV, ENRICHED_REVIEWS_FILE, HOTEL_PROFILE_FIELDS, HOTEL_PROFILES_CSV,
    HOTEL_PROFILES_JSON, HOTELS_SEED_FILE, RESEARCH_DATASET_FIELDS,
)
from src.models.c2_output import C2_REVIEW_FIELDS  # noqa: E402


def _load_stage(file_name, module_name):
    """The stage files start with a number, so they are loaded by their path."""
    spec = importlib.util.spec_from_file_location(module_name, Path(__file__).with_name(file_name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage04 = _load_stage("04_batch_precompute_profiles.py", "c1_stage04_batch_precompute_profiles")
stage05 = _load_stage("05_export_c2_inputs.py", "c1_stage05_export_c2_inputs")


def _big_fields():
    csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


def read_rows(path, hotel_id=None, opener=open):
    """Rows of a CSV (all, or only this hotel's)."""
    _big_fields()
    if not Path(path).exists():
        return []
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
        return [r for r in csv.DictReader(f) if hotel_id is None or r.get("hotel_id") == hotel_id]


def as_written(rows, fields=RESEARCH_DATASET_FIELDS):
    """The rows exactly as the next stage reads them back from the CSV file (all values as text)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return list(csv.DictReader(io.StringIO(buf.getvalue())))


def replace_file(path, write, tries=40):
    """Write to <name>.live_tmp, then put it in place in one step. On Windows a file that another program has open
    for a moment cannot be replaced, so it is tried again for up to 10 seconds."""
    path = Path(path)
    tmp = path.with_name(path.name + ".live_tmp")
    write(tmp)
    for _ in range(tries - 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.25)
    os.replace(tmp, path)


def write_json(path, obj, **kw):
    def write(tmp):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, **kw)
    replace_file(path, write)


def write_csv(path, rows, fields):
    def write(tmp):
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    replace_file(path, write)


def append_csv(path, rows, fields, opener=open):
    """Append rows (a header only for a new file). For .gz this adds one more gzip part."""
    path = Path(path)
    is_new = not path.exists()
    with opener(path, "at" if opener is gzip.open else "a", encoding="utf-8-sig" if is_new else "utf-8",
                newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if is_new:
            w.writeheader()
        w.writerows(rows)


def _ends_with_newline(path):
    with open(path, "rb") as f:
        f.seek(0, 2)
        if f.tell() == 0:
            return True
        f.seek(-1, 2)
        return f.read(1) == b"\n"


def update_hotel(c1_id, rows_file, booking_id=None, enricher=None, files=None, log=print):
    """Stages 04 and 05 for one hotel; returns the result (a dict). `files` changes the file paths (tests)."""
    f = dict(enriched=ENRICHED_REVIEWS_FILE, profiles_json=HOTEL_PROFILES_JSON, profiles_csv=HOTEL_PROFILES_CSV,
             c2_hotels=C2_HOTELS_JSON, c2_reviews=C2_TRUSTED_REVIEWS_CSV, seed=HOTELS_SEED_FILE)
    f.update(files or {})
    out = {"c1_hotel_id": c1_id, "step": "trust_and_export"}
    if not Path(f["enriched"]).exists() or not Path(f["c2_hotels"]).exists():
        return dict(out, status="c1_not_built",
                    note="Run Component 1's full pipeline once first (stages 04 and 05): the live update only adds "
                         "hotels to its results.")
    rows = read_rows(rows_file, c1_id)
    if not rows:
        return dict(out, status="no_reviews", note=f"No rows for {c1_id} in {rows_file}.")

    # ---- stage 04 for this hotel (the same functions as the full run) ----
    enricher = enricher or stage04.BatchEnricher()
    hotels = {}
    for r in read_rows(f["seed"]):                       # as BatchEnricher.load_hotel_entities: last row wins
        if r.get("hotel_id"):
            hotels[r["hotel_id"]] = r
    if c1_id not in hotels:
        return dict(out, status="not_in_seed", note=f"{c1_id} is not in {Path(f['seed']).name}.")
    scope = {c1_id: hotels[c1_id]}
    enriched = enricher.enrich_reviews(rows, scope)
    profiles_json, profiles_tab = enricher.precompute_hotel_profiles(scope, enriched)
    if c1_id not in profiles_json:
        return dict(out, status="no_profile", note="The aggregator made no profile for the hotel.")

    old_rows = read_rows(f["enriched"], c1_id)            # the hotel's reviews already in reviews_enriched.csv
    old_ids = {r.get("review_id") for r in old_rows}
    new_enriched = [e for e in enriched if e.get("review_id") not in old_ids]
    if new_enriched:
        if not _ends_with_newline(f["enriched"]):
            with open(f["enriched"], "a", encoding="utf-8", newline="") as fh:
                fh.write("\r\n")
        append_csv(f["enriched"], new_enriched, RESEARCH_DATASET_FIELDS)

    with open(f["profiles_json"], "r", encoding="utf-8") as fh:
        all_profiles = json.load(fh)
    was_there = c1_id in all_profiles
    with open(f["c2_hotels"], "r", encoding="utf-8") as fh:
        c2_hotels = json.load(fh)
    if not new_enriched and was_there and any(r.get("c1_hotel_id") == c1_id for r in c2_hotels.values()):
        return dict(out, status="unchanged", reviews=len(old_rows), new_enriched_rows=0, profile_before=True,
                    note="No new reviews: the hotel's results stay as they are.")
    all_profiles[c1_id] = profiles_json[c1_id]
    write_json(f["profiles_json"], all_profiles, indent=2)
    tab = [r for r in read_rows(f["profiles_csv"]) if r.get("hotel_id") != c1_id] + profiles_tab
    write_csv(f["profiles_csv"], tab, HOTEL_PROFILE_FIELDS)

    # ---- stage 05 for this hotel: what the full export would make from the files as they are now ----
    h_reviews = old_rows + as_written(new_enriched)
    seed_first = next((r for r in read_rows(f["seed"]) if r.get("hotel_id") == c1_id), None)
    profile = json.loads(json.dumps(profiles_json[c1_id]))        # as read back from hotel_aspect_profiles.json
    exporter = stage05.C2InputsExporter()
    bid, rec, trusted = exporter.hotel_export(c1_id, h_reviews, seed_first or h_reviews[0], profile, Counter())
    out.update(booking_hotel_id=bid, reviews=len(h_reviews), new_enriched_rows=len(new_enriched),
               profile_before=was_there)
    if not bid:
        return dict(out, status="no_booking_id", note="No Booking.com id in the hotel's URL.")
    if booking_id and bid != booking_id:
        out["note"] = f"Asked for {booking_id}, but the hotel's URL gives {bid}."
    if rec is None:
        return dict(out, status="no_profile", note="The profile misses contract fields.")

    before = c2_hotels.get(bid)
    out.update(trusted_reviews=rec["trusted_reviews"], suspicious_reviews=rec["suspicious_reviews"],
               quality_rating=rec.get("quality_rating"), aspect_scores=rec.get("aspect_scores"))
    if before and before.get("c1_hotel_id") != c1_id and before.get("trusted_reviews", 0) >= rec["trusted_reviews"]:
        # as in the full export: two Component 1 ids for one Booking.com hotel -> the one with more trusted reviews
        return dict(out, status="kept_other_record",
                    note=f"{bid} already has a record from {before.get('c1_hotel_id')} with more trusted reviews.")
    c2_hotels[bid] = rec
    write_json(f["c2_hotels"], c2_hotels, indent=1, ensure_ascii=False)

    have = {r.get("review_id") for r in read_rows(f["c2_reviews"], opener=gzip.open if str(f["c2_reviews"]).endswith(".gz") else open)
            if r.get("booking_hotel_id") == bid}
    new_trusted = [t for t in trusted if t.get("review_id") not in have]
    if new_trusted:
        append_csv(f["c2_reviews"], new_trusted, C2_REVIEW_FIELDS,
                   opener=gzip.open if str(f["c2_reviews"]).endswith(".gz") else open)
    log(f"[+] {bid}: {rec['trusted_reviews']} trusted / {rec['suspicious_reviews']} suspicious reviews -> "
        f"{Path(f['c2_hotels']).name}")
    return dict(out, status="updated" if before else "added", new_trusted_rows=len(new_trusted))


def main():
    ap = argparse.ArgumentParser(description="Trust check, aspect scores and Component 2 export for ONE hotel")
    ap.add_argument("--rows-file", required=True, help="the hotel's master dataset rows (from scraper/live_hotel.py)")
    ap.add_argument("--c1-hotel-id", required=True)
    ap.add_argument("--booking-id", default=None)
    a = ap.parse_args()
    out = update_hotel(a.c1_hotel_id, a.rows_file, a.booking_id)
    print("RESULT_JSON " + json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
