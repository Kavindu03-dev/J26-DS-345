from decimal import Decimal

import pytest

from src.c4_contract import StructuredItineraryRequest
from src.c4_contract import internal_plan_payload
from src.cost_model import assess_itinerary_costs


def request(**updates):
    data = {
        "schema_version": "1.1", "journey_type": "single_day",
        "trip": {"duration_days": 1, "party_size": 2, "total_budget": 10000, "currency": "LKR"},
        "locations": {"starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.29, "longitude": 80.63}},
                      "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}},
        "budget_assessment_mode": "advisory",
    }
    data.update(updates)
    return StructuredItineraryRequest.model_validate(data)


def response(*stops, distance=12.5):
    return {"journey_type": "single_day", "itinerary": {"days": [{"day": 1,
        "route": {"distance_km": distance}, "stops": list(stops), "recommended_restaurants": []}]}}


def test_missing_costs_are_unknown_and_not_zero():
    result = assess_itinerary_costs(request(), response(), destination_master_path=None)
    assert result["status"] == "budget_feasibility_unknown"
    assert result["category_subtotals"]["attraction"] is None
    assert result["total_accounted_expenditure"] == "0.00"  # explicit no-overnight, not missing-cost imputation
    assert result["missing_cost_categories"] == ["transportation", "attraction", "meal", "other"]
    assert result["complete_estimated_total"] is None
    assert result["remaining_is_savings"] is False
    assert all(row["amount"] is None for row in result["cost_records"] if row["category"] in {"transportation", "meal"})


def test_per_kilometre_transport_uses_actual_route_distance_and_explicit_vehicle_count():
    req = request(cost_assumptions={"transportation": {"method": "per_km", "cost_per_km": "40.25", "vehicle_quantity": 1}})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    transport = result["category_subtotals"]["transportation"]
    assert transport == "503.13"
    record = next(r for r in result["cost_records"] if r["category"] == "transportation")
    assert record["estimation_method"] == "per_km"
    assert "inclusive of fuel" in record["note"]


def test_fuel_estimate_and_non_overlapping_parameters():
    req = request(cost_assumptions={"transportation": {"method": "fuel", "fuel_price_per_litre": "350.00",
                                                       "fuel_efficiency_km_per_litre": "10", "vehicle_quantity": 2}})
    result = assess_itinerary_costs(req, response(distance=100), destination_master_path=None)
    assert result["category_subtotals"]["transportation"] == "7000.00"
    assert "Fuel-only" in next(r["note"] for r in result["cost_records"] if r["category"] == "transportation")
    with pytest.raises(ValueError, match="only the parameters"):
        request(cost_assumptions={"transportation": {"method": "fuel", "fuel_price_per_litre": 350,
                                                      "fuel_efficiency_km_per_litre": 10, "vehicle_quantity": 1,
                                                      "cost_per_km": 20}})
    with pytest.raises(ValueError):
        request(cost_assumptions={"transportation": {"method": "fuel", "fuel_price_per_litre": 350,
                                                      "fuel_efficiency_km_per_litre": 0, "vehicle_quantity": 1}})


@pytest.mark.parametrize("amount", ["-1", "NaN", "Infinity"])
def test_malformed_or_negative_costs_are_rejected(amount):
    with pytest.raises(ValueError):
        request(cost_assumptions={"transportation": {"method": "fixed_trip", "amount": amount}})


def test_unsupported_currency_is_an_explicit_capability_result():
    req = request(cost_assumptions={"currency": "USD"})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["status"] == "unsupported"
    assert result["reason_code"] == "unsupported_cost_currency"


def test_accommodation_total_prevents_nightly_double_counting_and_multiple_stays_sum():
    req = request(trip={"duration_days": 3, "accommodation_nights": 2, "party_size": 2,
                        "total_budget": 10000, "currency": "LKR"})
    hotels = [
        {"selected_hotel_id": "fixture-a", "recommendation_source": "fixture", "total_accommodation_cost": 12000,
         "price_per_night": 6000, "check_in_date": "2027-01-10", "check_out_date": "2027-01-11", "day_number": 1},
        {"selected_hotel_id": "fixture-b", "recommendation_source": "fixture", "total_accommodation_cost": 9000,
         "price_per_night": 9000, "check_in_date": "2027-01-11", "check_out_date": "2027-01-12", "day_number": 2},
    ]
    result = assess_itinerary_costs(req, {"journey_type": "multi_destination", **response().copy(),
        "overnight_requirements": []}, confirmed_accommodations=hotels)
    assert result["category_subtotals"]["accommodation"] == "21000.00"
    assert len([r for r in result["cost_records"] if r["category"] == "accommodation"]) == 2
    assert all(r["evidence_status"] == "fixture_amount" for r in result["cost_records"] if r["category"] == "accommodation")
    assert result["status"] == "exceeds_budget_under_assumptions"


def test_fixed_base_c2_total_cost_is_counted_once():
    req = request(trip={"duration_days": 2, "accommodation_nights": 1, "party_size": 2},
        journey_type="fixed_base_multi_day",
        hotel={"recommended_hotels": [{"hotel_id": "c2-k1", "name": "Hotel", "town": "Kandy",
            "latitude": 7.29, "longitude": 80.63, "price_per_night": 5000, "total_accommodation_cost": 5000}],
            "selected_hotel_id": "c2-k1"})
    result = assess_itinerary_costs(req, {"journey_type": "fixed_base_multi_day", **response()}, destination_master_path=None)
    assert result["category_subtotals"]["accommodation"] == "5000.00"
    assert len([r for r in result["cost_records"] if r["category"] == "accommodation"]) == 1
    assert "prevent double-counting" in next(r["estimation_method"] for r in result["cost_records"] if r["category"] == "accommodation")


def test_per_night_accommodation_requires_explicit_rooms_and_nights():
    req = request(trip={"duration_days": 3, "accommodation_nights": 2, "party_size": 2})
    hotel = {"hotel_id": "c2-id", "price_per_night": 5000, "total_accommodation_cost": None}
    result = assess_itinerary_costs(req, response(), confirmed_accommodations=[hotel], destination_master_path=None)
    assert result["category_subtotals"]["accommodation"] is None
    assert "accommodation" in result["missing_cost_categories"]


def test_explicit_room_and_night_quantities_calculate_accommodation_estimate():
    req = request(trip={"duration_days": 4, "accommodation_nights": 3, "party_size": 2},
        hotel={"recommended_hotels": [{"hotel_id": "h-1", "name": "Fixture", "town": "Kandy",
            "latitude": 7.29, "longitude": 80.63, "price_per_night": 5000}], "selected_hotel_id": "h-1"},
        cost_assumptions={"accommodation_estimates": [{"selected_hotel_id": "h-1", "amount": "5000",
            "pricing_basis": "per_night_per_room", "room_quantity": 2, "night_quantity": 3}]})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["category_subtotals"]["accommodation"] == "30000.00"
    record = next(r for r in result["cost_records"] if r["category"] == "accommodation")
    assert record["evidence_status"] == "user_estimate"
    assert record["quantity"] == "6"


@pytest.mark.parametrize(("basis", "rooms", "expected"), [
    ("per_stay_per_night", 2, "10000.00"),
    ("per_room_per_night", 2, "20000.00"),
    (None, 2, None),
])
def test_nightly_price_basis_prevents_double_multiplying_c2_all_room_price(basis, rooms, expected):
    req = request(trip={"duration_days": 3, "accommodation_nights": 2, "party_size": 2})
    hotel = {"hotel_id": "h", "recommendation_source": "component_2", "price_per_night": 5000,
             "total_accommodation_cost": None, "price_pricing_basis": basis, "room_quantity": rooms,
             "check_in_date": "2027-01-10", "check_out_date": "2027-01-12", "day_number": 1}
    result = assess_itinerary_costs(req, response(), confirmed_accommodations=[hotel], destination_master_path=None)
    assert result["category_subtotals"]["accommodation"] == expected
    if basis == "per_stay_per_night":
        assert result["cost_records"][0]["evidence_status"] == "derived_estimate"
        assert "all-rooms" in result["cost_records"][0]["source"]


def test_provisional_accommodation_remains_unknown_without_explicit_estimate():
    req = request(trip={"duration_days": 2, "accommodation_nights": 1, "party_size": 2})
    itinerary = {"journey_type": "multi_destination", "itinerary": {"days": []},
                 "overnight_requirements": [{"requirement_id": "overnight-day-1-123", "day_number": 1,
                    "check_in_date": "2027-01-10", "place": {"osm_id": "123", "name": "Test"}}]}
    result = assess_itinerary_costs(req, itinerary, destination_master_path=None)
    record = next(r for r in result["cost_records"] if r["category"] == "accommodation")
    assert record["amount"] is None
    assert record["evidence_status"] == "unavailable"


def test_attraction_fee_yes_no_and_user_estimate(tmp_path):
    fee_file = tmp_path / "fees.csv"
    fee_file.write_text("poi_id,fee\na,no\nb,yes\nc,\n", encoding="utf-8")
    req = request(cost_assumptions={"attraction_estimates": [{"poi_id": "b", "amount": "125.50", "pricing_basis": "per_person"}]})
    result = assess_itinerary_costs(req, response({"poi_id": "a", "stop_type": "attraction"},
        {"poi_id": "b", "stop_type": "attraction"}, {"poi_id": "c", "stop_type": "attraction"}),
        destination_master_path=fee_file)
    rows = [r for r in result["cost_records"] if r["category"] == "attraction"]
    assert rows[0]["amount"] == "0.00" and rows[0]["evidence_status"] == "source_indicated_zero"
    assert rows[1]["amount"] == "251.00" and rows[1]["evidence_status"] == "user_estimate"
    assert rows[2]["amount"] is None


def test_meal_budget_is_a_limit_not_expenditure_and_group_meal_is_not_multiplied_by_party():
    req = request(preferences={"meal_budget": 1500}, cost_assumptions={"meal_estimates": [
        {"amount": "800", "pricing_basis": "per_group_per_meal", "quantity": 2}], "meal_estimates_complete": True,
        "other_expenses_complete": True})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["meal_budget_limit"] == "1500.00"
    assert result["category_subtotals"]["meal"] == "1600.00"
    assert result["status"] == "budget_feasibility_unknown"
    assert result["meal_budget_assessment"] == "exceeds_budget_under_assumptions"


def test_partial_meal_and_other_estimates_do_not_mark_categories_complete():
    req = request(cost_assumptions={"meal_estimates": [{"amount": "500", "pricing_basis": "per_group_trip"}],
        "other_expenses": [{"name": "Parking", "amount": "100", "pricing_basis": "per_group"}]})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["category_subtotals"]["meal"] == "500.00"
    assert result["category_coverage"]["meal"]["coverage"] == "partial"
    assert result["category_subtotals"]["other"] == "100.00"
    assert result["category_coverage"]["other"]["coverage"] == "partial"
    assert "meal" in result["missing_cost_categories"]
    assert "other" in result["missing_cost_categories"]


def test_zero_estimate_is_explicit_and_complete_budget_can_be_assessed():
    req = request(cost_assumptions={"transportation": {"method": "fixed_trip", "amount": "0"},
        "meal_estimates": [{"amount": "0", "pricing_basis": "per_group_trip"}],
        "meal_estimates_complete": True, "other_expenses_complete": True})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["status"] == "budget_feasibility_unknown"
    assert result["category_subtotals"]["transportation"] == "0.00"
    assert result["cost_coverage"]["categories_with_any_amount"] >= 3


def test_complete_estimated_ledger_is_within_budget_only_when_all_categories_are_declared(tmp_path):
    fee_file = tmp_path / "all_free.csv"
    fee_file.write_text("poi_id,fee\na,no\n", encoding="utf-8")
    req = request(cost_assumptions={"transportation": {"method": "fixed_trip", "amount": "0"},
        "meal_estimates_complete": True, "other_expenses_complete": True})
    result = assess_itinerary_costs(req, response({"poi_id": "a", "stop_type": "attraction"}), destination_master_path=fee_file)
    assert result["status"] == "within_budget_under_assumptions"
    assert result["complete_estimated_total"] == "0.00"
    assert result["missing_cost_categories"] == []


def test_transport_estimate_recalculates_from_changed_route_distance():
    req = request(cost_assumptions={"transportation": {"method": "per_km", "cost_per_km": "25", "vehicle_quantity": 1}})
    first = assess_itinerary_costs(req, response(distance=10), destination_master_path=None)
    second = assess_itinerary_costs(req, response(distance=18), destination_master_path=None)
    assert first["category_subtotals"]["transportation"] == "250.00"
    assert second["category_subtotals"]["transportation"] == "450.00"


def test_cost_assessments_are_request_isolated():
    one = request(cost_assumptions={"transportation": {"method": "fixed_trip", "amount": "100"}})
    two = request(cost_assumptions={"transportation": {"method": "fixed_trip", "amount": "900"}})
    result_one = assess_itinerary_costs(one, response(), destination_master_path=None)
    result_two = assess_itinerary_costs(two, response(), destination_master_path=None)
    assert result_one["category_subtotals"]["transportation"] == "100.00"
    assert result_two["category_subtotals"]["transportation"] == "900.00"


def test_fixed_daily_transport_and_user_supplied_other_expenses():
    req = request(cost_assumptions={"transportation": {"method": "fixed_daily", "amount": "750", "day_number": 1},
        "other_expenses": [{"name": "Parking", "amount": "200", "pricing_basis": "per_vehicle", "quantity": 2}]})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["category_subtotals"]["transportation"] == "750.00"
    assert result["category_subtotals"]["other"] == "400.00"
    with pytest.raises(ValueError, match="vehicle quantity"):
        request(cost_assumptions={"other_expenses": [{"name": "Toll", "amount": 20, "pricing_basis": "per_vehicle"}]})


def test_fixed_daily_transport_costs_retain_unpriced_days_as_unknown():
    req = request(trip={"duration_days": 2}, cost_assumptions={"daily_transportation_costs": [
        {"method": "fixed_daily", "amount": "500", "day_number": 1}]})
    result = assess_itinerary_costs(req, {"journey_type": "fixed_base_multi_day", **response()}, destination_master_path=None)
    assert result["category_subtotals"]["transportation"] == "500.00"
    assert result["category_coverage"]["transportation"]["coverage"] == "partial"
    assert result["category_coverage"]["transportation"]["unknown_record_count"] == 1


def test_trip_budget_requires_currency_and_unknown_costs_prevent_claim_of_savings():
    req = request(trip={"duration_days": 1, "total_budget": 10000, "party_size": 2})
    result = assess_itinerary_costs(req, response(), destination_master_path=None)
    assert result["status"] == "clarification_required"
    assert result["reason_code"] == "budget_currency_required"


def test_budget_constraints_remain_unsupported_without_explicit_advisory_mode():
    data = {"schema_version": "1.0", "journey_type": "single_day",
            "trip": {"duration_days": 1, "total_budget": 1000, "currency": "LKR"},
            "locations": {"starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.29, "longitude": 80.63}},
                          "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}}}
    _, unsupported = internal_plan_payload(StructuredItineraryRequest.model_validate(data))
    assert "trip-budget optimization" in unsupported


@pytest.mark.parametrize(("currency", "expected"), [(None, "clarification_required"), ("USD", "unsupported")])
def test_api_explicitly_handles_missing_or_unsupported_budget_currency(currency, expected, monkeypatch):
    from src import main
    monkeypatch.setattr(main, "plan_itinerary", lambda normalized: pytest.fail("currency issue should be handled before planning"))
    trip = {"duration_days": 1, "total_budget": 10000}
    if currency is not None:
        trip["currency"] = currency
    req = StructuredItineraryRequest.model_validate({"journey_type": "single_day", "trip": trip,
        "locations": {"starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.29, "longitude": 80.63}},
                      "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}}})
    assert main.plan_structured_itinerary(req)["status"] == expected


def test_structured_endpoint_returns_route_and_cost_assessment_in_advisory_mode(monkeypatch):
    from src import main
    monkeypatch.setattr(main, "plan_itinerary", lambda normalized: {"status": "success", "days": [
        {"day": 1, "route": {"distance_km": 10}, "stops": [], "recommended_restaurants": []}]})
    req = StructuredItineraryRequest.model_validate({
        "schema_version": "1.1", "journey_type": "single_day",
        "trip": {"duration_days": 1, "total_budget": 10000, "currency": "LKR"},
        "locations": {"starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.29, "longitude": 80.63}},
                      "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}},
        "budget_assessment_mode": "advisory",
        "cost_assumptions": {"transportation": {"method": "per_km", "cost_per_km": "25", "vehicle_quantity": 1}}})
    result = main.plan_structured_itinerary(req)
    assert result["status"] == "planned"
    assert result["cost_assessment"]["status"] == "budget_feasibility_unknown"
    assert result["cost_assessment"]["category_subtotals"]["transportation"] == "250.00"
    assert result["budget_optimization_performed"] is False
