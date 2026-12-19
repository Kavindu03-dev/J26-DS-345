"""
Stage 04.5 - Export for Component 2 (hotel ranking + fair price).
Added 2026-11-28 with the Component 1 owner's agreement. It only PASSES ON the results of stage 04; it does not
change any trust, aspect or time-decay calculation.

Inputs (made by the earlier stages):
    data/processed/reviews_enriched.csv   every review with trust_score and is_suspicious (stage 04)
    data/hotel_aspect_profiles.json       aspect scores, trust, time-decay rating, verified facts (stage 04)
    data/raw/hotels_seed.csv              hotel_url -> Booking.com hotel id
    --c2-hotels <hotels_booking.csv>      optional: Component 2's hotel list, only to report the coverage

Outputs:
    data/c2_hotels.json                   {booking_hotel_id: hotel record}
                                          = the contract fields of hotel_aspect_profiles.json + booking_hotel_id,
                                          c1_hotel_id, quality_rating (= time_decay_rating), review counts
    data/processed/c2_trusted_reviews.csv.gz
                                          one row per TRUSTED review (is_suspicious = 0): booking_hotel_id,
                                          review text, review date (YYYY-MM-DD), trust_score, ...
                                          (gzip CSV, pandas reads it directly; ignored by git like the other
                                          processed corpora)
    data/processed/c2_export_report.json  counts and coverage

Run from services/c1-review-engine (after stage 04):
    python src/04_aggregation_alerts/05_export_c2_inputs.py
    python src/04_aggregation_alerts/05_export_c2_inputs.py --c2-hotels "<Component 2 hotels_booking.csv>"
"""

import argparse
import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import (  # noqa: E402
    C2_EXPORT_REPORT,
    C2_HOTELS_JSON,
    C2_TRUSTED_REVIEWS_CSV,
    ENRICHED_REVIEWS_FILE,
    HOTEL_PROFILES_JSON,
    HOTELS_SEED_FILE,
)
from src.models.c2_output import (  # noqa: E402
    C2_REVIEW_FIELDS,
    CONTRACT_FIELDS,
    booking_hotel_id_from_url,
    c2_hotel_record,
    is_suspicious_flag,
    trusted_review_row,
)
from src.models.trust_engine import TrustEngine  # noqa: E402


