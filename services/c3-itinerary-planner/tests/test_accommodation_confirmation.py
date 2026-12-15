from copy import deepcopy

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from src import main
from src.c4_contract import AccommodationConfirmationRequest, StructuredItineraryRequest


def journey():
    return {
        "schema_version": "1.0", "journey_type": "multi_destination",
        "trip": {"duration_days": 3, "accommodation_nights": 2, "start_date": "2027-01-10",
                 "end_date": "2027-01-13", "party_size": 2},
        "locations": {"starting_location": {"name": "Galle"},
                      "final_destination": {"name": "Anuradhapura"},
                      "must_visit_attractions": ["Temple A"]},
        "constraints": {"daily_start_time": "08:00", "daily_end_time": "18:00",
                        "max_daily_driving_minutes": 240},
        "journey_preferences": {"same_hotel": False, "allow_intermediate_overnight": True,
                                "accommodation_locations_flexible": True},
    }


def provisional():
    chain = [
        {"osm_id": "100", "name": "Galle", "place_type": "city", "source": "openstreetmap_place_node", "latitude": 6.03, "longitude": 80.22},
        {"osm_id": "200", "name": "Kottawa", "place_type": "town", "source": "openstreetmap_place_node", "latitude": 6.843, "longitude": 79.965},
        {"osm_id": "300", "name": "Narammala", "place_type": "town", "source": "openstreetmap_place_node", "latitude": 7.43, "longitude": 80.22},
        {"osm_id": "400", "name": "Anuradhapura", "place_type": "city", "source": "openstreetmap_place_node", "latitude": 8.31, "longitude": 80.40},
    ]
    return {
        "status": "accommodation_required", "endpoint_chain": chain,
        "day_routes": [{"start": {"name": chain[i]["name"], "latitude": chain[i]["latitude"], "longitude": chain[i]["longitude"]},
                        "end": {"name": chain[i + 1]["name"], "latitude": chain[i + 1]["latitude"], "longitude": chain[i + 1]["longitude"]}}
                       for i in range(3)],
        "candidate_expansions": [], "candidate_chains_evaluated": 1,
    }


def selections():
    values = [
        {"overnight_requirement_id": "overnight-day-1-200", "day_number": 1, "place_osm_id": "200",
         "requested_town": "Kottawa", "check_in_date": "2027-01-10", "check_out_date": "2027-01-11",
         "selected_hotel_id": "h-kot", "selected_hotel_name": "Fixture Kottawa Hotel", "hotel_town": "Kottawa",
         "hotel_latitude": 6.844, "hotel_longitude": 79.966, "price_per_night": 10000,
         "total_accommodation_cost": 10000, "currency": "LKR", "nearest_hospital_km": 2.1},
        {"overnight_requirement_id": "overnight-day-2-300", "day_number": 2, "place_osm_id": "300",
         "requested_town": "Narammala", "check_in_date": "2027-01-11", "check_out_date": "2027-01-12",
         "selected_hotel_id": "h-nar", "selected_hotel_name": "Fixture Narammala Hotel", "hotel_town": "Narammala",
         "hotel_latitude": 7.431, "hotel_longitude": 80.221},
    ]
    for item in values:
        recommendation = {"hotel_id": item["selected_hotel_id"], "name": item["selected_hotel_name"],
                          "town": item["hotel_town"], "stay_in": item["requested_town"],
                          "latitude": item["hotel_latitude"], "longitude": item["hotel_longitude"]}
        if "price_per_night" in item:
            recommendation["price_per_night_lkr"] = item["price_per_night"]
            recommendation["total_hotel_cost_lkr"] = item["total_accommodation_cost"]
            recommendation["nearest_hospital_km"] = item["nearest_hospital_km"]
        item["recommendation_source"] = "fixture"
        item["c2_handoff"] = {"trip": {"stay_in": [item["requested_town"]],
                                        "check_in": item["check_in_date"], "check_out": item["check_out_date"]},
                              "recommended_hotels": [recommendation]}
    return values


def request_body():
    request = StructuredItineraryRequest.model_validate(journey())
    plan = provisional()
    return {"schema_version": "1.1", "original_journey_request": journey(),
            "provisional_plan_id": main._provisional_plan_id(request, plan),
            "overnight_requirement_ids": ["overnight-day-1-200", "overnight-day-2-300"],
            "selected_accommodations": selections()}


def catalogue(*, ambiguous=False):
    rows = [
        {"osm_id": "200", "name": "Kottawa", "place_type": "town", "latitude": 6.843, "longitude": 79.965},
        {"osm_id": "300", "name": "Narammala", "place_type": "town", "latitude": 7.43, "longitude": 80.22},
    ]
    if ambiguous:
        rows.append({"osm_id": "201", "name": "Other Kottawa", "place_type": "town", "latitude": 6.8431, "longitude": 79.9651})
    return pd.DataFrame(rows)


