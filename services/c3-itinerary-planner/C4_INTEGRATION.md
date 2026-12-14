# Component 4 to Component 3 structured itinerary interface

This document describes the C3-owned, versioned interface at `POST /v1/itinerary/plan`. Component 4 supplies structured intent and coordinates calls to C2; C3 validates the request, classifies the journey, and invokes the existing daily optimizer and bounded provisional multi-destination planner when its runtime data and services are available.

Because the existing pipeline uses shared files, C3 serializes pipeline requests within a process and across worker processes on the same host. It verifies that itinerary and restaurant output files were regenerated for the current run before returning them.

## Component responsibilities and compatibility

- C4 owns natural-language interpretation, preference extraction, function calling, orchestration, and conversational changes. The checked-in C4 service currently has only `GET /health`; it does not yet call C2 or C3.
- C2 owns hotel recommendations, hotel coordinates, prices, and accommodation details. The checked-in C2-to-C3 handoff uses `for_c3.trip`. The fetched `origin/Hotel_Recommendation` version of `src/c2/output.py::to_c3` instead emits `for_c3.tourist_trip_details`. C3 accepts either name. If both are sent with different content, C3 rejects the ambiguity.
- C3 owns attraction and restaurant data, itinerary scoring/optimization, road routing, and restaurant ranking. C3 does not recommend hotels, infer language, or compute new ABSA scores.
- Existing `POST /plan-itinerary` behavior and its native C3, `selected_hotel`, and `for_c3` request paths remain available.

## Request: schema version 1.0

```json
{
  "schema_version": "1.0",
  "journey_type": "fixed_base_multi_day",
  "trip": {
    "duration_days": 3,
    "accommodation_nights": 2,
    "start_date": "2027-01-10",
    "end_date": "2027-01-13",
    "party_size": 2,
    "currency": "LKR"
  },
  "locations": {
    "starting_location": {"name": "Kandy"},
    "final_destination": {"name": "Kandy"},
    "requested_destinations": [],
    "must_visit_attractions": [],
    "flexible_visiting_order": true
  },
  "preferences": {
    "attraction_interests": ["nature", "culture"],
    "attraction_categories": {},
    "restaurant_cuisines": {"sri_lankan": 5, "indian": 4},
    "dietary_requirements": [],
    "meal_budget": null
  },
  "constraints": {
    "daily_start_time": "09:00:00",
    "daily_end_time": "18:00:00",
    "max_daily_driving_minutes": null,
    "transportation_mode": "driving",
    "accessibility_requirements": []
  },
  "journey_preferences": {
    "return_to_start": true,
    "same_hotel": true,
    "allow_intermediate_overnight": false,
    "accommodation_locations_flexible": false
  },
  "hotel": {
    "recommended_hotels": [{
      "hotel_id": "c2-kandy-001",
      "name": "C2 recommended hotel",
      "town": "Kandy",
      "latitude": 7.2906,
      "longitude": 80.6337,
      "price_per_night": 20000,
      "total_accommodation_cost": 40000,
      "accessibility_information": [],
      "nearest_hospital_km": 1.2,
      "nearest_hospital_minutes": 6
    }],
    "selected_hotel_id": "c2-kandy-001"
  },
  "health": {"consent_given": false, "medical_requirements": []}
}
```

### Fields and validation

`schema_version` is currently exactly `1.0`. `trip.duration_days` is the number of itinerary days (1–14). `accommodation_nights` is separate and may differ; date difference must match duration when both dates are supplied. Dates are optional but must be supplied together. No location, budget, hotel price, or medical requirement is invented. Coordinates are optional for trip locations but required, finite, and in range for the selected C2 hotel. A hotel ID must identify exactly one supplied recommendation. Currency is an optional three-letter code; meal budget is accepted only when currency is absent or LKR. Unknown request properties are rejected. Budget and travel-style fields are accepted as metadata, but requests using them currently receive `unsupported_constraints` because the optimizer does not enforce them.

Health requirements require `consent_given: true`. Consent alone does not activate C3 medical routing. C3 retains health metadata; actual medical-aware optimization remains controlled by the separate legacy C3 medical override and is not implied by this schema.

## Journey classification and capability

`single_day`, `fixed_base_multi_day`, and `multi_destination` are separate classifications. Explicit contradictory details produce `clarification_required`. Without explicit type, a one-day request is single-day; differing start/end locations indicate multi-destination; fixed-hotel preference indicates fixed-base; flexible overnight preferences with multiple destinations indicate multi-destination. Several attraction names do not make a trip multi-destination. C3 does not use a hardcoded city pair or distance threshold.