def _read_csv(path: Path) -> List[Dict[str, Any]]:
    if not path or not Path(path).exists():
        return []
    csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class C2InputsExporter:
    def __init__(self, trust_engine: TrustEngine = None):
        # Only the date reader of the trust engine is used here (trust scores come from stage 04)
        self.trust_engine = trust_engine or TrustEngine(use_ml_classifier=False)

    def hotel_export(self, c1_id: str, h_reviews: List[Dict[str, Any]], meta: Dict[str, Any],
                     profile: Optional[Dict[str, Any]], counts: Counter):
        """One hotel -> (booking_hotel_id, C2 record, trusted review rows). Moved out of build() unchanged
        (2026-12-09) so the live update of one hotel (06_live_hotel_update.py) exports it exactly the same way.
        booking_hotel_id None = no Booking.com id; record None = no complete profile from stage 04.
        `counts` gets flag_missing, with_date and without_date."""
        # the hotel's Booking.com id: from its reviews' hotel_url (all reviews of a hotel carry the same one),
        # else from the seed file
        ids = Counter(b for b in (booking_hotel_id_from_url(r.get("hotel_url")) for r in h_reviews) if b)
        bid = ids.most_common(1)[0][0] if ids else booking_hotel_id_from_url(meta.get("hotel_url"))
        if not bid:
            return None, None, []
        trusted = []
        for r in h_reviews:
            flag = is_suspicious_flag(r.get("is_suspicious"))
            if flag is None:
                counts["flag_missing"] += 1
                continue                             # no decision from stage 04: not passed on as trusted
            if not flag:
                row = trusted_review_row(r, bid, self.trust_engine)
                counts["with_date" if row["review_date"] else "without_date"] += 1
                trusted.append(row)
        if not profile or not all(k in profile for k in CONTRACT_FIELDS):
            return bid, None, trusted
        newest = max((t["review_date"] for t in trusted if t["review_date"]), default="")
        return bid, c2_hotel_record(bid, c1_id, meta, profile, len(h_reviews), len(trusted), newest), trusted

    def build(self, enriched_file: Path = ENRICHED_REVIEWS_FILE, profiles_file: Path = HOTEL_PROFILES_JSON,
              seed_file: Path = HOTELS_SEED_FILE, c2_hotels_file: Optional[Path] = None,
              log=print) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
        reviews = _read_csv(enriched_file)
        if not reviews:
            raise SystemExit(f"[!] {enriched_file} not found or empty. Run stage 04 first: "
                             "python src/04_aggregation_alerts/04_batch_precompute_profiles.py")
        if "is_suspicious" not in reviews[0] or "trust_score" not in reviews[0]:
            raise SystemExit(f"[!] {enriched_file.name} has no trust_score / is_suspicious columns. Run stage 04 first.")
        profiles = {}
        if Path(profiles_file).exists():
            with open(profiles_file, "r", encoding="utf-8") as f:
                profiles = json.load(f)
        seed = {}
        for r in _read_csv(seed_file):
            seed.setdefault(r.get("hotel_id"), r)          # first row wins for a repeated hotel_id
        log(f"[+] {len(reviews):,} reviews, {len(profiles):,} profiles, {len(seed):,} hotels in the seed file")

        by_hotel = defaultdict(list)
        for r in reviews:
            by_hotel[r.get("hotel_id", "")].append(r)

        hotels, rows = {}, []
        no_booking_id, no_profile = [], []
        counts = Counter()                           # flag_missing, with_date, without_date
        for c1_id, h_reviews in sorted(by_hotel.items()):
            meta = seed.get(c1_id) or h_reviews[0]
            bid, rec, trusted = self.hotel_export(c1_id, h_reviews, meta, profiles.get(c1_id), counts)
            if not bid:
                no_booking_id.append({"c1_hotel_id": c1_id, "hotel_name": meta.get("hotel_name", "")})
                continue
            if rec is None:
                no_profile.append(c1_id)
                continue
            if bid in hotels:                        # two Component 1 ids for one Booking.com hotel: keep the bigger one
                if rec["trusted_reviews"] <= hotels[bid]["trusted_reviews"]:
                    continue
                rows = [x for x in rows if x["booking_hotel_id"] != bid]
            hotels[bid] = rec
            rows.extend(trusted)
        flag_missing, dates = counts["flag_missing"], counts

        report = {
            "made": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reviews_read": len(reviews),
            "hotels_with_reviews": len(by_hotel),
            "hotels_exported": len(hotels),
            "trusted_reviews_exported": len(rows),
            "trusted_reviews_with_date": dates["with_date"],
            "trusted_reviews_without_date": dates["without_date"],
            "suspicious_reviews_left_out": sum(r["suspicious_reviews"] for r in hotels.values()),
            "reviews_without_suspicious_flag": flag_missing,
            "hotels_without_booking_id": no_booking_id,
            "hotels_without_profile": no_profile,
            "trusted_reviews_by_platform": dict(Counter(r["source_platform"] for r in rows)),
        }
        if c2_hotels_file:
            c2 = [r for r in _read_csv(Path(c2_hotels_file)) if r.get("booking_hotel_id")]
            ids = {r["booking_hotel_id"] for r in c2}
            covered = ids & set(hotels)
            report["component2_hotels"] = len(ids)
            report["component2_hotels_covered"] = len(covered)
            report["component2_coverage_pct"] = round(100 * len(covered) / len(ids), 1) if ids else 0.0
            town_col = "town" if c2 and "town" in c2[0] else ("destination_cluster" if c2 and "destination_cluster" in c2[0] else None)
            if town_col:
                allt = Counter(r[town_col] for r in c2)
                cov = Counter(r[town_col] for r in c2 if r["booking_hotel_id"] in covered)
                report["component2_coverage_by_town"] = {t: f"{cov.get(t, 0)}/{n}" for t, n in allt.most_common()}
        return hotels, rows, report

    @staticmethod
    def save(hotels, rows, report, hotels_file: Path = C2_HOTELS_JSON, reviews_file: Path = C2_TRUSTED_REVIEWS_CSV,
             report_file: Path = C2_EXPORT_REPORT, log=print):
        Path(reviews_file).parent.mkdir(parents=True, exist_ok=True)
        with open(hotels_file, "w", encoding="utf-8") as f:
            json.dump(hotels, f, indent=1, ensure_ascii=False)
        opener = gzip.open if str(reviews_file).endswith(".gz") else open
        with opener(reviews_file, "wt", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=C2_REVIEW_FIELDS)
            w.writeheader()
            w.writerows(rows)
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        log(f"[+] {len(hotels):,} hotels          -> {hotels_file}")
        log(f"[+] {len(rows):,} trusted reviews -> {reviews_file}")
        log(f"[+] report                   -> {report_file}")
        if "component2_hotels" in report:
            log(f"[+] Component 2 hotels covered: {report['component2_hotels_covered']} of "
                f"{report['component2_hotels']} ({report['component2_coverage_pct']}%)")


def main():
    ap = argparse.ArgumentParser(description="Export Component 1 results for Component 2 (by Booking.com hotel id)")
    ap.add_argument("--c2-hotels", default=None, help="Component 2's hotels_booking.csv (optional, for the coverage)")
    a = ap.parse_args()
    ex = C2InputsExporter()
    hotels, rows, report = ex.build(c2_hotels_file=Path(a.c2_hotels) if a.c2_hotels else None)
    ex.save(hotels, rows, report)


if __name__ == "__main__":
    main()
