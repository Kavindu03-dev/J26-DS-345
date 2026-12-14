# Component 4 to Component 3 structured itinerary interface

This document describes the C3-owned, versioned interface at `POST /v1/itinerary/plan`. Component 4 supplies structured intent and coordinates calls to C2; C3 validates the request, classifies the journey, and invokes its existing optimizer only when its current capabilities can honor the request.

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

Only `fixed_base_multi_day` with a selected supported C2 hotel town can currently invoke the existing pipeline. The pipeline starts and returns to that selected hotel, uses driving, honors whole-hour daily start/end values, maps attraction interests to existing C3 preference scores, and passes cuisine scores to existing restaurant ranking. C3 returns explicit capability status without calling the optimizer for single-day and multi-destination requests.

For fixed-base requests C3 also declines to generate an itinerary when the request contains requirements the current optimizer cannot enforce: requested destination inclusion, must-visit attraction inclusion, fixed destination order, custom start/end different from the hotel, trip or meal budget optimization, travel-style preference optimization, dietary filtering, accessibility-constrained optimization, maximum daily driving duration, minute-level daily windows, unmapped attraction interests, or medical-requirement-aware optimization. These values are not presented as if the itinerary satisfied them.

Intermediate overnight location optimization, multiple hotel bases, opening-hour constraints, budget optimization, GPS replanning, and dynamic conversational replanning are not implemented by this interface. Hotel and destination metadata is retained for future C4 orchestration; it does not alter the present scoring algorithm.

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

Capability response for Galle to Anuradhapura:

```json
{
  "schema_version": "1.0",
  "status": "unsupported",
  "journey_type": "multi_destination",
  "message": "multi_destination optimization is not implemented in C3 yet.",
  "capabilities": {"implemented": false, "reason": "The current optimizer supports fixed-hotel multi-day trips only."},
  "required_information": [],
  "not_enforced": []
}
```

Clarification responses use `status: clarification_required`, a human-readable `message`, and `required_information`. Fixed-base requests with unsupported constraints use `status: unsupported_constraints`, list those constraints in `not_enforced`, and return `itinerary: null`. Pydantic request validation errors use FastAPI's standard HTTP 422 response. Missing/invalid selected-hotel IDs are validation errors or clarification responses before pipeline execution.

Single-day example: set `journey_type` to `single_day`, `duration_days` to 1, and supply a starting/final/requested location. C3 responds `unsupported` because single-day optimization is not yet implemented.

Fixed-base example: use the full Kandy request above with one selected C2 hotel. It is eligible for the existing fixed-base pipeline if no unsupported constraint is supplied.

Multi-destination example: set `journey_type` to `multi_destination`, `duration_days` to 6, and locations to Galle and Anuradhapura. C3 validates and classifies it, then responds `unsupported`; it does not create a false fixed-hotel itinerary.

## Future extension

For intermediate stays, C4 can request hotel recommendations from C2 for each location that C3's later overnight planner identifies. C3 will own route and overnight optimization; C2 remains the hotel recommender. This phase only retains the fields needed to support that orchestration later.
