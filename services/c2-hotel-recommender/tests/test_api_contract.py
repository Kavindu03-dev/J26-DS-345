"""The API answers in the team contract format (contracts/*.json)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.c2.c1_client import DummyC1
from src.main import app

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"
client = TestClient(app)


def contract(name):
    path = CONTRACTS / name
    if not path.exists():
        pytest.skip(f"{path} not found (run inside the team repo)")
    return json.loads(path.read_text(encoding="utf-8"))


def test_recommendations_match_contract(data):
    jsonschema = pytest.importorskip("jsonschema")
    c2 = contract("c2_hotel_ranking.json")
    body = {"destination": "Kandy", "check_in": "2027-01-20", "check_out": "2027-01-23", "adults": 2,
            "children": 1, "budget_lkr": {"min": 0, "max": 20000}, "interests": ["local food"], "top_k": 3}
    jsonschema.validate(body, c2["request"])
    r = client.post("/recommendations", json=body)
    assert r.status_code == 200, r.text
    answer = r.json()
    jsonschema.validate(answer, c2["response"])
    assert 1 <= len(answer["ranked_hotels"]) <= 3
    assert [h["rank"] for h in answer["ranked_hotels"]] == list(range(1, len(answer["ranked_hotels"]) + 1))
    assert "for_c3" in answer


def test_contract_example_request_runs(data):
    c2 = contract("c2_hotel_ranking.json")
    r = client.post("/recommendations", json=c2["example_request"])     # Nuwara Eliya: not in the test data
    assert r.status_code == 200
    assert isinstance(r.json()["ranked_hotels"], list)


def test_dummy_c1_matches_c1_contract(data):
    jsonschema = pytest.importorskip("jsonschema")
    c1 = contract("c1_aspect_scores.json")
    dummy = DummyC1(data.hotels)
    for hid in data.hotels.index:
        jsonschema.validate(dummy.get(hid), c1["response"])


def test_hotel_details(data):
    r = client.get("/hotels/k-pool")
    assert r.status_code == 200
    assert r.json()["feature_checks"]["pool"]["status"] in ("yes", "no", "not sure")
    assert client.get("/hotels/unknown-id").status_code == 404


def test_no_sentence_endpoint():
    """Understanding the tourist's sentence is Component 4's part: C2 only takes the requirements as JSON."""
    assert client.post("/recommendations/from-text", json={"text": "Hotel in Kandy"}).status_code in (404, 405)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/recommendations/from-text" not in paths


def test_health_and_budget_from_the_json(data):
    """What the sentence part used to work out now comes in the JSON itself."""
    body = {"destination": "Kandy", "check_in": "2026-12-05", "check_out": "2026-12-07", "adults": 2,
            "budget_lkr": {"max": 10000}, "health": ["heart"], "health_consent": False, "top_k": 5,
            "today": "2026-10-19"}
    r = client.post("/recommendations", json=body)
    assert r.status_code == 200, r.text
    answer = r.json()
    assert answer["ranked_hotels"] and answer["town"] == "Kandy"
    assert answer["for_c3"]["health"] == {"consent_given": False}
    for h in answer["ranked_hotels"]:
        assert h["price"]["price_per_night_lkr"] <= 10000
        assert "near_hospital" in h["must_check"]          # heart -> "near a hospital" is a must-have


def test_live_search_takes_the_same_json(data, monkeypatch):
    """The page sends the request JSON (team contract) to the live search too; the service turns it into Output 1."""
    from src.c2.live import search as S
    seen = {}

    def fake_live(request, town, today=None):
        seen.update(request=request, town=town)
        return {"status": "ok", "message": "0 new hotels (test)", "new_hotels": [], "seconds": 0}

    monkeypatch.setattr(S, "run_live_search", fake_live)
    monkeypatch.setenv("C2_LIVE", "1")
    body = {"request": {"destination": "Kandy", "check_in": "2026-12-05", "check_out": "2026-12-07", "adults": 2,
                        "budget_lkr": {"max": 10000}, "health": ["heart"]},
            "town": "Kandy", "top_k": 5, "today": "2026-10-19"}
    r = client.post("/recommendations/live", json=body)
    assert r.status_code == 200, r.text
    assert seen["town"] == "Kandy" and seen["request"]["trip"]["stay_in"] == ["Kandy"]
    assert seen["request"]["hotel"]["must"][:1] == ["budget"] and "near_hospital" in seen["request"]["hotel"]["must"]
    assert r.json()["town"]["town"] == "Kandy"
    bad = dict(body, request={"destination": "Kandy", "check_in": "5 Dec"})
    assert client.post("/recommendations/live", json=bad).status_code == 422


def test_bad_requests_get_a_hint(data):
    r = client.post("/recommendations", json={"text": "Hotel in Kandy for 2 nights"})
    assert r.status_code == 422
    assert "destination" in r.json()["hint"]
    r = client.post("/recommendations", json={"destination": "Kandy", "check_in": "string"})
    assert r.status_code == 422
    r = client.post("/recommendations", json={"destination": "Kandy", "check_in": "2026-12-07",
                                               "check_out": "2026-12-05"})
    assert r.status_code == 422


def test_docs_examples_work(data):
    """The example shown on the /docs page is a request that really works."""
    schema = client.get("/openapi.json").json()["components"]["schemas"]
    example = schema["RecommendationRequest"]["examples"][0]
    r = client.post("/recommendations", json=example)
    assert r.status_code == 200, r.text
    assert "TextRequest" not in schema
