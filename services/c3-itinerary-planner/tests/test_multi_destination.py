import pandas as pd
from src.c4_contract import StructuredItineraryRequest
from src.optimization.multi_destination import plan_provisional_multi_destination

from src.optimization.multi_destination import (
    CorridorCandidate,
    _beam_endpoint_chains,
    _select_layer_candidates,
    generate_corridor_candidates,
)
from src.optimization.attraction_scoring import calculate_preference_score


def test_corridor_uses_projected_metre_distance_and_preserves_required_items():
    places = pd.DataFrame([
        {"osm_id": "near", "name": "Near", "place_type": "town", "latitude": 6.0, "longitude": 80.1},
        {"osm_id": "far", "name": "Far", "place_type": "town", "latitude": 7.0, "longitude": 80.1},
    ])
    attractions = pd.DataFrame([
        {"poi_id": "near-poi", "name": "Near POI", "latitude": 6.0, "longitude": 80.1},
        {"poi_id": "required-poi", "name": "Required", "latitude": 7.0, "longitude": 80.1},
    ])
    result = generate_corridor_candidates([[80.0, 6.0], [80.2, 6.0]], places=places,
                                          attractions=attractions, corridor_width_m=5_000,
                                          required_place_ids={"far"}, required_attraction_ids={"required-poi"})
    assert {row.osm_id for row in result["places"]} == {"near", "far"}
    assert result["places"][1].required is True
    assert {row.candidate_id for row in result["attractions"]} == {"near-poi", "required-poi"}
    assert result["attractions"][0].required is True
    assert result["places"][0].corridor_distance_m < 5_000
    assert result["places"][1].corridor_distance_m > 5_000


def test_city_town_layer_selection_is_bounded_and_ignores_villages():
    rows = [CorridorCandidate(f"T{i}", f"Town {i}", 7.0, 80.0, "town", (i + 1) / 21, 1000)
            for i in range(20)]
    rows.extend(CorridorCandidate(f"V{i}", f"Village {i}", 7.0, 80.0, "village", .5, 0)
                for i in range(4))
    layers = _select_layer_candidates(rows, 2)
    assert all(len(layer) == 10 for layer in layers)
    assert all(item.candidate_type in {"city", "town"} for layer in layers for item in layer)


def test_request_preference_scoring_keeps_existing_average_weight_rule():
    row = pd.Series({"history_culture": 1, "nature_wildlife": 1, "religious": 0})
    assert calculate_preference_score(row, {"history_culture": 5, "nature_wildlife": 3, "religious": 1}) == 4
    assert calculate_preference_score(pd.Series({"history_culture": 0}), {"history_culture": 5}) == 0


def test_beam_discards_unreachable_arcs_and_never_repeats_an_osm_place():
    start = CorridorCandidate("START", "Start", 6.0, 80.0, "endpoint", 0, 0)
    end = CorridorCandidate("END", "End", 8.0, 80.0, "endpoint", 1, 0)
    a = CorridorCandidate("A", "Town A", 6.5, 80.0, "town", .33, 0, osm_id="same")
    b = CorridorCandidate("B", "Town B", 7.0, 80.0, "town", .66, 0, osm_id="same")
    points = [start, end, a, b]
    index = {row.candidate_id: i for i, row in enumerate(points)}
    durations = [[0 if i == j else 60 for j in range(4)] for i in range(4)]
    assert _beam_endpoint_chains(start, end, [[a], [b]], durations, index, day_count=3,
                                 max_daily_drive_seconds=600) == []
    durations[0][2] = None
    assert _beam_endpoint_chains(start, end, [[a]], durations, index, day_count=2,
                                 max_daily_drive_seconds=600) == []


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


