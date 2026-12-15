"""Bounded corridor and overnight-endpoint search for provisional journeys.

Geographic proximity only generates a small candidate set. OSRM road times
rank endpoint chains, and the existing spatial-temporal optimizer evaluates
each retained chain with its attraction, opening-hour, and daily schedule rules.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import islice
import math
import os
from typing import Callable

import pandas as pd
import requests
from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point

from ..adapters.c2_adapter import map_interests_to_preferences
from ..data.place_catalogue import AmbiguousPlaceError, require_unique_place
from .attraction_scoring import calculate_preference_score
from .spatial_temporal import InfeasiblePlan, OptimizationTimeout, haversine_km, optimize_spatial_temporal


OSRM_URL = "http://127.0.0.1:5000"
CORRIDOR_EXPANSION_FACTORS = (1.0, 2.0, 3.0)


def _int_setting(name, default, lower, upper):
    try:
        return max(lower, min(upper, int(os.environ.get(name, str(default)))))
    except ValueError:
        return default


try:
    DEFAULT_CORRIDOR_WIDTH_M = max(1_000.0, float(os.environ.get("C3_ROUTE_CORRIDOR_WIDTH_M", "25000")))
except ValueError:
    DEFAULT_CORRIDOR_WIDTH_M = 25_000.0
MAX_TOWNS_PER_OVERNIGHT_LAYER = _int_setting("C3_MAX_TOWNS_PER_NIGHT_LAYER", 10, 1, 32)
MAX_ENDPOINT_CHAINS = _int_setting("C3_MAX_ENDPOINT_CHAINS", 12, 1, 48)
MAX_DAILY_OPTIMIZER_EVALUATIONS = _int_setting("C3_MAX_DAILY_OPTIMIZER_EVALUATIONS", 8, 1, 24)
TABLE_CANDIDATE_LIMIT = _int_setting("C3_OSRM_TABLE_CANDIDATE_LIMIT", 32, 2, 98)
try:
    MULTI_DESTINATION_SOLVE_SECONDS = max(1, min(30, int(os.environ.get("C3_MULTI_DESTINATION_SOLVE_SECONDS", "5"))))
except ValueError:
    MULTI_DESTINATION_SOLVE_SECONDS = 5


class OSRMUnavailable(RuntimeError):
    """The configured OSRM routing service could not answer the request."""


class CatalogueUnavailable(RuntimeError):
    """Required generated OSM place catalogue is absent or invalid."""


@dataclass(frozen=True)
class CorridorCandidate:
    candidate_id: str
    name: str
    latitude: float
    longitude: float
    candidate_type: str
    progress: float
    corridor_distance_m: float
    required: bool = False
    osm_id: str | None = None
    nearby_attraction_count: int = 0

    def as_route_point(self) -> dict:
        return {"id": self.candidate_id, "name": self.name,
                "latitude": self.latitude, "longitude": self.longitude}


def get_osrm_route(start: dict, end: dict, *, osrm_url=OSRM_URL, http_get=requests.get):
    coordinates = f"{start['longitude']},{start['latitude']};{end['longitude']},{end['latitude']}"
    try:
        response = http_get(f"{osrm_url.rstrip('/')}/route/v1/driving/{coordinates}",
                            params={"overview": "full", "geometries": "geojson", "steps": "false"}, timeout=60)
        response.raise_for_status()
        payload = response.json()
    except Exception as error:
        raise OSRMUnavailable(f"OSRM Route request failed: {error}") from error
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise OSRMUnavailable(f"OSRM could not route between the supplied endpoints: {payload.get('code', 'unknown')}.")
    route = payload["routes"][0]
    coordinates = route.get("geometry", {}).get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise OSRMUnavailable("OSRM returned no usable route geometry.")
    return route


def _projected_route(route_geometry):
    if not isinstance(route_geometry, list) or len(route_geometry) < 2:
        raise ValueError("A route with at least two longitude/latitude coordinates is required.")
    lon = [float(pair[0]) for pair in route_geometry]
    lat = [float(pair[1]) for pair in route_geometry]
    if any(not math.isfinite(x) for x in lon + lat):
        raise ValueError("Route geometry contains a non-finite coordinate.")
    projection = CRS.from_proj4(
        f"+proj=aeqd +lat_0={sum(lat)/len(lat)} +lon_0={sum(lon)/len(lon)} +datum=WGS84 +units=m +no_defs"
    )
    transformer = Transformer.from_crs("EPSG:4326", projection, always_xy=True)
    xy = [transformer.transform(x, y) for x, y in zip(lon, lat)]
    return LineString(xy), transformer


def generate_corridor_candidates(route_geometry, *, places: pd.DataFrame,
                                 attractions: pd.DataFrame | None = None,
                                 corridor_width_m=DEFAULT_CORRIDOR_WIDTH_M,
                                 required_place_ids=(), required_attraction_ids=()):
    """Project route and coordinates to metres; retain mandatory rows off-corridor."""
    if corridor_width_m <= 0:
        raise ValueError("corridor_width_m must be positive.")
    line, transformer = _projected_route(route_geometry)
    line_length = max(line.length, 1.0)
    mandatory_places, mandatory_attractions = set(map(str, required_place_ids)), set(map(str, required_attraction_ids))

    def build(row, kind, identifier, required):
        try:
            latitude, longitude = float(row["latitude"]), float(row["longitude"])
        except (KeyError, TypeError, ValueError):
            return None
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            return None
        projected = Point(*transformer.transform(longitude, latitude))
        distance = float(line.distance(projected))
        if distance > corridor_width_m and not required:
            return None
        progress = min(1.0, max(0.0, float(line.project(projected) / line_length)))
        return CorridorCandidate(str(identifier), str(row.get("name", identifier)), latitude, longitude,
                                 kind, progress, distance, required,
                                 str(row.get("osm_id")) if pd.notna(row.get("osm_id")) else None)

    result = {"places": [], "attractions": []}
    for _, row in places.iterrows():
        identifier = str(row.get("osm_id", ""))
        item = build(row, str(row.get("place_type", "place")), f"OSM:{identifier}", identifier in mandatory_places)
        if item is not None:
            result["places"].append(item)
    if attractions is not None:
        for _, row in attractions.iterrows():
            identifier = str(row.get("poi_id", ""))
            item = build(row, "attraction", identifier, identifier in mandatory_attractions)
            if item is not None:
                result["attractions"].append(item)
    result["places"].sort(key=lambda item: (item.progress, item.corridor_distance_m, item.candidate_id))
    result["attractions"].sort(key=lambda item: (not item.required, item.corridor_distance_m, item.candidate_id))
    return result


def resolve_request_location(location, catalogue: pd.DataFrame, *, label: str) -> dict:
    """Use supplied coordinates or require one unique exact catalogue name."""
    if location is None:
        raise ValueError(f"{label} is required.")
    if location.coordinates is not None:
        return {"name": location.name, "latitude": location.coordinates.latitude,
                "longitude": location.coordinates.longitude, "source": "request_coordinates"}
    try:
        row = require_unique_place(catalogue, location.name)
    except AmbiguousPlaceError as error:
        names = error.matches[["osm_id", "name", "place_type", "latitude", "longitude"]].to_dict("records")
        raise AmbiguousPlaceError(location.name, error.matches) from error
    return {"name": row["name"], "latitude": float(row["latitude"]),
            "longitude": float(row["longitude"]), "source": "osm_place_node",
            "osm_id": str(row["osm_id"]), "place_type": str(row["place_type"])}


def _select_layer_candidates(candidates, layer_count, *, max_per_layer=MAX_TOWNS_PER_OVERNIGHT_LAYER):
    layers = []
    for index in range(layer_count):
        target = (index + 1) / (layer_count + 1)
        eligible = [item for item in candidates if item.candidate_type in {"city", "town"}
                    and 0.03 < item.progress < 0.97]
        eligible.sort(key=lambda item: (abs(item.progress - target), -item.nearby_attraction_count,
                                        item.corridor_distance_m,
                                        item.candidate_type != "city", item.candidate_id))
        selected = []
        for item in eligible:
            if all(item.candidate_id != existing.candidate_id for existing in selected):
                selected.append(item)
            if len(selected) >= max_per_layer:
                break
        layers.append(selected)
    return layers


def _table(points, *, osrm_url, http_get):
    coords = ";".join(f"{point['longitude']},{point['latitude']}" for point in points)
    try:
        response = http_get(f"{osrm_url.rstrip('/')}/table/v1/driving/{coords}",
                            params={"annotations": "duration,distance"}, timeout=60)
        response.raise_for_status()
        payload = response.json()
    except Exception as error:
        raise OSRMUnavailable(f"OSRM Table request failed: {error}") from error
    n = len(points)
    if payload.get("code") != "Ok" or len(payload.get("durations", [])) != n:
        raise OSRMUnavailable(f"OSRM Table returned an unusable matrix: {payload.get('code', 'unknown')}.")
    return payload["durations"], payload["distances"]


def _beam_endpoint_chains(start, end, layers, durations, index_by_id, *, day_count, max_daily_drive_seconds,
                          beam_width=MAX_ENDPOINT_CHAINS):
    paths = [(0.0, [start])]
    for layer in layers:
        expanded = []
        for cost, path in paths:
            prior_index = index_by_id[path[-1].candidate_id]
            for candidate in layer:
                if candidate.candidate_id in {item.candidate_id for item in path}:
                    continue
                if candidate.osm_id and candidate.osm_id in {item.osm_id for item in path if item.osm_id}:
                    continue
                arc = durations[prior_index][index_by_id[candidate.candidate_id]]
                if arc is None or arc > max_daily_drive_seconds:
                    continue
                progress_delta = candidate.progress - path[-1].progress
                progress = max(0.0, progress_delta)
                backtrack_penalty = max(0.0, -progress_delta) * 3_600
                # Road seconds dominate. Bounded geographical tie-break terms
                # prefer forward progress and penalize backtracking.
                expanded.append((cost + arc + candidate.corridor_distance_m * .02 - progress * 100 + backtrack_penalty,
                                 path + [candidate]))
        paths = sorted(expanded, key=lambda entry: (entry[0], tuple(x.candidate_id for x in entry[1])))[:beam_width]
        if not paths:
            return []
    results = []
    end_index = index_by_id[end.candidate_id]
    for cost, path in paths:
        arc = durations[index_by_id[path[-1].candidate_id]][end_index]
        if arc is not None and arc <= max_daily_drive_seconds:
            results.append((cost + arc, path + [end]))
    return sorted(results, key=lambda entry: entry[0])[:beam_width]


def plan_provisional_multi_destination(request, *, catalogue: pd.DataFrame, poi_frame: pd.DataFrame,
                                       osrm_url=OSRM_URL, http_get=requests.get,
                                       corridor_width_m=DEFAULT_CORRIDOR_WIDTH_M,
                                       optimizer=optimize_spatial_temporal,
                                       max_evaluations=MAX_DAILY_OPTIMIZER_EVALUATIONS,
                                       excluded_place_ids_by_layer=None):
    """Find a bounded, attraction-feasible town chain; never claim global optimality."""
    days = request.trip.duration_days
    nights = request.trip.accommodation_nights if request.trip.accommodation_nights is not None else days - 1
    if days < 2 or nights != days - 1:
        return {"status": "clarification_required", "message": "Provisional point-to-point journeys require one intermediate overnight for each travel-day boundary (duration_days - 1). No trip duration or overnight count was changed.",
                "required_information": ["trip.duration_days and trip.accommodation_nights must describe matching travel days"]}
    if request.journey_preferences.allow_intermediate_overnight is False or request.journey_preferences.same_hotel is True:
        return {"status": "unsupported", "message": "A provisional multi-destination route requires permission for changing overnight locations."}
    returning = request.journey_preferences.return_to_start is True
    if request.locations.final_destination is None and not returning:
        return {"status": "clarification_required", "message": "Provide a final destination.", "required_information": ["locations.final_destination"]}
    start = resolve_request_location(request.locations.starting_location, catalogue, label="starting_location")
    end = resolve_request_location(request.locations.final_destination, catalogue, label="final_destination") if request.locations.final_destination else dict(start)
    if returning:
        if request.locations.final_destination and (end["latitude"], end["longitude"]) != (start["latitude"], start["longitude"]):
            return {"status": "clarification_required", "message": "return_to_start conflicts with the supplied final destination.", "required_information": ["clarify return_to_start or final_destination"]}
        end = dict(start)
    start_point = {**start, "id": "JOURNEY_START"}
    end_point = {**end, "id": "JOURNEY_END"}
    returning = request.journey_preferences.return_to_start is True
    if returning:
        place_rows = catalogue[catalogue["place_type"].isin({"city", "town"})].copy()
        place_rows["as_the_crow_flies_km"] = place_rows.apply(
            lambda row: haversine_km(start_point["latitude"], start_point["longitude"], row["latitude"], row["longitude"]), axis=1)
        pivots = place_rows[place_rows["as_the_crow_flies_km"].between(70, 190)].sort_values(
            "as_the_crow_flies_km", ascending=False).head(5)
        reference_route = None
        for _, pivot in pivots.iterrows():
            try:
                outbound = get_osrm_route(start_point, {"name": pivot["name"], "latitude": float(pivot["latitude"]),
                                                        "longitude": float(pivot["longitude"])},
                                          osrm_url=osrm_url, http_get=http_get)
                reference_route = dict(outbound)
                outbound_coords = outbound["geometry"]["coordinates"]
                reference_route["geometry"] = {"coordinates": outbound_coords + list(reversed(outbound_coords))}
                reference_route["duration"] = float(outbound["duration"]) * 2
                reference_route["distance"] = float(outbound["distance"]) * 2
                break
            except OSRMUnavailable:
                continue
        if reference_route is None:
            return {"status": "search_incomplete", "reason_code": "return_route_reference_unavailable",
                    "message": "No reachable dynamic circuit reference could be established from available city/town candidates."}
    else:
        try:
            reference_route = get_osrm_route(start_point, end_point, osrm_url=osrm_url, http_get=http_get)
        except OSRMUnavailable as error:
            return {"status": "data_unavailable", "reason_code": "osrm_route_unavailable", "message": str(error)}
    direct_drive_seconds = float(reference_route["duration"])
    maximum_drive = request.constraints.max_daily_driving_minutes
    day_minutes = (request.constraints.daily_end_time.hour * 60 + request.constraints.daily_end_time.minute
                   - request.constraints.daily_start_time.hour * 60 - request.constraints.daily_start_time.minute)
    maximum_drive = maximum_drive or day_minutes
    if not returning and direct_drive_seconds > maximum_drive * 60 * days:
        return {"status": "infeasible", "reason_code": "road_driving_lower_bound_exceeds_trip_budget",
                "message": "The OSRM fastest-route driving lower bound alone exceeds the total requested daily driving budget."}

    # Required intermediate destinations must resolve to actual OSM place nodes;
    # their node coordinates are retained even if outside the initial corridor.
    required_places = []
    for location in request.locations.requested_destinations:
        try:
            resolved = resolve_request_location(location, catalogue, label="requested_destination")
        except AmbiguousPlaceError as error:
            return {"status": "clarification_required", "message": str(error), "required_information": ["select one matching OSM place identifier"]}
        if not resolved.get("osm_id"):
            return {"status": "clarification_required", "message": f"Requested intermediate destination {location.name!r} has coordinates but no OSM place identity; an overnight place must resolve to the generated catalogue.", "required_information": [f"locations.requested_destinations: resolve {location.name!r} to a unique OSM place"]}
        row = catalogue[catalogue["osm_id"].astype(str).eq(resolved["osm_id"])].iloc[0]
        if row["place_type"] not in {"city", "town"}:
            return {"status": "clarification_required", "message": f"Requested overnight destination {location.name!r} is not a primary city/town candidate.", "required_information": ["choose a city or town for the overnight"]}
        required_places.append(CorridorCandidate(f"OSM:{resolved['osm_id']}", resolved["name"], resolved["latitude"], resolved["longitude"], row["place_type"], 0.0, 0.0, True, resolved["osm_id"]))
    rejected_required = {str(item.osm_id) for item in required_places} & {
        str(place_id) for place_ids in (excluded_place_ids_by_layer or {}).values() for place_id in place_ids
    }
    if rejected_required:
        return {"status": "clarification_required", "reason_code": "required_destination_cannot_be_excluded",
                "message": "A rejected overnight is also a mandatory requested destination. Change that destination explicitly before searching for alternatives.",
                "required_place_osm_ids": sorted(rejected_required)}
    if len(required_places) > nights:
        return {"status": "search_incomplete", "reason_code": "too_many_required_overnight_destinations",
                "message": "There are more required intermediate destinations than available overnight boundaries; none were dropped."}

    mandatory_attraction_names = set(request.locations.must_visit_attractions)
    if "poi_id" not in poi_frame.columns or "name" not in poi_frame.columns:
        return {"status": "data_unavailable", "reason_code": "attraction_dataset_invalid", "message": "The scored attraction dataset lacks required IDs or names."}
    request_weights = map_interests_to_preferences(request.preferences.attraction_interests)
    request_weights.update(request.preferences.attraction_categories)
    if all(category in poi_frame.columns for category in request_weights):
        poi_frame = poi_frame.copy()
        poi_frame["preference_score"] = poi_frame.apply(
            lambda row: calculate_preference_score(row, request_weights), axis=1)
    required_attraction_ids = set()
    for wanted in mandatory_attraction_names:
        matches = poi_frame[(poi_frame["poi_id"].astype(str).str.casefold() == wanted.casefold())
                            | (poi_frame["name"].astype(str).str.casefold() == wanted.casefold())]
        if len(matches) != 1:
            return {"status": "clarification_required", "reason_code": "required_attraction_unresolved",
                    "message": f"Required attraction {wanted!r} does not identify exactly one available scored attraction.",
                    "required_information": [f"locations.must_visit_attractions: resolve {wanted!r} to one attraction"]}
        required_attraction_ids.add(str(matches.iloc[0]["poi_id"]))

    attempts = []
    expansion_stats = []
    for expansion in CORRIDOR_EXPANSION_FACTORS:
        width = corridor_width_m * expansion
        outbound_geometry = reference_route["geometry"]["coordinates"]
        if returning:
            outbound_geometry = outbound_geometry[:(len(outbound_geometry) + 1) // 2]
        candidates = generate_corridor_candidates(outbound_geometry,
                                                    places=catalogue, attractions=poi_frame,
                                                    corridor_width_m=width,
                                                    required_place_ids=[item.osm_id for item in required_places],
                                                    required_attraction_ids=required_attraction_ids)
        towns = [item for item in candidates["places"] if item.candidate_type in {"city", "town"}]
        if returning:
            loop_towns = []
            for item in towns:
                p = item.progress
                loop_towns.append(CorridorCandidate(f"{item.candidate_id}:out", item.name, item.latitude, item.longitude,
                                                     item.candidate_type, .5 * p, item.corridor_distance_m,
                                                     item.required, item.osm_id))
                loop_towns.append(CorridorCandidate(f"{item.candidate_id}:return", item.name, item.latitude, item.longitude,
                                                     item.candidate_type, 1.0 - .5 * p, item.corridor_distance_m,
                                                     item.required, item.osm_id))
            towns = loop_towns
        relevant_ids = set(poi_frame.loc[
            pd.to_numeric(poi_frame["preference_score"], errors="coerce").fillna(0).gt(0), "poi_id"
        ].astype(str)) if "preference_score" in poi_frame.columns else set()
        nearby_attractions = [item for item in candidates["attractions"] if item.candidate_id in relevant_ids]
        if nearby_attractions:
            scored_towns = []
            for town in towns:
                count = sum(haversine_km(town.latitude, town.longitude, attraction.latitude, attraction.longitude) <= 25
                            for attraction in nearby_attractions)
                scored_towns.append(replace(town, nearby_attraction_count=count))
            towns = scored_towns
        for mandatory in required_places:
            if all(item.candidate_id != mandatory.candidate_id for item in towns):
                # A required place is retained outside the corridor by identity.
                mandatory_progress = float(reference_route_progress(mandatory, outbound_geometry))
                if returning:
                    mandatory_progress *= .5
                towns.append(CorridorCandidate(**{**mandatory.__dict__, "progress": mandatory_progress,
                                                   "corridor_distance_m": 0.0}))
        per_layer_limit = max(1, min(MAX_TOWNS_PER_OVERNIGHT_LAYER, TABLE_CANDIDATE_LIMIT // nights))
        layer_candidates = _select_layer_candidates(towns, nights, max_per_layer=per_layer_limit)
        excluded_place_ids_by_layer = excluded_place_ids_by_layer or {}
        for layer_index, excluded_ids in excluded_place_ids_by_layer.items():
            if 0 <= int(layer_index) < len(layer_candidates):
                excluded = set(map(str, excluded_ids))
                layer_candidates[int(layer_index)] = [item for item in layer_candidates[int(layer_index)]
                                                      if item.osm_id not in excluded]
        # Pin user-required destinations to the nearest distinct overnight layer;
        # retain the explicit order when fixed, or road-corridor progress when flexible.
        if required_places:
            required_sorted = sorted(required_places, key=lambda item: reference_route_progress(item, outbound_geometry)) if request.locations.flexible_visiting_order else required_places
            previous_layer = -1
            for ordinal, required in enumerate(required_sorted):
                remaining = len(required_sorted) - ordinal - 1
                valid_layers = range(previous_layer + 1, nights - remaining)
                route_progress = reference_route_progress(required, outbound_geometry) * (.5 if returning else 1.0)
                target_index = min(valid_layers, key=lambda i: abs((i + 1) / (nights + 1) - route_progress))
                previous_layer = target_index
                layer_candidates[target_index] = [required]
        selected_towns = list({item.candidate_id: item for layer in layer_candidates for item in layer}.values())
        corridor_attraction_ids = {item.candidate_id for item in candidates["attractions"]}
        corridor_pois = poi_frame[
            poi_frame["poi_id"].astype(str).isin(corridor_attraction_ids | required_attraction_ids)
        ].copy()
        expansion_stats.append({"corridor_width_m": width,
                                "corridor_city_town_count": len({item.osm_id or item.candidate_id for item in towns}),
                                "corridor_city_town_endpoint_candidates": len(towns),
                                "layer_candidate_counts": [len(layer) for layer in layer_candidates],
                                "corridor_attraction_count": len(candidates["attractions"]),
                                "max_nearby_attraction_count": max((item.nearby_attraction_count for item in towns), default=0)})
        if not all(layer_candidates):
            continue
        table_points = [start_point, end_point] + [item.as_route_point() for item in selected_towns]
        if len(table_points) > TABLE_CANDIDATE_LIMIT + 2:
            return {"status": "search_incomplete", "reason_code": "candidate_limit_exceeded",
                    "message": "The bounded OSRM Table candidate limit was exceeded; required candidates were not discarded."}
        try:
            durations, distances = _table(table_points, osrm_url=osrm_url, http_get=http_get)
        except OSRMUnavailable as error:
            return {"status": "data_unavailable", "reason_code": "osrm_table_unavailable", "message": str(error)}
        index_by_id = {start_point["id"]: 0, end_point["id"]: 1}
        index_by_id.update({item.candidate_id: i + 2 for i, item in enumerate(selected_towns)})
        beam = _beam_endpoint_chains(CorridorCandidate(start_point["id"], start_point["name"], start_point["latitude"], start_point["longitude"], str(start_point.get("place_type", "endpoint")), 0, 0, osm_id=start_point.get("osm_id")),
                                     CorridorCandidate(end_point["id"], end_point["name"], end_point["latitude"], end_point["longitude"], str(end_point.get("place_type", "endpoint")), 1, 0, osm_id=end_point.get("osm_id")),
                                     layer_candidates, durations, index_by_id, day_count=days,
                                     max_daily_drive_seconds=maximum_drive * 60)
        for _, chain in beam:
            if len(attempts) >= max_evaluations:
                break
            day_routes = []
            endpoints = [start_point] + [item.as_route_point() for item in chain[1:-1]] + [end_point]
            for day_index in range(days):
                day_routes.append({"start": endpoints[day_index], "end": endpoints[day_index + 1]})
            trip = {"num_days": days, "daily_locations": day_routes,
                    "day_start_minute_of_day": request.constraints.daily_start_time.hour * 60 + request.constraints.daily_start_time.minute,
                    "day_end_minute_of_day": request.constraints.daily_end_time.hour * 60 + request.constraints.daily_end_time.minute,
                    "max_daily_driving_minutes": maximum_drive,
                    "require_verified_opening_hours": request.constraints.require_verified_opening_hours,
                    "start_date": request.trip.start_date.isoformat() if request.trip.start_date else None,
                    "want_to_visit": list(request.locations.must_visit_attractions)}
            internal = {"trip": trip, "hotel": None}
            try:
                itinerary, schedule = optimizer(internal, corridor_pois, osrm_url=osrm_url,
                                                http_get=http_get, independent_days=True,
                                                solve_seconds=MULTI_DESTINATION_SOLVE_SECONDS)
            except OSRMUnavailable as error:
                return {"status": "data_unavailable", "reason_code": "osrm_daily_route_unavailable",
                        "message": str(error), "candidate_expansions": expansion_stats,
                        "candidate_chains_evaluated": len(attempts)}
            except OptimizationTimeout as error:
                attempts.append({"status": "planning_timeout", "message": str(error)})
                continue
            except requests.RequestException as error:
                return {"status": "data_unavailable", "reason_code": "osrm_daily_table_unavailable",
                        "message": str(error), "candidate_expansions": expansion_stats,
                        "candidate_chains_evaluated": len(attempts)}
            except InfeasiblePlan as error:
                attempts.append({"status": "infeasible_candidate", "message": str(error)})
                continue
            except RuntimeError as error:
                if "osrm" in str(error).lower():
                    return {"status": "data_unavailable", "reason_code": "osrm_daily_table_unavailable",
                            "message": str(error), "candidate_expansions": expansion_stats,
                            "candidate_chains_evaluated": len(attempts)}
                attempts.append({"status": "infeasible_candidate", "message": str(error)})
                continue
            score = sum(float(item.get("scheduled_duration_min", 0)) for item in schedule["days"])
            preference_score = float(pd.to_numeric(itinerary.get("preference_score", pd.Series(dtype=float)), errors="coerce").fillna(0).sum())
            score -= preference_score * 5.0
            attempts.append({"status": "feasible", "score": score, "chain": chain,
                             "day_routes": day_routes, "optimizer_schedule": schedule,
                             "optimizer_itinerary": itinerary})
            # Beam output is ordered by real OSRM arc duration. The first chain
            # that passes the full daily optimizer is therefore the best retained
            # road-time candidate with a schedule-feasibility certificate.
            break
        if any(item["status"] == "feasible" for item in attempts):
            break
        if len(attempts) >= max_evaluations:
            break

    feasible = sorted((item for item in attempts if item["status"] == "feasible"), key=lambda item: item["score"])
    if not feasible:
        timeout = any(item["status"] == "planning_timeout" for item in attempts)
        return {"status": "planning_timeout" if timeout else "search_incomplete",
                "reason_code": "bounded_endpoint_search_exhausted",
                "message": "No feasible daily attraction schedule was found within the bounded candidate search. This is not a proof of global infeasibility.",
                "candidate_expansions": expansion_stats, "candidate_chains_evaluated": len(attempts),
                "attempts": [{k: v for k, v in item.items() if k != "chain"} for item in attempts]}
    chosen = feasible[0]
    return {"status": "accommodation_required", "day_routes": chosen["day_routes"],
            "endpoint_chain": [{"osm_id": item.osm_id, "name": item.name, "place_type": item.candidate_type,
                                "latitude": item.latitude, "longitude": item.longitude,
                                "source": "openstreetmap_place_node" if item.osm_id else "request_coordinates",
                                "nearby_corridor_attraction_count": item.nearby_attraction_count,
                                "provisional": True}
                               for item in chosen["chain"]],
            "candidate_expansions": expansion_stats, "candidate_chains_evaluated": len(attempts),
            "optimizer_schedule": chosen["optimizer_schedule"], "optimizer_itinerary": chosen["optimizer_itinerary"],
            "reference_route_distance_m": float(reference_route["distance"]),
            "reference_route_duration_s": direct_drive_seconds,
            "daily_optimizer_solve_seconds": MULTI_DESTINATION_SOLVE_SECONDS,
            "search_method": "bounded road-time beam search with existing daily OR-Tools feasibility evaluation"}


def reference_route_progress(candidate: CorridorCandidate, route_geometry):
    line, transformer = _projected_route(route_geometry)
    point = Point(*transformer.transform(candidate.longitude, candidate.latitude))
    return min(1.0, max(0.0, float(line.project(point) / max(line.length, 1.0))))
