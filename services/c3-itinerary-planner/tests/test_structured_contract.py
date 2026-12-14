from copy import deepcopy
from multiprocessing import get_context

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from src.c4_contract import StructuredItineraryRequest, internal_plan_payload
from src.journey_type import determine_journey_type
from src import main
from src.adapters.c2_adapter import adapt_c2_handoff


def _acquire_pipeline_process_lock(ready, acquired):
    ready.set()
    with main.pipeline_process_lock():
        acquired.set()


def fixed_request(**updates):
    data = {
        "schema_version": "1.0",
        "journey_type": "fixed_base_multi_day",
        "trip": {"duration_days": 3, "accommodation_nights": 2, "start_date": "2027-01-10", "end_date": "2027-01-13", "party_size": 2, "currency": "LKR"},
        "locations": {"starting_location": {"name": "Kandy"}, "final_destination": {"name": "Kandy"}},
        "constraints": {"daily_start_time": "09:00:00", "daily_end_time": "18:00:00", "transportation_mode": "driving"},
        "preferences": {"attraction_interests": ["nature"], "restaurant_cuisines": {"sri_lankan": 5}},
        "journey_preferences": {"same_hotel": True, "return_to_start": True},
        "hotel": {"recommended_hotels": [{"hotel_id": "k1", "name": "Kandy hotel", "town": "Kandy", "latitude": 7.29, "longitude": 80.63, "price_per_night": 20000, "total_accommodation_cost": 40000}], "selected_hotel_id": "k1"},
    }
    for path, value in updates.items():
        section, field = path.split(".")
        data.setdefault(section, {})
        data[section][field] = value
    return data


def single_day_request(*, end=None, return_to_start=False, constraints=None):
    start = {"name": "Kandy start", "coordinates": {"latitude": 7.2906, "longitude": 80.6337}}
    locations = {"starting_location": start, "must_visit_attractions": ["Attraction A"]}
    if end is not None:
        locations["final_destination"] = end
    return {
        "schema_version": "1.0", "journey_type": "single_day",
        "trip": {"duration_days": 1, "start_date": "2027-01-10", "end_date": "2027-01-11"},
        "locations": locations,
        "constraints": constraints or {"daily_start_time": "09:00", "daily_end_time": "18:00"},
        "journey_preferences": {"return_to_start": return_to_start},
    }


def test_valid_fixed_base_adapts_to_existing_request():
    request = StructuredItineraryRequest.model_validate(fixed_request())
    decision = determine_journey_type(request)
    internal, unsupported = internal_plan_payload(request)
    another_internal, _ = internal_plan_payload(request)
    assert decision.journey_type == "fixed_base_multi_day"
    assert not unsupported
    assert internal["hotel"]["hotel_id"] == "k1"
    assert internal["trip"]["num_days"] == 3
    assert internal["restaurant_preferences"]["cuisine_preferences"] == {"sri_lankan": 5}
    assert internal["context"]["accommodation_nights"] == 2
    assert internal["trip_id"] != another_internal["trip_id"]
    assert internal["trip"]["spatial_temporal_constraints"] is True


@pytest.mark.parametrize("payload,expected", [
    ({"journey_type": "single_day", "trip": {"duration_days": 1}, "locations": {"starting_location": {"name": "Kandy"}}}, "single_day"),
    ({"journey_type": "multi_destination", "trip": {"duration_days": 6}, "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Anuradhapura"}}}, "multi_destination"),
])
def test_unsupported_journey_classification(payload, expected):
    request = StructuredItineraryRequest.model_validate(payload)
    assert determine_journey_type(request).journey_type == expected


def test_nearby_attractions_with_fixed_hotel_are_not_multidestination():
    request = StructuredItineraryRequest.model_validate(fixed_request())
    # The model distinguishes attraction names from destination locations.
    request.locations.must_visit_attractions = ["Temple A", "Lake B"]
    assert determine_journey_type(request).journey_type == "fixed_base_multi_day"