`fixed_base_multi_day` with a selected supported C2 hotel town and `single_day` requests with explicit coordinates can invoke C3. Fixed-base trips start and end each day at the selected hotel. Single-day trips can be hotel-free, use different start/end locations, or return to their starting coordinates. The optimizer routes to the final destination and enforces its travel time in the daily schedule. Multi-destination requests use a bounded OSRM route-corridor search over OSM cities/towns; a candidate endpoint chain is accepted only after the existing daily OR-Tools optimizer schedules real road legs and attractions for every day. `requested_destinations` resolve to catalogue city/town nodes and are pinned to nightly endpoints. `must_visit_attractions` remain hard requirements. The selected result flows through the existing OSRM route geometry and restaurant ranking stages.

Multi-destination requests require the generated catalogue `Data/reference/sl_place_catalogue.csv` (or `C3_PLACE_CATALOGUE`) and OSRM configured by `OSRM_URL` (default `http://127.0.0.1:5000`). The route corridor and bounded search settings can be configured with `C3_ROUTE_CORRIDOR_WIDTH_M`, `C3_MAX_TOWNS_PER_NIGHT_LAYER`, `C3_MAX_ENDPOINT_CHAINS`, `C3_MAX_DAILY_OPTIMIZER_EVALUATIONS`, and `C3_OSRM_TABLE_CANDIDATE_LIMIT`; restaurant Table batching uses `C3_OSRM_TABLE_MAX_LOCATIONS`. Missing catalogue/attraction data or OSRM returns `data_unavailable`. The provisional model currently requires `accommodation_nights = duration_days - 1`; an omitted night count defaults to that value. It never changes the supplied duration. Every intermediate town endpoint is labelled `unconfirmed`; response status `accommodation_required` means the route is provisional and needs C2 recommendations plus an explicit selection, not that lodging is available or booked.

The spatial-temporal optimizer enforces daily start/end times (minute precision), estimated attraction service duration, OSRM driving duration, optional maximum daily driving duration, selected must-visit attractions, and supported opening windows. Attraction service times are category heuristics (culture 60, nature/beach 90, religious 60, adventure 120, urban 60 minutes; otherwise 60 minutes), not measured visit data. Waiting time before opening is scheduled. Simple weekly clock intervals and `24/7` are supported. Missing, malformed, multi-interval, holiday, sunrise/sunset, overnight, or date-incompatible hours are marked unknown. By default unknown-hour attractions may be selected and are labelled in the response; `require_verified_opening_hours=true` excludes them and can make a required visit infeasible. The response does not claim restaurant detours or meal time are scheduled in the itinerary feasibility calculation.

OR-Tools uses a finite search limit. Proven `ROUTING_INFEASIBLE` outcomes return `status: infeasible`; a search timeout without a solution returns `status: not_solved` and does not claim infeasibility.

For requests that need constraints C3 cannot enforce, the API returns `unsupported_constraints` rather than a successful itinerary: trip or meal budget optimization, travel-style preference optimization, dietary filtering, accessibility-constrained optimization, unmapped attraction interests, or medical-requirement-aware optimization. Fixed-base custom anchors that conflict with the selected hotel are also unsupported. These values are not presented as if the itinerary satisfied them.

Confirmed hotel bases across days, full OSM opening-hours syntax, budget optimization, GPS replanning, and dynamic conversational replanning are not implemented by this interface. Provisional town selection does not call C2 and does not alter the existing attraction ranking weights.

## Responses

Successful fixed-base response:

```json
{
  "schema_version": "1.0",
  "status": "planned",
  "journey_type": "fixed_base_multi_day",
  "decision_reason": "Explicit fixed-base request.",
  "enforced_constraints": ["fixed selected hotel", "driving mode", "daily start and end hours", "attraction preference scores", "restaurant cuisine ranking"],
  "not_enforced": [],
  "itinerary": {"status": "success", "trip_id": "C3_V1_c2-kandy-001", "hotel": {}, "trip": {}, "medical_support": {}, "days": [], "pipeline": []}
}
```

Provisional response shape for Galle to Anuradhapura:

