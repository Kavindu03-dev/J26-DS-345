from datetime import date

import pandas as pd
import pytest

from src.optimization.opening_hours import parse_opening_hours
from src.optimization.spatial_temporal import InfeasiblePlan, _format_clock, _opening_for_trip, optimize_spatial_temporal


START = {"name": "Kandy start", "latitude": 7.0, "longitude": 80.0}
END = {"name": "Kandy end", "latitude": 7.1, "longitude": 80.1}


class FakeResponse:
    def __init__(self, durations, distances):
        self.payload = {"code": "Ok", "durations": durations, "distances": distances}

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


def fake_osrm(locations, *, direct_seconds=90, leg_seconds=600):
    def request(url, **kwargs):
        parts = url.split("/driving/", 1)[1].split("?")[0].split(";")
        coords = [tuple(map(float, part.split(","))) for part in parts]
        n = len(coords)
        matrix = [[0 if i == j else 3600 for j in range(n)] for i in range(n)]
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                if coords[i] == coords[j]:
                    matrix[i][j] = 0
                elif i == 0 and j == 1:
                    matrix[i][j] = direct_seconds
                elif i == 0 or j == 1:
                    matrix[i][j] = leg_seconds
        distances = [[seconds * 10 for seconds in row] for row in matrix]
        return FakeResponse(matrix, distances)
    return request


def attractions(opening_hours=None, *, count=1):
    rows = []
    for index in range(count):
        rows.append({
            "poi_id": f"P{index + 1}", "name": f"Attraction {index + 1}",
            "latitude": 7.04 + index * .01, "longitude": 80.04 + index * .01,
            "preference_score": 5.0, "nature_wildlife": 1,
            "history_culture": 0, "beach_coastal": 0, "religious": 0,
            "adventure_recreation": 0, "urban_leisure": 0,
            "opening_hours": opening_hours,
        })
    return pd.DataFrame(rows)


def request_data(**trip_changes):
    trip = {
        "num_days": 1, "day_start_minute_of_day": 9 * 60,
        "day_end_minute_of_day": 18 * 60,
        "route_start": START, "route_end": END,
    }
    trip.update(trip_changes)
    return {"hotel": None, "trip": trip, "medical_support": {"required": False}}


def optimize(data, rows, *, direct_seconds=90, leg_seconds=600, **kwargs):
    # Test server derives its matrix dimensions from the submitted locations.
    return optimize_spatial_temporal(data, rows, http_get=fake_osrm(None, direct_seconds=direct_seconds,
                                                                    leg_seconds=leg_seconds), solve_seconds=2, **kwargs)


def unreachable_distance_matrix(url, **kwargs):
    count = len(url.split("/driving/", 1)[1].split("?")[0].split(";"))
    durations = [[0 if i == j else 60 for j in range(count)] for i in range(count)]
    distances = [[0 if i == j else None for j in range(count)] for i in range(count)]
    return FakeResponse(durations, distances)


def test_opening_hours_supported_subset_and_unknown_values():
    assert parse_opening_hours("Mo-Fr 09:00-17:00", date(2027, 1, 11)).interval == (540, 1020)
    assert parse_opening_hours("Tu-Th, Sa, Su 10:00-17:00", date(2027, 1, 11)).status == "known_closed"
    assert parse_opening_hours("24/7", None).status == "known_open"
    assert parse_opening_hours(None, date(2027, 1, 11)).status == "unknown"
    assert parse_opening_hours(float("nan"), date(2027, 1, 11)).reason == "opening_hours is absent"
    assert parse_opening_hours("sunrise-sunset", date(2027, 1, 11)).status == "unknown"
    assert parse_opening_hours("Mo 22:00-02:00", date(2027, 1, 11)).status == "unknown"
    assert parse_opening_hours("09:00-10:00,12:00-13:00", date(2027, 1, 11)).status == "unknown"


def test_hotel_free_single_day_has_independent_start_end_and_final_leg():
    rows, summary = optimize(request_data(), attractions("24/7"))
    day = summary["days"][0]
    assert rows.iloc[0]["name"] == START["name"]
    assert rows.iloc[-1]["name"] == END["name"]
    assert rows.iloc[0]["stop_type"] == "start"
    assert rows.iloc[-1]["stop_type"] == "end"
    assert day["driving_time_min"] == 20
    assert day["distance_km"] == 12.0
    assert rows.iloc[-1]["driving_time_from_previous_min"] == 10


def test_fixed_base_multi_day_uses_hotel_for_every_start_and_end():
    hotel = {"hotel_id": "fixture", "name": "Kandy Hotel", "latitude": 7.0, "longitude": 80.0}
    data = request_data(num_days=2, route_start=None, route_end=None)
    data["hotel"] = hotel
    rows, summary = optimize(data, attractions("24/7"))
    assert len(summary["days"]) == 2
    for _, day in rows.groupby("day"):
        assert day.iloc[0]["stop_type"] == "start" and day.iloc[0]["name"] == hotel["name"]
        assert day.iloc[-1]["stop_type"] == "end" and day.iloc[-1]["name"] == hotel["name"]