def test_missing_locations_requires_clarification():
    request = StructuredItineraryRequest.model_validate({"trip": {"duration_days": 3}})
    decision = determine_journey_type(request)
    assert decision.clarification_required


def test_contradictory_journey_preferences_require_clarification():
    data = fixed_request()
    data["journey_preferences"]["same_hotel"] = False
    request = StructuredItineraryRequest.model_validate(data)
    decision = determine_journey_type(request)
    assert decision.clarification_required
    assert "conflicts" in decision.reason


@pytest.mark.parametrize("change", [
    {"trip.duration_days": 0},
    {"trip.start_date": "2027-02-30"},
    {"trip.end_date": "2027-01-12"},
    {"trip.total_budget": 0},
    {"constraints.daily_end_time": "08:00"},
    {"constraints.max_daily_driving_minutes": 0},
])
def test_invalid_trip_dates_durations_time_and_budget(change):
    with pytest.raises(ValueError):
        StructuredItineraryRequest.model_validate(fixed_request(**change))


@pytest.mark.parametrize("field,value", [("latitude", 91), ("longitude", -181), ("latitude", True)])
def test_invalid_hotel_coordinates(field, value):
    data = fixed_request()
    data["hotel"]["recommended_hotels"][0][field] = value
    with pytest.raises(ValueError):
        StructuredItineraryRequest.model_validate(data)


def test_invalid_hotel_selection():
    with pytest.raises(ValueError, match="selected_hotel_id"):
        StructuredItineraryRequest.model_validate(fixed_request(**{"hotel.selected_hotel_id": "missing"}))


def test_health_requires_explicit_consent():
    with pytest.raises(ValueError, match="consent"):
        StructuredItineraryRequest.model_validate({**fixed_request(), "health": {"medical_requirements": ["mobility"]}})
    request = StructuredItineraryRequest.model_validate({**fixed_request(), "health": {"consent_given": True, "medical_requirements": ["mobility"]}})
    _, unsupported = internal_plan_payload(request)
    assert "medical-requirement-aware optimization" in unsupported


def test_restaurant_preference_override_and_unsupported_constraints():
    data = fixed_request()
    data["preferences"].update(dietary_requirements=["vegetarian"], meal_budget=1000)
    request = StructuredItineraryRequest.model_validate(data)
    _, unsupported = internal_plan_payload(request)
    assert "dietary filtering" in unsupported
    assert "meal-budget optimization" in unsupported


@pytest.mark.parametrize("updates,expected", [
    ({"preferences.attraction_interests": ["waterfalls"]}, "unmapped attraction interests"),
    ({"locations.flexible_visiting_order": False}, "fixed destination visiting order"),
])
def test_unenforced_attraction_preferences_are_not_silently_accepted(updates, expected):
    request = StructuredItineraryRequest.model_validate(fixed_request(**updates))
    _, unsupported = internal_plan_payload(request)
    assert any(item.startswith(expected) for item in unsupported)


def test_api_returns_data_unavailable_when_place_catalogue_is_missing(monkeypatch, tmp_path):
    client = TestClient(main.app)
    monkeypatch.setattr(main, "plan_itinerary", lambda request: pytest.fail("pipeline must not run"))
    monkeypatch.setattr(main, "PLACE_CATALOGUE_FILE", tmp_path / "missing_places.csv")
    response = client.post("/v1/itinerary/plan", json={"journey_type": "multi_destination", "trip": {"duration_days": 5}, "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Anuradhapura"}}})
    assert response.status_code == 200
    assert response.json()["status"] == "data_unavailable"
    assert response.json()["journey_type"] == "multi_destination"
    assert response.json()["reason_code"] == "place_catalogue_unavailable"


