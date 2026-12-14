"""Bounded OSRM Table requests for stop-to-restaurant detour calculations."""

import requests


def stop_restaurant_table(stops, restaurants, *, osrm_url="http://localhost:5000",
                          http_get=requests.get, max_locations=100):
    """Return indexed stop/restaurant cells while keeping every request bounded.

    Restaurant-to-restaurant cells are unused by insertion-detour scoring and
    remain ``None``. Stop-to-stop and stop/restaurant road arcs are preserved.
    """
    if not stops:
        raise ValueError("At least one route stop is required for restaurant detours.")
    if len(stops) >= max_locations:
        raise ValueError("The itinerary has too many stops for bounded OSRM Table batching.")
    total = len(stops) + len(restaurants)
    durations = [[None] * total for _ in range(total)]
    distances = [[None] * total for _ in range(total)]
    batch_size = max_locations - len(stops)
    for offset in range(0, len(restaurants), batch_size):
        batch = restaurants[offset:offset + batch_size]
        locations = stops + batch
        coordinates = ";".join(f"{item['longitude']},{item['latitude']}" for item in locations)
        response = http_get(f"{osrm_url.rstrip('/')}/table/v1/driving/{coordinates}",
                            params={"annotations": "duration,distance"}, timeout=120)
        response.raise_for_status()
        payload = response.json()
        size = len(locations)
        if (payload.get("code") != "Ok" or len(payload.get("durations", [])) != size
                or len(payload.get("distances", [])) != size
                or any(len(row) != size for row in payload["durations"] + payload["distances"])):
            raise RuntimeError(f"OSRM returned an invalid batched Table matrix: {payload.get('code', 'unknown')}")
        for i in range(len(stops)):
            for j in range(len(stops)):
                durations[i][j] = payload["durations"][i][j]
                distances[i][j] = payload["distances"][i][j]
        for local_index in range(len(batch)):
            global_index = len(stops) + offset + local_index
            local_index += len(stops)
            for stop_index in range(len(stops)):
                durations[stop_index][global_index] = payload["durations"][stop_index][local_index]
                distances[stop_index][global_index] = payload["distances"][stop_index][local_index]
                durations[global_index][stop_index] = payload["durations"][local_index][stop_index]
                distances[global_index][stop_index] = payload["distances"][local_index][stop_index]
    return durations, distances