def test_same_location_round_trip_and_estimated_visit_duration():
    same = {"name": "Kandy loop", "latitude": START["latitude"], "longitude": START["longitude"]}
    data = request_data(route_start=same, route_end=same)
    rows, summary = optimize(data, attractions("24/7"))
    assert rows.iloc[0]["latitude"] == rows.iloc[-1]["latitude"]
    assert rows.iloc[0]["longitude"] == rows.iloc[-1]["longitude"]
    assert summary["days"][0]["visiting_time_min"] == 90


def test_daily_activity_time_is_a_hard_constraint():
    with pytest.raises(InfeasiblePlan, match="No feasible"):
        optimize(request_data(day_end_minute_of_day=600, want_to_visit=["Attraction 1"]), attractions("24/7"))


def test_maximum_daily_driving_is_separate_and_hard():
    with pytest.raises(InfeasiblePlan, match="No feasible"):
        optimize(request_data(max_daily_driving_minutes=5, want_to_visit=["Attraction 1"]),
                 attractions("24/7"), direct_seconds=6000)


def test_null_osrm_distance_matrix_entries_cannot_be_selected_as_valid_legs():
    data = request_data(want_to_visit=["Attraction 1"])
    with pytest.raises(InfeasiblePlan, match="No feasible"):
        optimize_spatial_temporal(data, attractions("24/7"), http_get=unreachable_distance_matrix,
                                  solve_seconds=2)


def test_required_attraction_is_not_removed_by_initial_geographic_radius():
    far = attractions("24/7")
    far.loc[0, ["latitude", "longitude"]] = [9.5, 82.0]
    data = request_data(want_to_visit=["Attraction 1"])
    def connected_table(url, **kwargs):
        count = len(url.split("/driving/", 1)[1].split("?", 1)[0].split(";"))
        durations = [[0 if i == j else 300 for j in range(count)] for i in range(count)]
        distances = [[0 if i == j else 1000 for j in range(count)] for i in range(count)]
        return FakeResponse(durations, distances)
    rows, _ = optimize_spatial_temporal(data, far, http_get=connected_table, solve_seconds=2)
    assert "Attraction 1" in rows[rows["stop_type"] == "attraction"]["name"].tolist()


def test_opening_window_wait_and_visit_fit_are_enforced():
    rows, summary = optimize(request_data(day_end_minute_of_day=12 * 60,
                                         start_date="2027-01-11",
                                         want_to_visit=["Attraction 1"]),
                             attractions("Mo-Su 10:00-12:00"))
    attraction = rows[rows["stop_type"] == "attraction"].iloc[0]
    assert attraction["arrival_time"] == "09:10"
    assert attraction["visit_start_time"] == "10:00"
    assert attraction["waiting_min"] == 50
    assert summary["days"][0]["waiting_time_min"] == 50
    assert summary["days"][0]["scheduled_duration_min"] <= 180


def test_closed_or_too_short_required_window_is_infeasible():
    with pytest.raises(InfeasiblePlan, match="window"):
        optimize(request_data(start_date="2027-01-11", want_to_visit=["Attraction 1"]),
                 attractions("Mo 09:00-10:00"))


def test_unknown_hours_are_reported_or_excluded_when_verified_required():
    rows, summary = optimize(request_data(), attractions(None))
    assert rows[rows["stop_type"] == "attraction"].iloc[0]["opening_hours_status"] == "unknown"
    assert summary["opening_hours_uncertainty"]
    data = request_data(start_date="2027-01-11", require_verified_opening_hours=True,
                        want_to_visit=["Attraction 1"])
    with pytest.raises(InfeasiblePlan, match="verifiable opening window"):
        optimize(data, attractions(None))


def test_verified_hours_require_a_trip_date():
    with pytest.raises(ValueError, match="start_date"):
        optimize(request_data(require_verified_opening_hours=True), attractions("Mo-Su 09:00-17:00"))


def test_day_specific_availability_is_unknown_when_shared_node_cannot_model_it():
    status = _opening_for_trip("Mo 09:00-17:00; Tu off", date(2027, 1, 11), 2, False)
    assert status.status == "unknown"
    assert "day-specific" in status.reason


def test_invalid_daily_time_window_rejected():
    with pytest.raises(ValueError, match="minute-of-day"):
        optimize(request_data(day_start_minute_of_day=600, day_end_minute_of_day=540), attractions("24/7"))


def test_end_of_day_boundary_formats_as_24_hour_clock():
    assert _format_clock(1440) == "24:00"


def test_medical_access_values_remain_available_to_the_objective_and_output():
    med = pd.DataFrame([{"poi_id": "P1", "medical_support_score": .9,
                         "nearest_emergency_hospital_name": "Fixture Hospital",
                         "emergency_hospital_travel_time_min": 12}])
    data = request_data()
    data["medical_support"] = {"required": True, "priority": "high"}
    rows, _ = optimize(data, attractions("24/7"), medical_frame=med)
    attraction = rows[rows["stop_type"] == "attraction"].iloc[0]
    assert attraction["medical_support_score"] == .9
    assert attraction["nearest_emergency_hospital_name"] == "Fixture Hospital"


def test_multiple_attractions_preserve_unique_visits_and_ordered_stops():
    rows, _ = optimize(request_data(), attractions("24/7", count=2))
    selected = rows[rows["stop_type"] == "attraction"]
    assert selected["poi_id"].is_unique
    assert selected["stop_order"].tolist() == sorted(selected["stop_order"].tolist())