def test_multi_destination_response_keeps_provisional_hotel_requirement(monkeypatch, tmp_path):
    client = TestClient(main.app)
    poi_path = tmp_path / "poi.csv"
    pd.DataFrame(columns=["poi_id", "name", "latitude", "longitude", "preference_score"]).to_csv(poi_path, index=False)
    monkeypatch.setattr(main, "PLACE_CATALOGUE_FILE", tmp_path / "places.csv")
    monkeypatch.setattr(main, "load_place_catalogue", lambda path: pd.DataFrame())
    monkeypatch.setattr(main, "POI_SCORE_FILE", poi_path)
    monkeypatch.setattr(main, "DESTINATION_MASTER_FILE", tmp_path / "missing_master.csv")
    monkeypatch.setattr(main, "plan_provisional_multi_destination", lambda *a, **k: {
        "status": "accommodation_required",
        "day_routes": [{"start": {"name": "Galle", "latitude": 6.0, "longitude": 80.0},
                        "end": {"name": "Test Town", "latitude": 6.5, "longitude": 80.5}},
                       {"start": {"name": "Test Town", "latitude": 6.5, "longitude": 80.5},
                        "end": {"name": "Matara", "latitude": 5.9, "longitude": 80.6}}],
        "endpoint_chain": [
            {"osm_id": "10", "name": "Galle", "place_type": "city", "latitude": 6.0, "longitude": 80.0, "source": "openstreetmap_place_node"},
            {"osm_id": "20", "name": "Test Town", "place_type": "town", "latitude": 6.5, "longitude": 80.5, "source": "openstreetmap_place_node"},
            {"osm_id": "30", "name": "Matara", "place_type": "city", "latitude": 5.9, "longitude": 80.6, "source": "openstreetmap_place_node"},
        ],
        "candidate_expansions": [], "candidate_chains_evaluated": 1,
        "reference_route_distance_m": 1234, "reference_route_duration_s": 600,
        "search_method": "test",
    })
    monkeypatch.setattr(main, "plan_itinerary", lambda request: {"days": []})
    payload = {"journey_type": "multi_destination", "trip": {"duration_days": 2, "accommodation_nights": 1,
        "start_date": "2027-01-10", "end_date": "2027-01-12", "party_size": 2},
        "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Matara"}},
        "journey_preferences": {"allow_intermediate_overnight": True, "same_hotel": False,
                                 "accommodation_preferences": {"preferred_type": "guesthouse"}}}
    response = client.post("/v1/itinerary/plan", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accommodation_required"
    requirement = body["overnight_requirements"][0]
    assert requirement["place"]["osm_id"] == "20"
    assert requirement["check_in_date"] == "2027-01-10"
    assert requirement["check_out_date"] == "2027-01-11"
    assert requirement["accommodation_status"] == "unconfirmed"
    assert requirement["accommodation_preferences"] == {"preferred_type": "guesthouse"}
    assert requirement["hotel_recommendation_requirement"]["requires_explicit_hotel_selection"] is True


def test_api_fixed_base_reuses_existing_pipeline_handler(monkeypatch):
    client = TestClient(main.app)
    captured = {}
    def fake_plan(request):
        captured["request"] = request
        return {"status": "success"}
    monkeypatch.setattr(main, "plan_itinerary", fake_plan)
    response = client.post("/v1/itinerary/plan", json=fixed_request())
    assert response.status_code == 200
    assert response.json()["status"] == "planned"
    assert captured["request"].hotel.hotel_id == "k1"
    assert captured["request"].trip.num_days == 3


@pytest.mark.parametrize("end,return_to_start,expected_name", [
    ({"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}, False, "Peradeniya"),
    (None, True, "Kandy start"),
])
def test_single_day_hotel_free_adapter_supports_independent_or_round_trip_anchors(end, return_to_start, expected_name):
    request = StructuredItineraryRequest.model_validate(single_day_request(end=end, return_to_start=return_to_start))
    internal, unsupported = internal_plan_payload(request)
    normalized = main.PlanRequest.model_validate(internal)
    assert not unsupported
    assert normalized.hotel is None
    assert normalized.trip.route_start.name == "Kandy start"
    assert normalized.trip.route_end.name == expected_name
    assert normalized.trip.spatial_temporal_constraints is True
    assert normalized.trip.want_to_visit == ["Attraction A"]


def test_single_day_api_preserves_hotel_free_request_and_daily_drive_limit(monkeypatch):
    captured = {}
    monkeypatch.setattr(main, "plan_itinerary", lambda request: (captured.setdefault("request", request), {"status": "success"})[1])
    payload = single_day_request(
        end={"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}},
        constraints={"daily_start_time": "09:15", "daily_end_time": "18:00", "max_daily_driving_minutes": 120},
    )
    response = TestClient(main.app).post("/v1/itinerary/plan", json=payload)
    assert response.status_code == 200
    assert response.json()["status"] == "planned"
    adapted = captured["request"]
    assert adapted.hotel is None
    assert adapted.trip.max_daily_driving_minutes == 120
    assert adapted.trip.day_start_minute_of_day == 555
    assert adapted.trip.route_end.name == "Peradeniya"


def test_structured_api_converts_required_route_failure_to_infeasible(monkeypatch):
    def fail(_request):
        from fastapi import HTTPException
        raise HTTPException(status_code=500, detail="No feasible itinerary satisfies required attraction constraints.")
    monkeypatch.setattr(main, "plan_itinerary", fail)
    response = TestClient(main.app).post("/v1/itinerary/plan", json=single_day_request(return_to_start=True))
    assert response.status_code == 200
    assert response.json()["status"] == "infeasible"
    assert response.json()["itinerary"] is None


def test_structured_api_does_not_call_solver_timeout_infeasible(monkeypatch):
    def timeout(_request):
        from fastapi import HTTPException
        raise HTTPException(status_code=500, detail="OR-Tools reached its search time limit without finding a feasible itinerary; infeasibility was not proven.")
    monkeypatch.setattr(main, "plan_itinerary", timeout)
    response = TestClient(main.app).post("/v1/itinerary/plan", json=single_day_request(return_to_start=True))
    assert response.status_code == 200
    assert response.json()["status"] == "not_solved"
    assert response.json()["reason_code"] == "solver_timeout"


def test_api_does_not_run_fixed_pipeline_with_unenforced_constraints(monkeypatch):
    client = TestClient(main.app)
    monkeypatch.setattr(main, "plan_itinerary", lambda request: pytest.fail("pipeline must not run"))
    data = fixed_request()
    data["preferences"]["dietary_requirements"] = ["halal"]
    response = client.post("/v1/itinerary/plan", json=data)
    assert response.status_code == 200
    assert response.json()["status"] == "unsupported_constraints"
    assert "dietary filtering" in response.json()["not_enforced"]


def test_new_verified_c2_handoff_alias_and_conflict():
    handoff = {"for_c3": {"tourist_trip_details": {"check_in": "2027-01-01", "check_out": "2027-01-03", "nights": 2}, "recommended_hotels": [{"hotel_id": "h", "name": "Hotel", "town": "Kandy", "latitude": 7.29, "longitude": 80.63}], "interests": [], "health": {"consent_given": False}}, "selected_hotel_id": "h"}
    assert adapt_c2_handoff(handoff)["trip"]["num_days"] == 2
    assert main.PlanRequest.model_validate(handoff).trip.num_days == 2
    both = deepcopy(handoff)
    both["for_c3"]["trip"] = {"check_in": "2027-01-01", "check_out": "2027-01-04"}
    with pytest.raises(ValueError, match="conflict"):
        adapt_c2_handoff(both)
    with pytest.raises(ValueError, match="conflict"):
        main.PlanRequest.model_validate(both)


def test_pipeline_lock_serializes_separate_processes():
    context = get_context("spawn")
    ready = context.Event()
    acquired = context.Event()
    process = context.Process(target=_acquire_pipeline_process_lock, args=(ready, acquired))
    with main.pipeline_process_lock():
        process.start()
        assert ready.wait(10)
        assert not acquired.wait(0.25)
    assert acquired.wait(10)
    process.join(10)
    assert process.exitcode == 0
