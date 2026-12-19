"""
Add Component 2's hotels to the hotel seed file, so the normal review scraper also collects their reviews.

Component 2 (hotel ranking + fair price) has 2,238 Booking.com hotels in 46 towns (its hotels_booking.csv).
Component 1 can only check facilities for hotels it has reviews for. This script:
  1. reads Component 2's hotels_booking.csv (booking_hotel_id, hotel_name, latitude, longitude, town, district,
     province, page_rating, page_review_count),
  2. finds the hotels that are NOT yet in data/raw/hotels_seed.csv (compared by the Booking.com id in hotel_url),
  3. without --append: only shows how many are new and writes them to data/raw/c2_hotels_to_add.csv,
     with --append: makes a backup copy of hotels_seed.csv and adds them at the end (same columns).
Nothing already in the seed file is changed. Then run the usual steps:

    python scraper_main.py --phase extraction --platform booking --max-reviews 30   (already done hotels are skipped)
    python scraper_main.py --phase export
    cd ..  &&  python src/04_aggregation_alerts/04_batch_precompute_profiles.py
    python src/04_aggregation_alerts/05_export_c2_inputs.py --c2-hotels "<the same hotels_booking.csv>"

Run from services/c1-review-engine/scraper/:
    python add_c2_hotels.py --c2-hotels "D:\\Research\\hotel_preprocessing\\hotel_preprocessing\\output_clean_v5\\hotels_booking.csv"
    python add_c2_hotels.py --c2-hotels "...\\hotels_booking.csv" --append
"""

import argparse
import csv
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import HOTEL_ENTITY_FIELDS, HOTELS_SEED_FILE, RAW_DIR  # noqa: E402
from src.utils import generate_entity_id  # noqa: E402

NEW_HOTELS_FILE = RAW_DIR / "c2_hotels_to_add.csv"


def booking_id(url: str):
    m = re.search(r"booking\.com/hotel/[a-z]{2}/([^/?#]+?)(?:\.[a-z]{2}(?:-[a-z]{2})?)?\.html", str(url or ""), re.I)
    return m.group(1) if m else None


def property_type(name: str) -> str:
    """Same groups as discovery (infer_property_type), without loading the browser code."""
    n = str(name).lower()
    if any(k in n for k in ["resort", "spa", "5-star", "five-star", "luxury"]):
        return "Resort / Luxury Hotel"
    if any(k in n for k in ["boutique", "villa", "retreat", "bungalow"]):
        return "Boutique Villa"
    if any(k in n for k in ["guest house", "guesthouse", "inn", "lodge", "stay", "homestay"]):
        return "Guest House / Homestay"
    if any(k in n for k in ["hostel", "dorm", "backpackers"]):
        return "Hostel / Backpacker"
    if any(k in n for k in ["hotel", "grand", "palace"]):
        return "Hotel"
    return "Guest House / Accommodation"


def read_csv(path: Path):
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def whole_number(x) -> str:
    """'1033.0' -> '1033' (the batch enrichment reads platform_total_reviews_count with int())."""
    try:
        return str(int(float(x)))
    except (TypeError, ValueError):
        return ""


def seed_row(h: dict, used_ids: set) -> dict:
    """One hotels_seed.csv row. Prices and amenities are left empty on purpose (Component 2 has the prices;
    the facilities are what the reviews must check). Two different hotels with the same name in the same town
    would get the same hotel_id, so the second one gets an id made with its Booking.com id."""
    town = h.get("town") or h.get("destination_cluster") or ""
    hid = h["booking_hotel_id"]
    c1_id = generate_entity_id(h.get("hotel_name", hid), town, prefix="HTL")
    if c1_id in used_ids:
        c1_id = generate_entity_id(f"{h.get('hotel_name', hid)} {hid}", town, prefix="HTL")
    used_ids.add(c1_id)
    return {
        "hotel_id": c1_id,
        "hotel_name": h.get("hotel_name", hid),
        "hotel_url": f"https://www.booking.com/hotel/lk/{hid}.html",
        "latitude": h.get("latitude", ""),
        "longitude": h.get("longitude", ""),
        "address_street": h.get("address_region", ""),
        "city": town,
        "district": h.get("district", ""),
        "province": h.get("province", ""),
        "property_type": property_type(h.get("hotel_name", "")),
        "star_rating": h.get("star_rating", ""),
        "price_tier": "",
        "avg_price_per_night": "",
        "amenities": "",
        "platform_overall_rating": h.get("page_rating", ""),
        "platform_total_reviews_count": whole_number(h.get("page_review_count")),
    }


def main():
    ap = argparse.ArgumentParser(description="Add Component 2's Booking.com hotels to the hotel seed file")
    ap.add_argument("--c2-hotels", required=True, help="Component 2's hotels_booking.csv")
    ap.add_argument("--append", action="store_true", help="add them to hotels_seed.csv (a backup is made first)")
    a = ap.parse_args()

    c2 = [r for r in read_csv(Path(a.c2_hotels)) if r.get("booking_hotel_id")]
    seed = read_csv(HOTELS_SEED_FILE)
    have = {booking_id(r.get("hotel_url")) for r in seed} - {None}
    used_ids = {r.get("hotel_id") for r in seed}
    new = [seed_row(h, used_ids) for h in c2 if h["booking_hotel_id"] not in have]
    print(f"Component 2 hotels: {len(c2)} | already in hotels_seed.csv: {len(c2) - len(new)} | new: {len(new)}")

    with open(NEW_HOTELS_FILE, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HOTEL_ENTITY_FIELDS)
        w.writeheader()
        w.writerows(new)
    print(f"New hotels written to {NEW_HOTELS_FILE}")

    if not a.append:
        print("Nothing changed in hotels_seed.csv. Run again with --append to add them.")
        return
    if not new:
        return
    if HOTELS_SEED_FILE.exists():
        backup = HOTELS_SEED_FILE.with_name(f"hotels_seed_backup_{datetime.now():%Y%m%d_%H%M%S}.csv")
        shutil.copy2(HOTELS_SEED_FILE, backup)
        print(f"Backup: {backup}")
    is_new_file = not HOTELS_SEED_FILE.exists()
    if not is_new_file and not HOTELS_SEED_FILE.read_bytes().endswith(b"\n"):
        with open(HOTELS_SEED_FILE, "a", encoding="utf-8", newline="") as f:
            f.write("\r\n")                      # the last row had no line end
    with open(HOTELS_SEED_FILE, "a", encoding="utf-8-sig" if is_new_file else "utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HOTEL_ENTITY_FIELDS)
        if is_new_file:
            w.writeheader()
        w.writerows(new)
    print(f"Added {len(new)} hotels to {HOTELS_SEED_FILE}")


if __name__ == "__main__":
    main()
