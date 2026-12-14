"""OSRM-backed daily route optimization with optional attraction time windows."""

from datetime import date, timedelta
import math
import re

import pandas as pd
import requests
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

try:  # Package import in tests; sibling import when invoked as a script.
    from .opening_hours import OpeningHours, parse_opening_hours
except ImportError:  # pragma: no cover - exercised by standalone pipeline launch.
    from opening_hours import OpeningHours, parse_opening_hours


CANDIDATE_RADIUS_KM = 40.0
MAX_CANDIDATES = 25
PREFERENCE_WEIGHT = 0.70
PROXIMITY_WEIGHT = 0.30
MEDICAL_WEIGHT = 0.0
OR_PREFERENCE_WEIGHT = 1.0
OR_MEDICAL_WEIGHT = 0.0
PREFERENCE_PENALTY_SCALE = 50
VISIT_DURATION = {
    "history_culture": 60,
    "nature_wildlife": 90,
    "beach_coastal": 90,
    "religious": 60,
    "adventure_recreation": 120,
    "urban_leisure": 60,
}


class InfeasiblePlan(ValueError):
    """The supplied hard requirements cannot be satisfied by the available routes."""


class OptimizationTimeout(RuntimeError):
    """The solver did not find a route before its time limit; infeasibility is unproven."""


def _coordinate(point, label):
    if not isinstance(point, dict):
        raise ValueError(f"{label} must be an object with name and coordinates.")
    name = point.get("name")
    lat, lon = point.get("latitude"), point.get("longitude")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{label}.name must be non-empty.")
    if (type(lat) not in (int, float) or type(lon) not in (int, float)
            or not math.isfinite(lat) or not math.isfinite(lon)
            or not -90 <= lat <= 90 or not -180 <= lon <= 180):
        raise ValueError(f"{label} requires finite latitude/longitude in valid ranges.")
    return {"id": label.upper(), "name": name.strip(), "latitude": float(lat), "longitude": float(lon)}


def haversine_km(lat1, lon1, lat2, lon2):
    radius = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_visit_duration(row):
    durations = [minutes for category, minutes in VISIT_DURATION.items()
                 if category in row.index and row[category] == 1]
    return max(durations) if durations else 60