def test_bounded_planner_keeps_required_destination_outside_initial_corridor():
    catalogue = pd.DataFrame([
        {"osm_id": "1", "name": "Origin", "name_en": "Origin", "name_si": "", "name_ta": "", "place_type": "city", "latitude": 6.0, "longitude": 80.0, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
        {"osm_id": "2", "name": "Goal", "name_en": "Goal", "name_si": "", "name_ta": "", "place_type": "city", "latitude": 6.0, "longitude": 80.4, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
        {"osm_id": "3", "name": "Far Required Town", "name_en": "Far Required Town", "name_si": "", "name_ta": "", "place_type": "town", "latitude": 7.0, "longitude": 80.2, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
        {"osm_id": "4", "name": "Along Route", "name_en": "Along Route", "name_si": "", "name_ta": "", "place_type": "town", "latitude": 6.01, "longitude": 80.2, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
    ])
    request = StructuredItineraryRequest.model_validate({
        "journey_type": "multi_destination",
        "trip": {"duration_days": 2, "accommodation_nights": 1},
        "locations": {"starting_location": {"name": "Origin", "coordinates": {"latitude": 6.0, "longitude": 80.0}},
                      "final_destination": {"name": "Goal", "coordinates": {"latitude": 6.0, "longitude": 80.4}},
                      "requested_destinations": [{"name": "Far Required Town"}]},
        "journey_preferences": {"allow_intermediate_overnight": True, "same_hotel": False},
    })
    def http_get(url, **kwargs):
        if "/route/" in url:
            return FakeResponse({"code": "Ok", "routes": [{"distance": 40000, "duration": 3600,
                "geometry": {"type": "LineString", "coordinates": [[80.0, 6.0], [80.2, 6.0], [80.4, 6.0]]}}]})
        coords = url.split("/driving/", 1)[1].split("?")[0].split(";")
        n = len(coords)
        matrix = [[0 if i == j else 1200 for j in range(n)] for i in range(n)]
        distances = [[0 if i == j else 12000 for j in range(n)] for i in range(n)]
        return FakeResponse({"code": "Ok", "durations": matrix, "distances": distances})
    def feasible_optimizer(data, pois, **kwargs):
        assert data["trip"]["daily_locations"][0]["end"]["name"] == "Far Required Town"
        return pd.DataFrame({"preference_score": [4.0]}), {"days": [{"scheduled_duration_min": 100}]}
    result = plan_provisional_multi_destination(request, catalogue=catalogue,
        poi_frame=pd.DataFrame(columns=["poi_id", "name", "latitude", "longitude", "preference_score"]),
        http_get=http_get, optimizer=feasible_optimizer)
    assert result["status"] == "accommodation_required"
    assert result["endpoint_chain"][1]["osm_id"] == "3"
    assert result["candidate_expansions"][0]["corridor_width_m"] == 25_000


def test_unreachable_osrm_town_arcs_return_incomplete_search_not_proven_infeasibility():
    catalogue = pd.DataFrame([
        {"osm_id": "1", "name": "Origin", "name_en": "Origin", "name_si": "", "name_ta": "", "place_type": "city", "latitude": 6.0, "longitude": 80.0, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
        {"osm_id": "2", "name": "Goal", "name_en": "Goal", "name_si": "", "name_ta": "", "place_type": "city", "latitude": 6.0, "longitude": 80.4, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
        {"osm_id": "3", "name": "Midpoint Town", "name_en": "Midpoint Town", "name_si": "", "name_ta": "", "place_type": "town", "latitude": 6.01, "longitude": 80.2, "population": pd.NA, "source": "OSM", "source_snapshot": "test"},
    ])
    request = StructuredItineraryRequest.model_validate({
        "journey_type": "multi_destination", "trip": {"duration_days": 2, "accommodation_nights": 1},
        "locations": {"starting_location": {"name": "Origin", "coordinates": {"latitude": 6.0, "longitude": 80.0}},
                      "final_destination": {"name": "Goal", "coordinates": {"latitude": 6.0, "longitude": 80.4}}},
        "journey_preferences": {"allow_intermediate_overnight": True, "same_hotel": False},
    })
    def unreachable_table(url, **kwargs):
        n = len(url.split("/driving/", 1)[1].split("?", 1)[0].split(";"))
        return FakeResponse({"code": "Ok", "durations": [[0 if i == j else None for j in range(n)] for i in range(n)],
                            "distances": [[0 if i == j else None for j in range(n)] for i in range(n)]})
    def osrm_get(url, **kwargs):
        if "/route/" in url:
            return FakeResponse({"code": "Ok", "routes": [{"distance": 40000, "duration": 3600,
                "geometry": {"type": "LineString", "coordinates": [[80.0, 6.0], [80.2, 6.0], [80.4, 6.0]]}}]})
        return unreachable_table(url, **kwargs)
    result = plan_provisional_multi_destination(request, catalogue=catalogue,
        poi_frame=pd.DataFrame(columns=["poi_id", "name", "latitude", "longitude", "preference_score"]),
        http_get=osrm_get)
    assert result["status"] == "search_incomplete"
    assert result["reason_code"] == "bounded_endpoint_search_exhausted"
    assert "not a proof" in result["message"]