```json
{
  "schema_version": "1.0",
  "status": "accommodation_required",
  "journey_type": "multi_destination",
  "overnight_requirements": [{
    "requirement_id": "overnight-day-1-3689548032",
    "day_number": 1,
    "place": {"osm_id": "3689548032", "name": "Kottawa", "place_type": "town", "latitude": 6.8430139, "longitude": 79.9655312, "source": "openstreetmap_place_node"},
    "check_in_date": null,
    "check_out_date": null,
    "party_size": 2,
    "accommodation_preferences": {},
    "accommodation_status": "unconfirmed",
    "endpoint_status": "provisional_place_node_not_hotel",
    "hotel_recommendation_requirement": {"destination": "Kottawa", "requires_component_2_recommendation": true, "requires_explicit_hotel_selection": true}
  }],
  "accommodation_notice": "The route is provisional; no hotel, availability, price, or booking is confirmed.",
  "planning_search": {"candidate_expansions": [{"corridor_width_m": 25000, "corridor_city_town_count": 139, "layer_candidate_counts": [10, 10], "corridor_attraction_count": 765}], "candidate_chains_evaluated": 1},
  "itinerary": {"status": "success", "days": []}
}
```

Clarification responses use `status: clarification_required`, a human-readable `message`, and `required_information`. Fixed-base requests with unsupported constraints use `status: unsupported_constraints`, list those constraints in `not_enforced`, and return `itinerary: null`. Pydantic request validation errors use FastAPI's standard HTTP 422 response. Missing/invalid selected-hotel IDs are validation errors or clarification responses before pipeline execution.

Single-day hotel-free example (different start/end):

```json
{
  "schema_version": "1.0",
  "journey_type": "single_day",
  "trip": {"duration_days": 1, "start_date": "2027-01-10", "end_date": "2027-01-11"},
  "locations": {
    "starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.2906, "longitude": 80.6337}},
    "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}},
    "must_visit_attractions": []
  },
  "constraints": {"daily_start_time": "09:15:00", "daily_end_time": "18:00:00", "max_daily_driving_minutes": 180},
  "journey_preferences": {"return_to_start": false}
}
```

For a round trip, omit `final_destination` and set `journey_preferences.return_to_start=true`. A successful spatial-temporal itinerary includes explicit start/end stops and, per day, stop arrival/visit/departure times, drive and visit durations, waiting, opening-hours status, and route geometry when the OSRM route stage succeeds. Each day's `schedule` accounting separates driving, visits, waiting, and elapsed scheduled duration. The restaurant pipeline remains in the same request flow; restaurant detour time is not part of the schedule constraint.

Fixed-base example: use the full Kandy request above with one selected C2 hotel. It is eligible for spatial-temporal fixed-base planning if no unsupported constraint is supplied.

Multi-destination example (3 days, two provisional nights):

```json
{
  "schema_version": "1.0",
  "journey_type": "multi_destination",
  "trip": {"duration_days": 3, "accommodation_nights": 2, "party_size": 2},
  "locations": {
    "starting_location": {"name": "Galle"},
    "final_destination": {"name": "Anuradhapura"},
    "requested_destinations": [],
    "must_visit_attractions": [],
    "flexible_visiting_order": true
  },
  "preferences": {"attraction_interests": ["culture", "nature"], "restaurant_cuisines": {"sri_lankan": 5}},
  "constraints": {"daily_start_time": "08:00:00", "daily_end_time": "18:00:00", "max_daily_driving_minutes": 240},
  "journey_preferences": {"same_hotel": false, "allow_intermediate_overnight": true, "accommodation_locations_flexible": true, "accommodation_preferences": {"preferred_type": "guesthouse"}}
}
```

An ambiguous place name returns `clarification_required`. An unavailable catalogue or OSRM service returns `data_unavailable`. A direct-route driving lower bound above the total requested drive budget returns `infeasible`; exhausting candidate chains returns `search_incomplete`; solver timeout returns `planning_timeout`. Bounded search failure is not a proof that no itinerary exists.

## Future extension

For each `overnight_requirements` entry, C4 can request hotel recommendations from C2 using the place name, dates, party size and any supplied accommodation preferences. C2 remains the hotel recommender. C4 must collect explicit selection per overnight before a confirmed-hotel itinerary is requested.

See [C3_MULTI_DESTINATION_METHOD.md](C3_MULTI_DESTINATION_METHOD.md) for the implemented Phase 5B algorithm, bounds, statuses, evaluation results and Phase 5C design.