def request_osrm_table(locations, osrm_url="http://127.0.0.1:5000", http_get=requests.get):
    coordinates = ";".join(f"{loc['longitude']},{loc['latitude']}" for loc in locations)
    response = http_get(
        f"{osrm_url.rstrip('/')}/table/v1/driving/{coordinates}",
        params={"annotations": "duration,distance"}, timeout=60,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "Ok":
        raise RuntimeError(f"OSRM table error: {payload}")
    durations, distances = payload.get("durations"), payload.get("distances")
    size = len(locations)
    if (not isinstance(durations, list) or not isinstance(distances, list)
            or len(durations) != size or len(distances) != size
            or any(not isinstance(row, list) or len(row) != size for row in durations + distances)):
        raise RuntimeError("OSRM returned an invalid duration/distance matrix.")
    return durations, distances


def _opening_for_trip(raw, first_date, num_days, require_verified):
    if first_date is None:
        results = [parse_opening_hours(raw, None)]
        weekly_rules = isinstance(raw, str) and re.search(r"\b(?:Mo|Tu|We|Th|Fr|Sa|Su)\b", raw) is not None
        if num_days > 1 and weekly_rules and results[0].status != "unknown":
            result = OpeningHours("unknown", None, results[0].raw, "trip date is required to evaluate weekday opening hours")
            return OpeningHours("excluded_unknown", None, result.raw, result.reason) if require_verified else result
        if num_days > 1 and not weekly_rules and results[0].status == "known_open":
            return results[0]
    else:
        results = [parse_opening_hours(raw, first_date + timedelta(days=offset)) for offset in range(num_days)]
    if any(result.status == "unknown" for result in results):
        result = next(result for result in results if result.status == "unknown")
        if require_verified:
            return OpeningHours("excluded_unknown", None, result.raw, result.reason)
        return result
    open_results = [result for result in results if result.status == "known_open"]
    if not open_results:
        return OpeningHours("known_closed", None, results[0].raw, "closed for every requested itinerary day")
    # One node represents a POI shared across multiple OR-Tools vehicles. If its
    # weekly hours vary by day, the solver cannot attach a different time window
    # to each vehicle; leave it unknown instead of claiming day-specific safety.
    intervals = {result.interval for result in open_results}
    if len(open_results) != num_days or len(intervals) != 1:
        reason = "day-specific availability cannot be enforced by the shared multi-day node model"
        return OpeningHours("excluded_unknown" if require_verified else "unknown", None, results[0].raw, reason)
    return open_results[0]


def _normalize_day_routes(trip, hotel, num_days):
    daily = trip.get("daily_locations")
    if daily is not None:
        if not isinstance(daily, list) or len(daily) != num_days:
            raise ValueError("trip.daily_locations must contain one start/end pair for every day.")
        pairs = []
        for day_number, item in enumerate(daily, 1):
            if not isinstance(item, dict):
                raise ValueError(f"trip.daily_locations[{day_number - 1}] must be an object.")
            pairs.append((_coordinate(item.get("start"), f"day {day_number} start"),
                          _coordinate(item.get("end"), f"day {day_number} end")))
        return pairs
    if trip.get("route_start") is not None or trip.get("route_end") is not None:
        if num_days != 1:
            raise ValueError("route_start/route_end are for a single day; provide daily_locations for multi-day routes.")
        return [(_coordinate(trip.get("route_start"), "route_start"),
                 _coordinate(trip.get("route_end"), "route_end"))]
    if hotel is None:
        raise ValueError("A hotel or explicit start and end locations are required.")
    base = _coordinate({"name": hotel.get("name"), "latitude": hotel.get("latitude"),
                        "longitude": hotel.get("longitude")}, "hotel")
    base["id"] = "HOTEL"
    return [(dict(base), dict(base)) for _ in range(num_days)]


def _optimize_independent_days(input_data, poi_frame, routes, *, medical_frame, osrm_url, http_get, solve_seconds,
                              day_start, day_end, max_drive, require_verified, first_date):
    """Reuse the daily optimizer once per route leg with disjoint local POIs."""
    from .multi_destination import generate_corridor_candidates, get_osrm_route

    trip = input_data["trip"]
    wanted = trip.get("want_to_visit") or []
    def norm(value):
        return re.sub(r"\s+", " ", str(value)).strip().casefold()
    required_rows = {}
    for value in wanted:
        matches = poi_frame[(poi_frame["poi_id"].astype(str).map(norm) == norm(value))
                            | (poi_frame["name"].map(norm) == norm(value))]
        if len(matches) != 1:
            raise InfeasiblePlan(f"Required attraction {value!r} does not identify exactly one scored POI.")
        required_rows[str(matches.iloc[0]["poi_id"])] = str(value)

    route_candidates = []
    for start, end in routes:
        route = get_osrm_route(start, end, osrm_url=osrm_url, http_get=http_get)
        corridor = generate_corridor_candidates(
            route["geometry"]["coordinates"], places=pd.DataFrame(columns=["osm_id", "name", "place_type", "latitude", "longitude"]),
            attractions=poi_frame, corridor_width_m=CANDIDATE_RADIUS_KM * 1000,
            required_attraction_ids=required_rows.keys())
        route_candidates.append((corridor, route))

    assigned_required = {day: set() for day in range(len(routes))}
    for poi_id in required_rows:
        options = []
        for day, (corridor, _) in enumerate(route_candidates):
            match = next((item for item in corridor["attractions"] if item.candidate_id == poi_id), None)
            if match is not None:
                options.append((match.corridor_distance_m, day))
        if not options:
            raise InfeasiblePlan(f"Required attraction {required_rows[poi_id]!r} is unavailable on every daily route corridor.")
        assigned_required[min(options)[1]].add(poi_id)

    used_attractions = set()
    frames, day_summaries = [], []
    uncertainty = set()
    for day_index, ((start, end), (corridor, _)) in enumerate(zip(routes, route_candidates)):
        corridor_ids = {item.candidate_id for item in corridor["attractions"]}
        daily_required = assigned_required[day_index]
        candidate_ids = (corridor_ids | daily_required) - (used_attractions - daily_required)
        daily_pois = poi_frame[poi_frame["poi_id"].astype(str).isin(candidate_ids)].copy()
        daily_trip = dict(trip)
        daily_trip.update(num_days=1, daily_locations=[{"start": start, "end": end}],
                          day_start_minute_of_day=day_start, day_end_minute_of_day=day_end,
                          max_daily_driving_minutes=max_drive,
                          require_verified_opening_hours=require_verified,
                          want_to_visit=[required_rows[item] for item in daily_required])
        if first_date is not None:
            daily_trip["start_date"] = (first_date + timedelta(days=day_index)).isoformat()
        daily_input = dict(input_data, trip=daily_trip)
        rows, summary = optimize_spatial_temporal(
            daily_input, daily_pois, medical_frame=medical_frame, osrm_url=osrm_url,
            http_get=http_get, solve_seconds=solve_seconds, independent_days=False)
        rows = rows.copy()
        rows["day"] = day_index + 1
        frames.append(rows)
        selected = set(rows.loc[rows["stop_type"].eq("attraction"), "poi_id"].astype(str))
        used_attractions.update(selected)
        day_summary = dict(summary["days"][0])
        day_summary["day"] = day_index + 1
        day_summaries.append(day_summary)
        uncertainty.update(summary.get("opening_hours_uncertainty", []))
    return pd.concat(frames, ignore_index=True), {
        "days": day_summaries,
        "opening_hours_uncertainty": sorted(uncertainty),
        "opening_hours_policy": "unknown attractions are included and labelled unknown" if not require_verified else "unknown attractions are excluded",
        "daily_candidate_counts": [len({item.candidate_id for item in corridor["attractions"]})
                                   for corridor, _ in route_candidates],
    }


def optimize_spatial_temporal(input_data, poi_frame, *, medical_frame=None, osrm_url="http://127.0.0.1:5000", http_get=requests.get, solve_seconds=10, independent_days=False):
    """Return an ordered schedule and daily accounting, without writing production files."""
    trip = input_data.get("trip") or {}
    num_days = trip.get("num_days")
    if type(num_days) is not int or not 1 <= num_days <= 14:
        raise ValueError("trip.num_days must be an integer from 1 to 14.")
    routes = _normalize_day_routes(trip, input_data.get("hotel"), num_days)
    day_start = trip.get("day_start_minute_of_day", trip.get("day_start_hour", 9) * 60)
    day_end = trip.get("day_end_minute_of_day", trip.get("day_end_hour", 18) * 60)
    if type(day_start) is not int or type(day_end) is not int or not 0 <= day_start < day_end <= 1440:
        raise ValueError("Daily start/end times must be valid minute-of-day values with end after start.")
    day_limit = day_end - day_start
    max_drive = trip.get("max_daily_driving_minutes")
    if max_drive is not None and (type(max_drive) is not int or not 1 <= max_drive <= day_limit):
        raise ValueError("max_daily_driving_minutes must be positive and no greater than the daily time window.")
    max_drive = max_drive or day_limit
    require_verified = trip.get("require_verified_opening_hours", False) is True
    first_date = trip.get("start_date")
    if isinstance(first_date, str):
        try:
            first_date = date.fromisoformat(first_date)
        except ValueError as error:
            raise ValueError("trip.start_date must be a valid ISO date.") from error
    if first_date is not None and not isinstance(first_date, date):
        raise ValueError("trip.start_date must be a valid ISO date.")
    if require_verified and first_date is None:
        raise ValueError("A trip.start_date is required when verified opening-hour feasibility is mandatory.")

    if independent_days and num_days > 1:
        return _optimize_independent_days(input_data, poi_frame, routes, medical_frame=medical_frame,
                                          osrm_url=osrm_url, http_get=http_get, solve_seconds=solve_seconds,
                                          day_start=day_start, day_end=day_end, max_drive=max_drive,
                                          require_verified=require_verified, first_date=first_date)

    required_columns = {"poi_id", "name", "latitude", "longitude", "preference_score"}
    missing = required_columns - set(poi_frame.columns)
    if missing:
        raise ValueError(f"Attraction dataset is missing columns: {sorted(missing)}")
    pois = poi_frame.copy()
    for field in ("latitude", "longitude", "preference_score"):
        pois[field] = pd.to_numeric(pois[field], errors="coerce")
    pois = pois.dropna(subset=["name", "latitude", "longitude", "preference_score"])
    pois = pois[pois["latitude"].between(-90, 90) & pois["longitude"].between(-180, 180)]
    pois = pois.drop_duplicates(subset=["poi_id"], keep="first").copy()

    wanted = trip.get("want_to_visit") or []
    if not isinstance(wanted, list) or any(not isinstance(value, str) or not value.strip() for value in wanted):
        raise ValueError("trip.want_to_visit must be a list of non-empty attraction names or IDs.")
    def key(value):
        return re.sub(r"\s+", " ", str(value)).strip().casefold()
    required_poi_ids = set()
    for wanted_item in wanted:
        required_matches = pois[(pois["poi_id"].astype(str).map(key) == key(wanted_item))
                                | (pois["name"].map(key) == key(wanted_item))]
        if len(required_matches) == 1:
            required_poi_ids.add(str(required_matches.iloc[0]["poi_id"]))

    anchors = [location for pair in routes for location in pair]
    def anchor_distance(row):
        return min(haversine_km(a["latitude"], a["longitude"], row.latitude, row.longitude) for a in anchors)
    pois["anchor_straight_line_km"] = pois.apply(anchor_distance, axis=1)
    within_candidate_radius = pois["anchor_straight_line_km"] <= CANDIDATE_RADIUS_KM
    mandatory_even_outside_radius = pois["poi_id"].astype(str).isin(required_poi_ids)
    pois = pois[mandatory_even_outside_radius | (within_candidate_radius & (pois["preference_score"] > 0))].copy()

    medical = input_data.get("medical_support", {}) or {}
    medical_required = medical.get("required", False) is True
    medical_priority = str(medical.get("priority", "normal")).strip().lower()
    if medical_required:
        if medical_frame is None or "poi_id" not in medical_frame.columns:
            raise ValueError("Medical-aware optimization requires the existing POI medical-access dataset.")
        needed = {"poi_id", "medical_support_score", "nearest_emergency_hospital_name", "emergency_hospital_travel_time_min"}
        missing = needed - set(medical_frame.columns)
        if missing:
            raise ValueError(f"Medical access dataset is missing columns: {sorted(missing)}")
        med = medical_frame.copy()
        med["poi_id"] = med["poi_id"].astype(str)
        pois["poi_id"] = pois["poi_id"].astype(str)
        pois = pois.merge(med[list(needed)], on="poi_id", how="left")
        pois["medical_support_score"] = pd.to_numeric(pois["medical_support_score"], errors="coerce").fillna(0).clip(0, 1)
        if medical_priority == "high":
            pref_weight, prox_weight, med_weight = .55, .15, .30
            or_pref_weight, or_med_weight = .65, .35
        else:
            pref_weight, prox_weight, med_weight = .60, .20, .20
            or_pref_weight, or_med_weight = .75, .25
    else:
        pois["medical_support_score"] = 0.0
        pois["nearest_emergency_hospital_name"] = None
        pois["emergency_hospital_travel_time_min"] = None
        pref_weight, prox_weight, med_weight = PREFERENCE_WEIGHT, PROXIMITY_WEIGHT, MEDICAL_WEIGHT
        or_pref_weight, or_med_weight = OR_PREFERENCE_WEIGHT, OR_MEDICAL_WEIGHT

    pois["visit_duration_min"] = pois.apply(estimate_visit_duration, axis=1)
    pois["preference_normalized"] = pois["preference_score"] / 5.0
    pois["proximity_score"] = (1 - pois["anchor_straight_line_km"] / CANDIDATE_RADIUS_KM).clip(0, 1)
    pois["candidate_score"] = (pref_weight * pois["preference_normalized"] + prox_weight * pois["proximity_score"]
                               + med_weight * pois["medical_support_score"])
    pois = pois.sort_values(["candidate_score", "preference_score"], ascending=[False, False]).copy()
    required_ids = set()
    required_rows = []
    for wanted_item in wanted:
        matches = pois[(pois["poi_id"].astype(str).map(key) == key(wanted_item)) | (pois["name"].map(key) == key(wanted_item))]
        if len(matches) != 1:
            raise InfeasiblePlan(f"Required attraction {wanted_item!r} is unavailable in the feasible candidate set.")
        required_ids.add(str(matches.iloc[0]["poi_id"]))
        required_rows.append(matches.iloc[0])
    optional_rows = pois[~pois["poi_id"].astype(str).isin(required_ids)].head(MAX_CANDIDATES)
    pois = pd.concat([pd.DataFrame(required_rows), optional_rows], ignore_index=True).drop_duplicates("poi_id")

    start_date = first_date
    if "opening_hours" not in pois:
        pois["opening_hours"] = None
    availability_by_id = {}
    eligible_rows = []
    for _, row in pois.iterrows():
        availability = _opening_for_trip(row.get("opening_hours"), start_date, num_days, require_verified)
        poi_id = str(row["poi_id"])
        if availability.status == "known_closed" or availability.status == "excluded_unknown":
            if poi_id in required_ids:
                raise InfeasiblePlan(f"Required attraction {row['name']!r} has no verifiable opening window for this trip.")
            continue
        availability_by_id[poi_id] = availability
        eligible_rows.append(row)
    pois = pd.DataFrame(eligible_rows)
    available_ids = set(pois["poi_id"].astype(str)) if not pois.empty else set()
    missing_required = required_ids - available_ids
    if missing_required:
        raise InfeasiblePlan(f"Required attraction(s) unavailable under opening-hour policy: {sorted(missing_required)}")

    locations = []
    starts, ends = [], []
    for day_index, (start_point, end_point) in enumerate(routes):
        start_point = dict(start_point)
        end_point = dict(end_point)
        start_point["id"] = f"START_DAY_{day_index + 1}"
        end_point["id"] = f"END_DAY_{day_index + 1}"
        starts.append(len(locations))
        locations.append({**start_point, "preference_score": 0.0, "medical_support_score": 0.0,
                          "optimization_utility": 0.0, "visit_duration_min": 0, "node_type": "start"})
        ends.append(len(locations))
        locations.append({**end_point, "preference_score": 0.0, "medical_support_score": 0.0,
                          "optimization_utility": 0.0, "visit_duration_min": 0, "node_type": "end"})
    for _, row in pois.iterrows():
        preference = float(row["preference_score"])
        medical_score = float(row.get("medical_support_score", 0.0))
        utility = (or_pref_weight * preference / 5.0 + or_med_weight * medical_score) * 5.0
        poi_id = str(row["poi_id"])
        availability = availability_by_id[poi_id]
        locations.append({"id": poi_id, "name": str(row["name"]), "latitude": float(row["latitude"]),
                          "longitude": float(row["longitude"]), "preference_score": preference,
                          "medical_support_score": medical_score, "optimization_utility": utility,
                          "nearest_emergency_hospital_name": row.get("nearest_emergency_hospital_name"),
                          "emergency_hospital_travel_time_min": row.get("emergency_hospital_travel_time_min"),
                          "visit_duration_min": int(row["visit_duration_min"]), "node_type": "attraction",
                          "opening_hours_status": availability.status,
                          "opening_hours_raw": availability.raw,
                          "opening_hours_note": availability.reason,
                          "opening_interval": availability.interval})

    durations_sec, distances_m = request_osrm_table(locations, osrm_url, http_get)
    size = len(locations)
    drive_min = [
        [
            0 if i == j else (
                999999 if seconds is None or distances_m[i][j] is None
                else max(1, math.ceil(seconds / 60))
            )
            for j, seconds in enumerate(row)
        ]
        for i, row in enumerate(durations_sec)
    ]
    distance_matrix = [[(0 if i == j else (None if distance is None else float(distance)))
                        for j, distance in enumerate(row)] for i, row in enumerate(distances_m)]

    manager = pywrapcp.RoutingIndexManager(size, num_days, starts, ends)
    routing = pywrapcp.RoutingModel(manager)
    def drive_callback(from_index, to_index):
        a, b = manager.IndexToNode(from_index), manager.IndexToNode(to_index)
        return drive_min[a][b]
    drive_index = routing.RegisterTransitCallback(drive_callback)
    def time_callback(from_index, to_index):
        node = manager.IndexToNode(from_index)
        return drive_callback(from_index, to_index) + int(locations[node]["visit_duration_min"])
    time_index = routing.RegisterTransitCallback(time_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(time_index)
    routing.AddDimension(time_index, day_limit, day_limit, True, "Schedule")
    schedule = routing.GetDimensionOrDie("Schedule")
    routing.AddDimension(drive_index, 0, max_drive, True, "Driving")

    for node, location in enumerate(locations):
        if location["node_type"] != "attraction":
            continue
        index = manager.NodeToIndex(node)
        window = location["opening_interval"]
        if window is not None:
            relative_open = max(0, window[0] - day_start)
            relative_close = min(day_limit, window[1] - day_start - location["visit_duration_min"])
            if relative_open > relative_close:
                if location["id"] in required_ids:
                    raise InfeasiblePlan(f"Required attraction {location['name']!r} cannot fit in the daily opening/time window.")
                routing.AddDisjunction([index], max(1, int(location["optimization_utility"] * PREFERENCE_PENALTY_SCALE)))
                routing.solver().Add(routing.NextVar(index) == index)
                continue
            schedule.CumulVar(index).SetRange(relative_open, relative_close)
        if location["id"] not in required_ids:
            routing.AddDisjunction([index], int(location["optimization_utility"] * PREFERENCE_PENALTY_SCALE))

    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    parameters.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    parameters.time_limit.seconds = solve_seconds
    solution = routing.SolveWithParameters(parameters)
    if solution is None:
        status = routing.status()
        status_values = routing_enums_pb2.RoutingSearchStatus.DESCRIPTOR.enum_values_by_name
        status_name = next((name for name, value in status_values.items() if value.number == status), "UNKNOWN")
        message = "No feasible itinerary satisfies the requested daily time, driving, and opening-hour constraints."
        if status_name == "ROUTING_FAIL_TIMEOUT":
            raise OptimizationTimeout("OR-Tools reached its search time limit without finding a feasible itinerary; infeasibility was not proven.")
        if status_name == "ROUTING_INFEASIBLE":
            raise InfeasiblePlan(message)
        raise RuntimeError(f"OR-Tools did not produce a feasible itinerary (search status: {status_name}).")

    rows, summaries = [], []
    for day_index in range(num_days):
        index = routing.Start(day_index)
        sequence = []
        wait_to_current = 0
        previous_node = None
        while True:
            node = manager.IndexToNode(index)
            next_index = solution.Value(routing.NextVar(index))
            next_node = manager.IndexToNode(next_index)
            elapsed = solution.Value(schedule.CumulVar(index))
            next_elapsed = solution.Value(schedule.CumulVar(next_index))
            travel = drive_min[node][next_node]
            service = int(locations[node]["visit_duration_min"])
            wait_to_next = max(0, next_elapsed - elapsed - service - travel)
            leg_drive = 0 if previous_node is None else drive_min[previous_node][node]
            leg_distance = None if previous_node is None else distance_matrix[previous_node][node]
            if locations[node]["node_type"] != "end":
                departure = day_start + elapsed + service
                row = {
                    "day": day_index + 1, "stop_order": len(sequence) + 1,
                    "poi_id": locations[node]["id"], "name": locations[node]["name"],
                    "latitude": locations[node]["latitude"], "longitude": locations[node]["longitude"],
                    "stop_type": locations[node]["node_type"],
                    "arrival_time": _format_clock(day_start + elapsed - wait_to_current),
                    "visit_start_time": _format_clock(day_start + elapsed),
                    "arrival_min_from_start": elapsed,
                    "departure_time": _format_clock(departure),
                    "preference_score": locations[node]["preference_score"],
                    "medical_support_score": locations[node]["medical_support_score"],
                    "nearest_emergency_hospital_name": locations[node].get("nearest_emergency_hospital_name"),
                    "emergency_hospital_travel_time_min": locations[node].get("emergency_hospital_travel_time_min"),
                    "visit_duration_min": service,
                    "waiting_min": wait_to_current,
                    "driving_time_from_previous_min": leg_drive,
                    "driving_distance_from_previous_m": leg_distance,
                    "opening_hours_status": locations[node].get("opening_hours_status", "not_applicable"),
                    "opening_hours_raw": locations[node].get("opening_hours_raw"),
                    "opening_hours_note": locations[node].get("opening_hours_note"),
                }
                rows.append(row)
                sequence.append(row)
            previous_node = node
            wait_to_current = wait_to_next
            index = next_index
            if routing.IsEnd(index):
                break

        final_node = manager.IndexToNode(index)
        final_elapsed = solution.Value(schedule.CumulVar(index))
        # Sum matrix legs and service/wait values directly from the solved route.
        cursor = routing.Start(day_index)
        total_drive, total_distance, total_visit, total_wait = 0, 0.0, 0, 0
        while not routing.IsEnd(cursor):
            here = manager.IndexToNode(cursor)
            nxt = solution.Value(routing.NextVar(cursor))
            there = manager.IndexToNode(nxt)
            total_drive += drive_min[here][there]
            if distance_matrix[here][there] is not None:
                total_distance += distance_matrix[here][there]
            total_visit += int(locations[here]["visit_duration_min"])
            total_wait += max(0, solution.Value(schedule.CumulVar(nxt)) - solution.Value(schedule.CumulVar(cursor))
                              - int(locations[here]["visit_duration_min"]) - drive_min[here][there])
            cursor = nxt
        endpoint = locations[final_node]
        end_wait = wait_to_current
        final_leg_drive = 0 if previous_node is None else drive_min[previous_node][final_node]
        final_leg_distance = None if previous_node is None else distance_matrix[previous_node][final_node]
        rows.append({
            "day": day_index + 1, "stop_order": len(sequence) + 1,
            "poi_id": endpoint["id"], "name": endpoint["name"],
            "latitude": endpoint["latitude"], "longitude": endpoint["longitude"],
            "stop_type": "end", "arrival_time": _format_clock(day_start + final_elapsed - end_wait),
            "visit_start_time": _format_clock(day_start + final_elapsed),
            "arrival_min_from_start": final_elapsed, "departure_time": _format_clock(day_start + final_elapsed),
            "preference_score": 0.0, "medical_support_score": 0.0,
            "nearest_emergency_hospital_name": None, "emergency_hospital_travel_time_min": None,
            "visit_duration_min": 0, "waiting_min": end_wait,
            "driving_time_from_previous_min": final_leg_drive,
            "driving_distance_from_previous_m": final_leg_distance,
            "opening_hours_status": "not_applicable", "opening_hours_raw": None, "opening_hours_note": None,
        })
        summaries.append({"day": day_index + 1, "start": routes[day_index][0], "end": routes[day_index][1],
                          "distance_km": round(total_distance / 1000, 2),
                          "driving_time_min": total_drive, "visiting_time_min": total_visit,
                          "waiting_time_min": total_wait,
                          "scheduled_duration_min": total_drive + total_visit + total_wait,
                          "elapsed_min": final_elapsed})

    uncertainty = sorted({row["opening_hours_note"] or "opening_hours is missing" for row in rows
                          if row["stop_type"] == "attraction" and row["opening_hours_status"] == "unknown"})
    return pd.DataFrame(rows), {"days": summaries, "opening_hours_uncertainty": uncertainty,
                                "opening_hours_policy": "unknown attractions are included and labelled unknown" if not require_verified else "unknown attractions are excluded"}


def _format_clock(minute_of_day):
    if minute_of_day == 1440:
        return "24:00"
    minute_of_day %= 1440
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"