def patch_plan(monkeypatch, *, frame=None):
    plan = provisional()
    monkeypatch.setattr(main, "_load_provisional_plan", lambda request, **kwargs: (deepcopy(plan), None))
    monkeypatch.setattr(main, "load_place_catalogue", lambda path: frame if frame is not None else catalogue())
    return plan


def test_confirmation_recomputes_with_multiple_selected_hotel_coordinates(monkeypatch):
    plan = patch_plan(monkeypatch)
    captured = {}

    def fake_replan(request, **kwargs):
        captured.update(kwargs)
        return {"status": "planned", "itinerary": {"days": []}}

    monkeypatch.setattr(main, "_plan_structured_itinerary", fake_replan)
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=request_body())
    assert response.status_code == 200
    assert response.json()["status"] == "planned"
    routes = captured["multi_destination_plan_override"]["day_routes"]
    assert routes[0]["end"]["id"] == "HOTEL:h-kot"
    assert routes[1]["start"] == routes[0]["end"]
    assert routes[1]["end"]["id"] == "HOTEL:h-nar"
    assert routes[2]["start"] == routes[1]["end"]
    assert captured["confirmed_accommodations"][0]["booking_status"] == "not_booked"
    assert captured["confirmed_accommodations"][1]["selected_hotel_id"] == "h-nar"


def test_missing_unknown_and_wrong_night_selections_are_rejected(monkeypatch):
    patch_plan(monkeypatch)
    body = request_body()
    body["selected_accommodations"].pop()
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=body)
    assert response.json()["status"] == "clarification_required"
    assert response.json()["reason_code"] == "accommodation_selection_incomplete_or_unknown"

    body = request_body()
    body["selected_accommodations"][0]["day_number"] = 2
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=body)
    assert response.json()["reason_code"] == "accommodation_selection_invalid"


def test_stale_plan_and_mismatched_osm_place_are_rejected(monkeypatch):
    patch_plan(monkeypatch)
    body = request_body()
    body["provisional_plan_id"] = "0" * 64
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=body)
    assert response.json()["reason_code"] == "provisional_plan_stale_or_mismatched"

    body = request_body()
    body["selected_accommodations"][0]["place_osm_id"] = "999"
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=body)
    assert response.json()["reason_code"] == "accommodation_selection_invalid"


def test_selected_hotel_must_match_per_night_c2_handoff(monkeypatch):
    patch_plan(monkeypatch)
    body = request_body()
    body["selected_accommodations"][0]["c2_handoff"]["recommended_hotels"][0]["latitude"] = 6.80
    response = TestClient(main.app).post("/v1/itinerary/confirm-accommodation", json=body)
    assert response.json()["reason_code"] == "accommodation_selection_invalid"
    assert "latitude" in response.json()["validation_errors"][0]["message"]


def test_invalid_hotel_coordinates_dates_duplicate_ids_and_ambiguous_town_mapping():
    payload = request_body()
    payload["selected_accommodations"][0]["hotel_latitude"] = True
    with pytest.raises(Exception):
        AccommodationConfirmationRequest.model_validate(payload)
    payload = request_body()
    payload["selected_accommodations"][0]["check_out_date"] = "2027-01-10"
    with pytest.raises(ValueError, match="after"):
        AccommodationConfirmationRequest.model_validate(payload)
    payload = request_body()
    payload["selected_accommodations"][1]["overnight_requirement_id"] = payload["selected_accommodations"][0]["overnight_requirement_id"]
    with pytest.raises(ValueError, match="unique"):
        AccommodationConfirmationRequest.model_validate(payload)

    selection = AccommodationConfirmationRequest.model_validate(request_body()).selected_accommodations[0]
    requirement = {"place": {"osm_id": "200", "name": "Kottawa", "latitude": 6.843, "longitude": 79.965},
                   "day_number": 1, "check_in_date": "2027-01-10", "check_out_date": "2027-01-11"}
    assert "ambiguously" in main._validate_hotel_place(selection, requirement, catalogue(ambiguous=True))


def test_unavailable_accommodation_returns_different_provisional_place(monkeypatch):
    first, second = provisional(), provisional()
    second["endpoint_chain"][1] = {**second["endpoint_chain"][1], "osm_id": "201", "name": "Bandaragama"}
    calls = []

    def fake_load(request, **kwargs):
        calls.append(kwargs)
        return (deepcopy(first if len(calls) == 1 else second), None)

    monkeypatch.setattr(main, "_load_provisional_plan", fake_load)
    body = request_body()
    response = TestClient(main.app).post("/v1/itinerary/accommodation-unavailable", json={
        "schema_version": "1.1", "original_journey_request": journey(),
        "provisional_plan_id": body["provisional_plan_id"],
        "overnight_requirement_id": "overnight-day-1-200", "rejected_place_osm_ids": ["200"]})
    assert response.status_code == 200
    assert response.json()["status"] == "accommodation_adjustment_required"
    assert calls[1]["excluded_place_ids_by_layer"] == {0: ["200"]}


