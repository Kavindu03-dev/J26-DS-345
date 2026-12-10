"""
Tests for the Component 2 export (src/04_aggregation_alerts/05_export_c2_inputs.py, src/models/c2_output.py)
and its read-only API endpoints. Uses a tiny made-up dataset in a temporary folder.
The export only passes on stage 04 results: trust scores and suspicious flags must come out unchanged.
"""

import csv
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models.c2_output import booking_hotel_id_from_url, iso_review_date  # noqa: E402
from src.models.trust_engine import TrustEngine  # noqa: E402


def _load_exporter():
    spec = importlib.util.spec_from_file_location(
        "s04_export_c2_inputs", ROOT / "src" / "04_aggregation_alerts" / "05_export_c2_inputs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


ORCHARD_URL = "https://www.booking.com/hotel/lk/orchard-house-galle.html"
HILL_URL = "https://www.booking.com/hotel/lk/hill-view-ella.en-gb.html"


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    d = tmp_path_factory.mktemp("c1export")
    reviews = [
        {"hotel_id": "HTL_GAL_ORCHARDH_2FE6", "hotel_name": "Orchard House Galle", "hotel_url": ORCHARD_URL,
         "review_id": "R1", "source_platform": "Booking.com", "review_date": "Reviewed: September 2, 2025",
         "review_text": "Lovely pool and garden.", "trust_score": "0.81", "is_suspicious": "0", "stay_date": "August 2025"},
        {"hotel_id": "HTL_GAL_ORCHARDH_2FE6", "hotel_name": "Orchard House Galle", "hotel_url": ORCHARD_URL,
         "review_id": "R2", "source_platform": "Booking.com", "review_date": "Reviewed: April 23, 2026",
         "review_text": "The pool was closed for repairs.", "trust_score": "0.74", "is_suspicious": "0", "stay_date": ""},
        {"hotel_id": "HTL_GAL_ORCHARDH_2FE6", "hotel_name": "Orchard House Galle", "hotel_url": ORCHARD_URL,
         "review_id": "R3", "source_platform": "Booking.com", "review_date": "Reviewed: May 1, 2026",
         "review_text": "Best hotel ever amazing amazing", "trust_score": "0.17", "is_suspicious": "1", "stay_date": ""},
        {"hotel_id": "HTL_GAL_ORCHARDH_2FE6", "hotel_name": "Orchard House Galle", "hotel_url": ORCHARD_URL,
         "review_id": "R4", "source_platform": "Google Maps", "review_date": "",
         "review_text": "Nice breakfast.", "trust_score": "0.66", "is_suspicious": "0", "stay_date": ""},
        {"hotel_id": "HTL_ELL_HILLVIEW_0001", "hotel_name": "Hill View Ella", "hotel_url": HILL_URL,
         "review_id": "R5", "source_platform": "TripAdvisor", "review_date": "a year ago",
         "review_text": "WiFi didn't work.", "trust_score": "0.70", "is_suspicious": "0", "stay_date": ""},
    ]
    profile = {"aspect_scores": {"food": 4.9, "staff": 4.9, "room": 4.6, "cleanliness": 4.8, "location": 4.9, "wifi": 4.6},
               "overall_trust_score": 6.67, "time_decay_rating": 4.3,
               "verified_aspect_facts": ["Breakfast was delicious."], "last_updated": "2026-10-23T05:11:34Z"}
    profiles = {"HTL_GAL_ORCHARDH_2FE6": dict(profile, hotel_id="HTL_GAL_ORCHARDH_2FE6"),
                "HTL_ELL_HILLVIEW_0001": dict(profile, hotel_id="HTL_ELL_HILLVIEW_0001", time_decay_rating=3.9)}
    seed = [{"hotel_id": "HTL_GAL_ORCHARDH_2FE6", "hotel_name": "Orchard House Galle", "hotel_url": ORCHARD_URL,
             "city": "Galle Fort", "district": "Galle"},
            {"hotel_id": "HTL_ELL_HILLVIEW_0001", "hotel_name": "Hill View Ella", "hotel_url": HILL_URL,
             "city": "Ella", "district": "Badulla"}]
    c2 = [{"booking_hotel_id": "orchard-house-galle", "town": "Galle"},
          {"booking_hotel_id": "hill-view-ella", "town": "Ella"},
          {"booking_hotel_id": "another-hotel", "town": "Ella"}]
    _write_csv(d / "reviews_enriched.csv", reviews)
    _write_csv(d / "hotels_seed.csv", seed)
    _write_csv(d / "hotels_booking.csv", c2)
    (d / "profiles.json").write_text(json.dumps(profiles), encoding="utf-8")

    mod = _load_exporter()
    ex = mod.C2InputsExporter()
    hotels, rows, report = ex.build(d / "reviews_enriched.csv", d / "profiles.json", d / "hotels_seed.csv",
                                    d / "hotels_booking.csv", log=lambda *a: None)
    ex.save(hotels, rows, report, hotels_file=d / "c2_hotels.json", reviews_file=d / "c2_trusted_reviews.csv.gz",
            report_file=d / "c2_export_report.json", log=lambda *a: None)
    return d, hotels, rows, report


def test_hotels_are_keyed_by_booking_id_and_keep_the_contract(exported):
    _, hotels, _, _ = exported
    assert set(hotels) == {"orchard-house-galle", "hill-view-ella"}
    rec = hotels["orchard-house-galle"]
    for field in ["hotel_id", "aspect_scores", "overall_trust_score", "time_decay_rating", "verified_aspect_facts",
                  "last_updated"]:
        assert field in rec
    assert rec["hotel_id"] == rec["booking_hotel_id"] == "orchard-house-galle"
    assert rec["c1_hotel_id"] == "HTL_GAL_ORCHARDH_2FE6"
    assert rec["aspect_scores"]["wifi"] == 4.6 and rec["overall_trust_score"] == 6.67      # unchanged values
    assert rec["quality_rating"] == rec["time_decay_rating"] == 4.3
    assert (rec["reviews_total"], rec["trusted_reviews"], rec["suspicious_reviews"]) == (4, 3, 1)
    assert rec["newest_trusted_review"] == "2026-04-23"
    assert "avg_price_per_night" not in rec and "price_tier" not in rec


def test_only_trusted_reviews_are_passed_on_unchanged(exported):
    d, _, rows, report = exported
    assert [r["review_id"] for r in rows if r["booking_hotel_id"] == "orchard-house-galle"] == ["R1", "R2", "R4"]
    r1 = next(r for r in rows if r["review_id"] == "R1")
    assert r1["trust_score"] == "0.81" and r1["is_suspicious"] == 0          # the stage 04 trust score itself
    assert r1["review_date"] == "2025-09-02" and r1["review_date_text"] == "Reviewed: September 2, 2025"
    assert next(r for r in rows if r["review_id"] == "R4")["review_date"] == ""          # no date: left empty
    assert next(r for r in rows if r["review_id"] == "R5")["review_date"] == ""          # "a year ago": unreadable
    assert report["trusted_reviews_exported"] == 4 and report["suspicious_reviews_left_out"] == 1
    assert report["trusted_reviews_with_date"] == 2 and report["trusted_reviews_without_date"] == 2
    with gzip.open(d / "c2_trusted_reviews.csv.gz", "rt", encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 4


def test_coverage_of_component2_hotels(exported):
    _, _, _, report = exported
    assert report["component2_hotels"] == 3 and report["component2_hotels_covered"] == 2
    assert report["component2_coverage_by_town"] == {"Ella": "1/2", "Galle": "1/1"}


@pytest.mark.parametrize("url,bid", [
    (ORCHARD_URL, "orchard-house-galle"),
    ("https://www.booking.com/hotel/lk/cinnamon-red-colombo.en-gb.html?aid=1", "cinnamon-red-colombo"),
    ("https://www.google.com/maps/place/x", None),
    ("", None),
])
def test_booking_hotel_id_from_url(url, bid):
    assert booking_hotel_id_from_url(url) == bid


def test_review_dates_use_the_trust_engine_reader():
    te = TrustEngine(use_ml_classifier=False)
    assert iso_review_date("Reviewed: April 23, 2026", te) == "2026-04-23"
    assert iso_review_date("3 months ago", te) != ""                  # relative to the trust engine's reference date
    assert iso_review_date("", te) == "" and iso_review_date("a year ago", te) == ""


def test_api_serves_the_export(exported, monkeypatch):
    d, _, _, _ = exported
    import src.main as main
    monkeypatch.setattr(main, "C2_HOTELS_JSON", d / "c2_hotels.json")
    monkeypatch.setattr(main, "C2_TRUSTED_REVIEWS_CSV", d / "c2_trusted_reviews.csv.gz")
    main._C2_CACHE.update(hotels_mtime=None, hotels={}, reviews_mtime=None, reviews={})
    client = TestClient(main.app)

    assert client.get("/c2/hotels").json() == {"count": 2, "booking_hotel_ids": ["hill-view-ella", "orchard-house-galle"]}
    rec = client.get("/c2/hotels/orchard-house-galle").json()
    assert rec["c1_hotel_id"] == "HTL_GAL_ORCHARDH_2FE6" and rec["quality_rating"] == 4.3
    out = client.get("/c2/hotels/orchard-house-galle/trusted-reviews").json()
    assert out["trusted_reviews"] == 3
    assert [r["review_id"] for r in out["reviews"]] == ["R2", "R1", "R4"]      # newest first, undated last
    assert len(client.get("/c2/hotels/orchard-house-galle/trusted-reviews?limit=1").json()["reviews"]) == 1
    assert client.get("/c2/hotels/not-a-hotel").status_code == 404
    assert client.get("/c2/hotels/not-a-hotel/trusted-reviews").status_code == 404


def test_api_says_how_to_make_the_export_when_it_is_missing(tmp_path, monkeypatch):
    import src.main as main
    monkeypatch.setattr(main, "C2_HOTELS_JSON", tmp_path / "missing.json")
    monkeypatch.setattr(main, "C2_TRUSTED_REVIEWS_CSV", tmp_path / "missing.csv")
    main._C2_CACHE.update(hotels_mtime=None, hotels={}, reviews_mtime=None, reviews={})
    r = TestClient(main.app).get("/c2/hotels/orchard-house-galle")
    assert r.status_code == 404 and "05_export_c2_inputs.py" in r.json()["detail"]
