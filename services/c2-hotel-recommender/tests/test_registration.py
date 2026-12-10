"""The SLTDA register check: a line on every hotel, the "registered" must-have, a registered hotel nearby."""
import pandas as pd
import pytest

from src.c2 import settings
from src.c2.data import HotelData
from src.c2.output import contract_hotel
from src.c2.ranker import recommend, registration_sentences
from src.c2.registration import Registration
from tests.helpers import make_request, make_sltda_file


@pytest.fixture(scope="module")
def sltda_file(tmp_path_factory):
    return make_sltda_file(tmp_path_factory.mktemp("sltda"))


@pytest.fixture(scope="module")
def reg_data(fixture_dirs, sltda_file):
    return HotelData(*fixture_dirs, registration_file=sltda_file)


def hotels(result):
    return {h["hotel_id"]: h for h in result["results"][0]["ranked_hotels"]}


def test_the_answers_and_sentences(sltda_file):
    r = Registration(sltda_file)
    assert r.loaded and r.counts == {"valid": 3, "not_found": 2, "possible": 1, "not_renewed": 1}
    pool = r.for_hotel("k-pool")
    assert pool["status"] == "valid" and pool["label"] == "SLTDA registered"
    assert pool["official_name"] == "Kandy Pool Hotel" and pool["class"] == "Classified Hotels, grade B"
    assert "SLTDA/SQA/CH/101" in pool["sentence"] and "31 Dec 2030" in pool["sentence"]
    assert r.for_hotel("k-lux")["class"] == "Star Class Hotels, 5 stars"
    assert r.for_hotel("k-far")["status"] == "not_renewed" and "not renewed" in r.for_hotel("k-far")["sentence"]
    assert "could not confirm" in r.for_hotel("k-closed")["sentence"]
    missing = r.for_hotel("k-cheap")
    assert missing["status"] == "not_found" and missing["registration_number"] is None
    assert "does not mean it is illegal" in missing["sentence"]
    assert r.for_hotel("g-town")["status"] == "not_checked"           # not in the file
    # as a must-have: yes only with a valid licence, never "no" (so never removed)
    assert r.check("k-pool")["status"] == "yes"
    assert {r.check(h)["status"] for h in ("k-cheap", "k-closed", "k-far", "g-town")} == {"not sure"}


def test_newest_file_laptop_or_cloud(tmp_path, monkeypatch, sltda_file):
    """The newest date wins; on the same date the cloud file (data/sltda/match, gzipped) wins."""
    clean, cloud = tmp_path / "output_clean_v5", tmp_path / "cloud_match"
    clean.mkdir()
    cloud.mkdir()
    monkeypatch.delenv("C2_SLTDA_MATCH", raising=False)
    monkeypatch.setenv("C2_WEEKLY_SLTDA_DIR", str(cloud))
    m = pd.read_csv(sltda_file)
    m.to_csv(clean / "hotel_sltda_match_2026-11-29.csv", index=False, encoding="utf-8-sig")
    assert settings.sltda_match_file(clean).name == "hotel_sltda_match_2026-11-29.csv"
    m.to_csv(cloud / "hotel_sltda_match_2026-11-29.csv.gz", index=False, encoding="utf-8-sig")
    assert settings.sltda_match_file(clean).name == "hotel_sltda_match_2026-11-29.csv.gz"
    m.assign(register_date="2027-01-03").to_csv(cloud / "hotel_sltda_match_2027-01-03.csv.gz", index=False,
                                                encoding="utf-8-sig")
    newest = settings.sltda_match_file(clean)
    assert newest.name == "hotel_sltda_match_2027-01-03.csv.gz"
    r = Registration(newest)                                   # a gzipped file with a BOM reads the same
    assert r.loaded and r.register_date == "2027-01-03" and r.for_hotel("k-pool", "2027-01-05")["status"] == "valid"
    monkeypatch.setenv("C2_SLTDA_MATCH", "off")
    assert settings.sltda_match_file(clean) is None