def test_repeated_alternative_search_carries_forward_all_rejected_places(monkeypatch):
    first, second, third = provisional(), provisional(), provisional()
    second["endpoint_chain"][1] = {**second["endpoint_chain"][1], "osm_id": "201", "name": "Homagama"}
    third["endpoint_chain"][1] = {**third["endpoint_chain"][1], "osm_id": "202", "name": "Nagoda"}
    calls = []

    def fake_load(request, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return deepcopy(first), None
        if len(calls) == 2:
            return deepcopy(second), None
        if len(calls) == 3:
            return deepcopy(second), None
        return deepcopy(third), None

    monkeypatch.setattr(main, "_load_provisional_plan", fake_load)
    body = request_body()
    client = TestClient(main.app)
    initial_alternative = client.post("/v1/itinerary/accommodation-unavailable", json={
        "schema_version": "1.1", "original_journey_request": journey(),
        "provisional_plan_id": body["provisional_plan_id"],
        "overnight_requirement_id": "overnight-day-1-200", "rejected_place_osm_ids": ["200"]}).json()
    assert initial_alternative["status"] == "accommodation_adjustment_required"

    repeated_alternative = client.post("/v1/itinerary/accommodation-unavailable", json={
        "schema_version": "1.1", "original_journey_request": journey(),
        "provisional_plan_id": initial_alternative["provisional_plan_id"],
        "overnight_requirement_id": "overnight-day-1-201",
        "rejected_place_osm_ids": [*initial_alternative["rejected_place_osm_ids"], "201"]}).json()
    assert repeated_alternative["status"] == "accommodation_adjustment_required"
    assert repeated_alternative["overnight_requirements"][0]["place"]["osm_id"] == "202"
    assert calls[3]["excluded_place_ids_by_layer"] == {0: ["200", "201"]}


def test_existing_single_hotel_contract_remains_valid():
    original = StructuredItineraryRequest.model_validate({
        "journey_type": "fixed_base_multi_day", "trip": {"duration_days": 2},
        "locations": {"starting_location": {"name": "Kandy"}, "final_destination": {"name": "Kandy"}},
        "hotel": {"recommended_hotels": [{"hotel_id": "c2-k1", "name": "Hotel", "town": "Kandy",
                  "latitude": 7.29, "longitude": 80.63}], "selected_hotel_id": "c2-k1"}})
    assert original.hotel.selected_hotel_id == "c2-k1"


def test_actual_osrm_daily_lower_bound_is_proven_infeasible(monkeypatch):
    request = StructuredItineraryRequest.model_validate(journey())
    monkeypatch.setattr(main, "get_osrm_route", lambda *args, **kwargs: {"duration": 240 * 60 + 1})
    monkeypatch.setattr(main, "plan_itinerary", lambda request: pytest.fail("proven lower bound must stop before the optimizer"))
    result = main._plan_structured_itinerary(request, multi_destination_plan_override=provisional(),
                                             confirmed_accommodations=[{"booking_status": "not_booked"}])
    assert result["status"] == "infeasible"
    assert result["reason_code"] == "selected_hotel_daily_driving_lower_bound_exceeds_limit"


def test_optimizer_no_solution_without_proof_is_not_reported_as_infeasible(monkeypatch):
    request = StructuredItineraryRequest.model_validate(journey())
    monkeypatch.setattr(main, "get_osrm_route", lambda *args, **kwargs: {"duration": 60})
    monkeypatch.setattr(main, "plan_itinerary", lambda request: (_ for _ in ()).throw(
        main.HTTPException(status_code=500, detail="OR-Tools did not produce a feasible itinerary (search status: ROUTING_FAIL).")))
    result = main._plan_structured_itinerary(request, multi_destination_plan_override=provisional(),
                                             confirmed_accommodations=[{"booking_status": "not_booked"}])
    assert result["status"] == "search_incomplete"
    assert result["reason_code"] == "optimizer_returned_no_solution_without_infeasibility_proof"


def test_confirmation_replanning_preserves_original_required_attractions_and_constraints(monkeypatch):
    payload = journey()
    payload["locations"]["must_visit_attractions"] = ["Temple A"]
    payload["constraints"]["require_verified_opening_hours"] = True
    request = StructuredItineraryRequest.model_validate(payload)
    captured = {}
    monkeypatch.setattr(main, "get_osrm_route", lambda *args, **kwargs: {"duration": 60})
    monkeypatch.setattr(main, "plan_itinerary", lambda normalized: (captured.setdefault("normalized", normalized), {"status": "success"})[1])
    result = main._plan_structured_itinerary(request, multi_destination_plan_override=provisional(),
                                             confirmed_accommodations=[{"booking_status": "not_booked"}])
    assert result["status"] == "planned"
    trip = captured["normalized"].trip
    assert trip.want_to_visit == ["Temple A"]
    assert trip.require_verified_opening_hours is True
    assert trip.max_daily_driving_minutes == 240
