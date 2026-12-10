"""Gap 5: 'not on a steep hill' (flat_ground) from the measured slope around each hotel (hills.py)."""
import shutil

import pandas as pd
import pytest

from src.c2 import settings
from src.c2.data import HotelData
from src.c2.features import check_features
from src.c2.hills import flat_ground, health_musts, hill_info
from src.c2.output import to_contract
from src.c2.ranker import recommend
from tests.helpers import make_request


@pytest.fixture(scope="module")
def hill_dirs(fixture_dirs, tmp_path_factory):
    data_dir, extra = fixture_dirs
    new = tmp_path_factory.mktemp("extra_hills")
    for f in extra.iterdir():
        shutil.copy(f, new / f.name)
    pd.DataFrame([
        {"booking_hotel_id": "k-cheap", "altitude_m": 520.0, "slope_pct": 4.0, "relief_m": 12.0},
        {"booking_hotel_id": "k-pool", "altitude_m": 560.0, "slope_pct": 12.0, "relief_m": 40.0},
        {"booking_hotel_id": "k-lux", "altitude_m": 610.0, "slope_pct": 24.0, "relief_m": 90.0},
    ]).to_csv(new / settings.HILLS_FILE, index=False)
    return data_dir, new


def test_rule_bands():
    assert flat_ground(pd.Series({"slope_pct": 4.0, "altitude_m": 8.0})) == (
        "yes", "gentle ground around the hotel (slope about 4%)")
    assert flat_ground(pd.Series({"slope_pct": 12.0, "altitude_m": 1017.0}))[0] == "unknown"
    no = flat_ground(pd.Series({"slope_pct": 24.0, "altitude_m": 1017.0}))
    assert no[0] == "no" and "steep hillside (the ground slopes about 24%, 1,017 m above sea level)" in no[1]
    assert flat_ground(pd.Series({"slope_pct": float("nan")}))[0] == "unknown"
    assert hill_info(pd.Series({"slope_pct": 24.04, "altitude_m": 1017.4})) == {
        "altitude_m": 1017, "slope_pct": 24.0, "steepness": "steep"}


def test_file_read_and_feature(hill_dirs):
    d = HotelData(*hill_dirs)
    assert d.hills_loaded and any("height and steepness for 3 hotels" in n for n in d.notes)
    h = d.hotels
    assert check_features(h.loc["k-lux"], None)["flat_ground"]["status"] == "no"
    assert check_features(h.loc["k-pool"], None)["flat_ground"]["status"] == "not sure"
    ok = check_features(h.loc["k-cheap"], None)["flat_ground"]
    assert ok["status"] == "yes" and "not checked by reviews" not in ok["why"]
    assert check_features(h.loc["k-far"], None)["flat_ground"]["status"] == "not sure"      # not measured


def test_reviews_can_say_steep(hill_dirs):
    h = HotelData(*hill_dirs).hotels.loc["k-cheap"]
    c1 = {"verified_aspect_facts": ["A steep climb up from the road to the rooms"]}
    f = check_features(h, c1)["flat_ground"]
    assert f["status"] == "no" and f["why"].startswith("measured as gentle ground, but reviews say:")


def test_health_adds_must_only_with_the_file():
    assert health_musts(["mobility"], ["low_steps"], True) == ["low_steps", "flat_ground"]
    assert health_musts(["wheelchair"], [], True) == ["flat_ground"]
    assert health_musts(["heart"], [], True) == []
    assert health_musts(["elderly"], ["low_steps"], False) == ["low_steps"]


def test_knee_pain_leaves_out_steep_hotels(hill_dirs):
    d = HotelData(*hill_dirs)
    result = recommend(make_request(health=["mobility"]), top_k=10, data=d)
    res = result["results"][0]
    hotels = {h["hotel_id"]: h for h in res["ranked_hotels"]}
    assert {h["hotel_id"]: h["hills"]["steepness"] for h in to_contract(result)["ranked_hotels"]}["k-cheap"] == "gentle"
    assert "k-lux" not in hotels and res["removed"].get("must-have 'flat_ground' not met") == 1
    assert hotels["k-pool"]["must_check"]["flat_ground"] == "not sure"
    assert hotels["k-cheap"]["hills"]["steepness"] == "gentle"
    assert any("steep hillside are left out" in n for n in res["notes"])
    # a heart patient is not affected by hills
    res = recommend(make_request(health=["heart"]), top_k=10, data=d)["results"][0]
    assert "flat_ground" not in res["ranked_hotels"][0]["must_check"]


def test_no_file_no_change(data):
    assert data.hills_loaded is False
    res = recommend(make_request(must=["low_steps"], health=["mobility"]), top_k=10, data=data)["results"][0]
    assert all("flat_ground" not in h["must_check"] for h in res["ranked_hotels"])
