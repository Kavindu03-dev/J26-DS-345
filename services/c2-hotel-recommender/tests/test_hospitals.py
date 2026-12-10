"""Gap 5: 'near a hospital' = a hospital WITH AN EMERGENCY UNIT within NEAR_HOSPITAL_MINUTES by car."""
import shutil

import pandas as pd
import pytest

from src.c2 import settings
from src.c2.data import HotelData
from src.c2.features import near_hospital
from src.c2.hospitals import hospital_access, hospital_info
from src.c2.ranker import recommend
from tests.helpers import make_request


@pytest.fixture(scope="module")
def er_dirs(fixture_dirs, tmp_path_factory):
    data_dir, extra = fixture_dirs
    new = tmp_path_factory.mktemp("extra_er")
    for f in extra.iterdir():
        shutil.copy(f, new / f.name)
    pd.DataFrame([
        {"osm_id": "n1", "name": "Kandy Teaching Hospital", "latitude": 7.2870, "longitude": 80.6320, "level": "emergency unit"},
        {"osm_id": "n3", "name": "Small Clinic", "latitude": 7.2950, "longitude": 80.6355, "level": "small"},
        {"osm_id": "n2", "name": "Galle Hospital", "latitude": 6.0600, "longitude": 80.2500, "level": "emergency unit"},
    ]).to_csv(new / settings.HOSPITAL_LEVELS_FILE, index=False)
    pd.DataFrame([
        {"booking_hotel_id": "k-cheap", "er_name": "Kandy Teaching Hospital", "er_level": "emergency unit",
         "er_km_road": 4.2, "er_min_drive": 8.0, "er_km_straight": 0.7, "er_latitude": 7.2870, "er_longitude": 80.6320},
        {"booking_hotel_id": "k-far", "er_name": "Kandy Teaching Hospital", "er_level": "emergency unit",
         "er_km_road": 24.0, "er_min_drive": 35.0, "er_km_straight": 16.0, "er_latitude": 7.2870, "er_longitude": 80.6320},
    ]).to_csv(new / settings.HOSPITAL_ACCESS_FILE, index=False)
    return data_dir, new


def test_access_file_and_estimate(er_dirs):
    d = HotelData(*er_dirs)
    h = d.hotels
    assert h.at["k-cheap", "er_how"] == "road" and h.at["k-cheap", "er_min_drive"] == 8.0
    # k-pool is not in the access file: straight line to the emergency unit x the measured minutes per km
    assert h.at["k-pool", "er_how"] == "estimated" and h.at["k-pool", "er_name"] == "Kandy Teaching Hospital"
    per_km = 35.0 / 16.0                         # the only measured hotel more than 1 km away
    assert h.at["k-pool", "er_min_drive"] == pytest.approx(h.at["k-pool", "er_km_straight"] * per_km, abs=0.1)
    assert any("driving time by road for 2 hotels" in n for n in d.notes)


def test_near_hospital_rule(er_dirs):
    h = HotelData(*er_dirs).hotels
    yes = near_hospital(h.loc["k-cheap"])
    assert yes[0] == "yes" and "about 8 min by car to Kandy Teaching Hospital (emergency unit, 4.2 km by road" in yes[1]
    no = near_hospital(h.loc["k-far"])
    assert no[0] == "no" and no[1].startswith("nearest hospital with an emergency unit: about 35 min")
    assert "estimated from the straight line" in near_hospital(h.loc["k-pool"])[1]


def test_old_rule_without_files(data):
    assert data.hotels["er_min_drive"].isna().all()
    assert near_hospital(data.hotels.loc["k-cheap"])[1].endswith("km to Kandy General Hospital")


def test_answer_says_minutes_and_emergency_unit(er_dirs):
    d = HotelData(*er_dirs)
    result = recommend(make_request(must=["near_hospital"], health=["heart"]), top_k=10, data=d)
    hotels = {h["hotel_id"]: h for h in result["results"][0]["ranked_hotels"]}
    assert "k-far" not in hotels                                  # 35 min > 20 min
    info = hotels["k-cheap"]["nearest_hospital"]
    assert info["emergency_unit"] and info["minutes_by_car"] == 8.0 and info["km"] == 4.2
    assert info["how"].startswith("by road") and info["nearest_any_hospital"]["name"] == "Kandy General Hospital"


def test_hospital_info_without_access():
    row = pd.Series({"nearest_hospital": "X Hospital", "nearest_hospital_km": 3.2, "er_min_drive": float("nan")})
    info = hospital_info(row)
    assert info["name"] == "X Hospital" and info["km"] == 3.2 and info["minutes_by_car"] is None


def test_name_typos_cleaned():
    row = pd.Series({"er_name": "Bandarawela Base Hopital", "er_min_drive": 16.0, "er_how": "road", "er_km_road": 13.3})
    assert hospital_info(row)["name"] == "Bandarawela Base Hospital"


def test_no_files_note(fixture_dirs):
    hotels = pd.DataFrame({"booking_hotel_id": ["a"], "latitude": [7.0], "longitude": [80.0]})
    out, note = hospital_access(hotels, fixture_dirs[1])
    assert out.er_min_drive.isna().all() and "old rule" in note
