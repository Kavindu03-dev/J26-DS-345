from src.routing.osrm_table import stop_restaurant_table


class Response:
    def __init__(self, count):
        self.count = count

    def raise_for_status(self):
        pass

    def json(self):
        n = self.count
        return {"code": "Ok", "durations": [[i * 100 + j for j in range(n)] for i in range(n)],
                "distances": [[i * 1000 + j for j in range(n)] for i in range(n)]}


def test_batches_restaurants_below_osrm_location_limit_and_preserves_needed_cells():
    calls = []
    def fake_get(url, **kwargs):
        count = len(url.split("/driving/", 1)[1].split(";"))
        calls.append(count)
        return Response(count)
    stops = [{"latitude": 6.0, "longitude": 80.0} for _ in range(9)]
    restaurants = [{"latitude": 6.1, "longitude": 80.1} for _ in range(94)]
    durations, distances = stop_restaurant_table(stops, restaurants, http_get=fake_get, max_locations=100)
    assert calls == [100, 12]
    global_restaurant = len(stops) + 93
    assert durations[0][global_restaurant] == 11
    assert durations[global_restaurant][8] == 11 * 100 + 8
    assert distances[8][global_restaurant] == 8_011
    assert durations[global_restaurant][len(stops) + 1] is None


def test_rejects_itinerary_with_no_capacity_for_restaurant_batch():
    stops = [{"latitude": 6.0, "longitude": 80.0} for _ in range(4)]
    try:
        stop_restaurant_table(stops, [], http_get=lambda *a, **k: None, max_locations=4)
    except ValueError as error:
        assert "too many stops" in str(error)
    else:
        raise AssertionError("expected the OSRM batching limit to be enforced")