def test_licence_date_passed(sltda_file):
    """Most licences end on 31 Dec: after that our copy of the register cannot say if they were renewed."""
    r = Registration(sltda_file)
    assert r.for_hotel("k-pool", "2030-12-31")["status"] == "valid"
    later = r.for_hotel("k-pool", "2031-01-05")
    assert later["status"] == "licence_unknown" and "cannot see yet if it was renewed" in later["sentence"]
    assert "29 Nov 2026" in later["sentence"]
    assert r.check("k-pool", "2031-01-05")["status"] == "not sure"
    assert "download the register again" in r.note


def test_no_file_changes_nothing(data):
    assert not data.registration.loaded
    for h in hotels(recommend(make_request(), top_k=10, data=data)).values():
        assert h["registration"]["status"] == "not_checked" and h["registered_nearby"] is None
        assert "SLTDA" not in h["explanation"]


def test_every_hotel_gets_a_registration_line(reg_data):
    found = hotels(recommend(make_request(), top_k=10, data=reg_data))
    assert found
    for hid, h in found.items():
        assert h["registration"]["sentence"] in h["explanation"]
    assert found["k-pool"]["registration"]["status"] == "valid"


def test_registered_must_never_removes_a_hotel(reg_data):
    plain = hotels(recommend(make_request(), top_k=10, data=reg_data))
    result = recommend(make_request(must=["registered"]), top_k=10, data=reg_data)
    found = result["results"][0]["ranked_hotels"]
    assert {h["hotel_id"] for h in found} == set(plain)                # same hotels, only the order changes
    assert not any("registered" in k for k in result["results"][0]["removed"])
    flags = [h["musts_confirmed"] for h in found]
    assert flags == sorted(flags, reverse=True)                        # registered first
    assert {h["hotel_id"] for h in found if h["musts_confirmed"]} == {"k-pool", "k-lux"}
    assert any("Registered with SLTDA (licence valid)" in n for n in result["results"][0]["notes"])


def test_registered_hotel_nearby(reg_data):
    found = hotels(recommend(make_request(), top_k=10, data=reg_data))
    near = found["k-cheap"]["registered_nearby"]                       # not found -> a registered one 0.3 km away
    assert near["hotel_id"] == "k-pool" and near["km_away"] <= 3       # the cheapest (k-lux: dearer, overpriced)
    assert near["extra_per_night_lkr"] == near["price_per_night_lkr"] - found["k-cheap"]["price"]["price_per_night_lkr"]
    assert near["sentence"].startswith("Registered option nearby") and near["sentence"] in found["k-cheap"]["explanation"]
    assert "overpriced" in near["sentence"]
    assert found["k-pool"]["registered_nearby"] is None                # already registered
    assert found["k-far"]["registered_nearby"] is None                 # 14 km out of town: nothing within 3 km


def test_nearby_meets_the_same_must_haves(reg_data):
    found = hotels(recommend(make_request(bmax=10000), top_k=10, data=reg_data))
    assert "k-lux" not in found                                        # Rs 45,000: over the budget
    assert found["k-cheap"]["registered_nearby"]["hotel_id"] == "k-pool"


def test_register_line_is_empty_without_the_file(data, reg_data):
    assert registration_sentences(data, data.registration.for_hotel("k-cheap"), None) == ""
    line = registration_sentences(reg_data, reg_data.registration.for_hotel("k-cheap"), None)
    assert line.startswith(" Not found in the SLTDA register")


def test_output_has_registration(reg_data):
    h = recommend(make_request(), top_k=3, data=reg_data)["results"][0]["ranked_hotels"][0]
    out = contract_hotel(h)
    assert out["registration"]["status"] in ("valid", "not_renewed", "possible", "not_found", "not_checked")
    assert "registered_nearby" in out


def test_registered_from_the_json(reg_data):
    """ "registered" comes in the JSON: as a must-have ("must": ["registered"]) or a wish ({"registered": "high"})."""
    from src.c2.output import contract_request_to_internal
    req = contract_request_to_internal({"destination": "Kandy", "check_in": "2026-12-05", "check_out": "2026-12-07",
                                        "adults": 2, "must": ["registered"], "wishes": {"pool": "medium"}})
    assert "registered" in req["hotel"]["must"]
    res = recommend(req, top_k=10, data=reg_data, today="2026-10-19")["results"][0]
    assert all(h["must_check"]["registered"] in ("yes", "not sure") for h in res["ranked_hotels"])
