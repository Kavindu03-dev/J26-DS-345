# C3 multi-destination functional verification

These are functional checks of the implementation against the existing Sri Lanka OSM place catalogue, attraction/restaurant datasets, and OSRM service. They are not comparative research experiments, hotel market findings, or evidence of global optimality. Fixture accommodation records below are explicitly synthetic test inputs; they are not C2 recommendations, real properties, availability claims, or bookings.

## Reproduction environment

- Branch checkpoint for Phase 5B: `9a09bfc` (`feat(c3): implement dynamic multi-destination itinerary optimization`).
- OSRM: existing local service at `http://127.0.0.1:5000`, using actual Sri Lanka road-network Route and Table responses.
- Catalogue: generated `Data/reference/sl_place_catalogue.csv`; no production datasets were changed.
- C3 pipeline runs were executed in disposable copies of the service `src/` and `Data/` folders, so generated route/itinerary artifacts did not touch production data.
- The exact structured requests and returned route summaries in this report identify functional runs; dates are fixed test dates in January 2027.

## Scenario A — Galle to Anuradhapura, three days, provisional

Exact request:

```json
{
  "schema_version": "1.0",
  "journey_type": "multi_destination",
  "trip": {"duration_days": 3, "accommodation_nights": 2, "start_date": "2027-01-10", "end_date": "2027-01-13", "party_size": 2},
  "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Anuradhapura"}, "must_visit_attractions": []},
  "preferences": {"attraction_interests": ["culture", "nature"], "restaurant_cuisines": {"sri_lankan": 5}},
  "constraints": {"daily_start_time": "08:00", "daily_end_time": "18:00", "max_daily_driving_minutes": 240},
  "journey_preferences": {"same_hotel": false, "allow_intermediate_overnight": true, "accommodation_locations_flexible": true}
}
```

Result: `accommodation_required`; elapsed request time 38.18 s. The endpoint chain selected Kottawa (OSM `3689548032`) and Narammala (OSM `637029092`). At the 25 km corridor expansion, the route corridor contained 139 city/town nodes and 765 attractions; per-night layer candidate counts were 10 and 10; daily attraction candidate counts were 500, 452 and 276; one endpoint chain reached daily optimization. Bounds were 32 OSRM Table candidates, 12 beam chains, up to 8 daily-optimizer evaluations, and 5 seconds per daily solve.

| Day | Route endpoints | Ordered attractions | OSRM road distance / duration | Schedule: drive + visits + wait = total | Route geometry | Restaurants |
|---|---|---|---:|---:|---:|---:|
| 1 | Galle → Kottawa (OSM `3689548032`) | The Sun Bastion; Memorial Pillar; Dutch Reformed Church (1755); The Aeolus Bastion; Ramasinghe Premadasa; War Heroes Statue; Mr. Dewapura Jayasena - Father of hydroelectricity; Anagarika Dharmapala | 112.44 km / 97.07 min | 96 + 480 + 0 = 576 min | 1,289 points | 5 |
| 2 | Kottawa → Narammala (OSM `637029092`) | War Heroes Monument; Veediye Bandara Statue; Srimath Anagarika Dharmapala Statue; Dr. N. M. Perera; Sir Oliver Ernest Goonatilake; Dambadeniya Museum; Palace of King Parakramabahu II; Maliga Gala | 96.46 km / 111.36 min | 114 + 480 + 0 = 594 min | 1,954 points | 5 |
| 3 | Narammala → Anuradhapura | Vessagiriya; Bodhigharaya; Archaeological museum; Ranmasu Uyana - Star Gate; Royal park (baths); Octagonal ruin; Sarananda Pirivena Buddha statue | 120.76 km / 156.01 min | 158 + 420 + 0 = 578 min | 1,488 points | 5 |

## Scenario B — Same journey with fixture accommodation and re-optimization

Two fixture selections were associated with the exact provisional OSM requirements and supplied to `/v1/itinerary/confirm-accommodation` with a matching fixture handoff per night. Each fixture coordinate was offset by 0.0004 degrees from its OSM place coordinate. Supplied fixture price was LKR 12,000/night per stay; total reported fixture cost was LKR 24,000. These values exist only to exercise coordinate-based re-optimization. Result status: `planned`; provisional planning took 38.31 s and confirmation/re-optimization took 37.82 s. `accommodation_booking_status` was `not_booked`.

| Day | Confirmed route endpoints | Ordered attractions | OSRM road distance / duration | Schedule: drive + visits + wait = total | Route geometry | Restaurants |
|---|---|---|---:|---:|---:|---:|
| 1 | Galle → fixture near Kottawa | The Sun Bastion; Ramasinghe Premadasa; The Moon Bastion; The Aeolus Bastion; Memorial Pillar; Mr. Dewapura Jayasena - Father of hydroelectricity; Anagarika Dharmapala; War Heroes Statue | 111.98 km / 97.59 min | 96 + 480 + 0 = 576 min | 1,294 points | 5 |
| 2 | fixture near Kottawa → fixture near Narammala | Indian Peace Keeping Force (1987-2000); War Heroes Monument; Veediye Bandara Statue; Srimath Anagarika Dharmapala Statue; Dr. N. M. Perera; Sir Oliver Ernest Goonatilake; Palace of King Parakramabahu II; Dambadeniya Museum | 99.48 km / 117.62 min | 116 + 480 + 0 = 596 min | 2,013 points | 5 |
| 3 | fixture near Narammala → Anuradhapura | Royal park (baths); Octagonal ruin; Ranmasu Uyana - Star Gate; Archaeological museum; Vessagiriya; Isurumuniya Museum; Sarananda Pirivena Buddha statue | 122.93 km / 161.50 min | 159 + 420 + 0 = 579 min | 1,558 points | 5 |

Attraction choice/order changed after confirmation, and all daily road measures, geometries, schedules and restaurant lists were generated again. Across the three days, provisional route distance was 329.66 km and confirmed fixture route distance was 334.39 km (+4.73 km); total OSRM route duration was 364.44 min provisionally and 376.71 min after confirmation (+12.27 min). These are two outputs from a bounded heuristic functional check, not a general comparison or performance claim.

## Scenario C — Reported accommodation unavailable

Using the Scenario A request and provisional ID, the first overnight place Kottawa (OSM `3689548032`) was sent as unavailable. C3 excluded that ID only for the relevant night layer and reran the bounded candidate search with real OSRM data. It returned `accommodation_adjustment_required`, proposing Homagama (OSM `4647981713`) for night one while retaining Narammala (OSM `637029092`) for night two. The expansion remained 25 km, included 139 corridor city/town nodes, and had 9 and 10 candidates in the two night layers after exclusion; one chain was evaluated. The response labels both places unconfirmed and supplies a new provisional ID. This demonstrates an alternative place search only; it does not establish hotel availability in Homagama.

## Scenario D — Galle to Anuradhapura, four days, provisional and fixture-confirmed

Exact request: the same request fields as Scenario A except duration 4, 3 accommodation nights, end date 2027-01-14, and a 180-minute daily drive limit. The full request was:

```json
{
  "schema_version": "1.0",
  "journey_type": "multi_destination",
  "trip": {"duration_days": 4, "accommodation_nights": 3, "start_date": "2027-01-10", "end_date": "2027-01-14", "party_size": 2},
  "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Anuradhapura"}, "must_visit_attractions": [], "requested_destinations": []},
  "preferences": {"attraction_interests": ["culture", "nature"], "restaurant_cuisines": {"sri_lankan": 5}},
  "constraints": {"daily_start_time": "08:00", "daily_end_time": "18:00", "max_daily_driving_minutes": 180},
  "journey_preferences": {"same_hotel": false, "allow_intermediate_overnight": true, "accommodation_locations_flexible": true}
}
```

Provisional status: `accommodation_required`; runtime 48.20 s. The selected OSM overnights were Bandaragama (`129616015`), Pasyala (`51237546`), Wariyapola (`6764808364`). At 25 km corridor width the planner found 139 city/town nodes, layer candidate counts 10/10/10, 765 corridor attractions, daily attraction candidate counts 449/420/338/240, one evaluated chain, and 5 s per daily solve. Limits remained 32 Table candidates, beam width 12 and at most 8 optimizer evaluations.

| Day | Provisional route | Ordered attractions | Road distance / duration | Drive + visit + wait = scheduled | Geometry points | Restaurants |
|---|---|---|---:|---:|---:|---:|
| 1 | Galle → Bandaragama | The Sun Bastion; Ramasinghe Premadasa; The Moon Bastion; The Aeolus Bastion; Memorial Pillar; Mr. Dewapura Jayasena - Father of hydroelectricity; Anagarika Dharmapala; War Heroes Statue | 95.47 km / 84.03 min | 82 + 480 + 0 = 562 min | 1,088 | 5 |
| 2 | Bandaragama → Pasyala | Buddha Statue; Samarakkodi Aramaya pagoda; Buddha Statue; Railway Museum; Buddha Statue; Buddha Statue; Buddha Statue; Bandaranayake Memorial Hall | 83.03 km / 99.96 min | 103 + 480 + 0 = 583 min | 2,090 | 5 |
| 3 | Pasyala → Wariyapola | Dedigama Kota Vehera; Dedigama Museum; Dedigama Musium; Panduwasnawara; Panduwasnura; Panduwasnuwara Palace Ruins; Panduwasnuwara Palace Ruins | 102.63 km / 138.48 min | 128 + 420 + 0 = 548 min | 1,957 | 5 |
| 4 | Wariyapola → Anuradhapura | Vessagiriya; Bodhigharaya; Archaeological museum; Ranmasu Uyana - Star Gate; Royal park (baths); Octagonal ruin; Sarananda Pirivena Buddha statue | 93.96 km / 122.27 min | 125 + 420 + 0 = 545 min | 1,213 | 5 |

The three per-night accommodations in the confirmation request were fixture-only, each offset 0.0004 degrees from its provisional OSM coordinate, with LKR 12,000 per stay supplied. Confirmation status: `planned`; confirmation/re-optimization runtime 47.69 s; booking status `not_booked`.

| Day | Confirmed route | Road distance / duration | Drive + visit + wait = scheduled | Geometry points | Restaurants |
|---|---|---:|---:|---:|---:|
| 1 | Galle → fixture near Bandaragama | 95.40 km / 83.93 min | 82 + 480 + 0 = 562 min | 1,085 | 5 |
| 2 | fixture near Bandaragama → fixture near Pasyala | 83.03 km / 99.94 min | 103 + 480 + 0 = 583 min | 2,088 | 5 |
| 3 | fixture near Pasyala → fixture near Wariyapola | 102.68 km / 138.75 min | 129 + 420 + 0 = 549 min | 1,957 | 5 |
| 4 | fixture near Wariyapola → Anuradhapura | 94.04 km / 122.45 min | 125 + 420 + 0 = 545 min | 1,223 | 5 |

The attraction optimizer was rerun at confirmation. Days 1–3 retained their provisional sequences; day 4 reordered its first two attractions to Bodhigharaya; Vessagiriya; Archaeological museum; Ranmasu Uyana - Star Gate; Royal park (baths); Octagonal ruin; Sarananda Pirivena Buddha statue. Across all days the provisional route was 375.09 km / 444.74 OSRM min; confirmed route was 375.15 km / 445.07 min. This is a fixture-specific functional comparison, not a research result.

## Scenario E — Selected hotel exceeds the daily driving limit

This used the four-day request shape from Scenario D with `max_daily_driving_minutes=150`. The provisional route returned `accommodation_required` in 48.59 s with Bandaragama, Pasyala and Wariyapola as the three overnights. A fixture selection for the Wariyapola requirement used a mapped Dambadeniya town coordinate (within the 30 km association radius); the other two fixture hotel coordinates were at their provisional places. OSRM returned a fastest-route lower bound of 160.7 minutes from the selected hotel coordinate to Anuradhapura, exceeding the original 150-minute limit. Confirmation returned `infeasible`, reason `selected_hotel_daily_driving_lower_bound_exceeds_limit`, and did not generate an itinerary or relax the limit. Confirmation request processing took 21.52 s. Since a direct road lower bound alone exceeds the cap, this is proven infeasibility for those selected coordinates and request; it does not establish that all possible hotel choices are infeasible.

## Scenario F — Required Dambulla destination and fixture re-optimization

Exact request:

```json
{
  "schema_version": "1.0",
  "journey_type": "multi_destination",
  "trip": {"duration_days": 3, "accommodation_nights": 2, "start_date": "2027-01-10", "end_date": "2027-01-13", "party_size": 2},
  "locations": {"starting_location": {"name": "Galle"}, "final_destination": {"name": "Anuradhapura"}, "must_visit_attractions": [], "requested_destinations": [{"name": "Dambulla"}]},
  "preferences": {"attraction_interests": ["culture", "nature"], "restaurant_cuisines": {"sri_lankan": 5}},
  "constraints": {"daily_start_time": "08:00", "daily_end_time": "18:00", "max_daily_driving_minutes": 240},
  "journey_preferences": {"same_hotel": false, "allow_intermediate_overnight": true, "accommodation_locations_flexible": true}
}
```

Provisional status `accommodation_required`, runtime 37.91 s. Search used 140 corridor city/town nodes (the required Dambulla endpoint is retained), candidate layer counts 10/1, 765 corridor attractions, daily attraction candidate counts 500/473/145, one optimizer chain, and the existing 32/12/8/5-second candidate/beam/evaluation/solver bounds. Overnight requirements were Kottawa OSM `3689548032` and required Dambulla OSM `258031093`.

| Day | Provisional route | Ordered attractions | Road distance / duration | Drive + visit + wait = scheduled | Geometry points | Restaurants |
|---|---|---|---:|---:|---:|---:|
| 1 | Galle → Kottawa | The Sun Bastion; Memorial Pillar; Dutch Reformed Church (1755); The Aeolus Bastion; Ramasinghe Premadasa; War Heroes Statue; Mr. Dewapura Jayasena - Father of hydroelectricity; Anagarika Dharmapala | 112.44 km / 97.07 min | 96 + 480 + 0 = 576 min | 1,289 | 5 |
| 2 | Kottawa → Dambulla | Avalokitheschwara Statue; Ibbankatuwa Megalithic Burial Site; Buddhist Museum; Museum of Wall Paintings; Sima Malakaya; Soldier | 166.85 km / 173.94 min | 175 + 360 + 0 = 535 min | 2,777 | 5 |
| 3 | Dambulla → Anuradhapura | Isurumuniya Museum; Sarananda Pirivena Buddha statue; Archaelogical Museum; Folk Museum; Mahaviharaya Alms Hall; Jetavanarama Museum; Tholuvila Monastery; Ruins | 75.57 km / 102.07 min | 96 + 480 + 0 = 576 min | 1,504 | 5 |

The two selected accommodation inputs were fixture-labelled, offset by 0.0004 degrees from their respective provisional OSM places. Confirmation returned `planned` in 37.45 s. Confirmed day distances/durations were 111.98 km/97.59 min, 167.09 km/174.70 min, and 75.64 km/102.15 min. Schedule totals were 576, 596 and 576 minutes; geometry point counts 1,294, 2,799 and 1,514; each day returned five restaurants. Attraction selection/order was recalculated; day 1 ordering changed, while Dambulla remained the required intermediate endpoint. Status `planned` describes route generation only; the supplied accommodations were not booked.

## Scenario G — Single-day and fixed-base regressions with real OSRM

Both calls ran end-to-end in disposable service/data copies against the live local OSRM instance. The single-day request was schema 1.0, one day, Kandy (7.2906, 80.6337) to Peradeniya (7.27, 80.59), 09:00–18:00, max 180 driving minutes. It returned `planned` in 15.18 s with 8 attractions, 10.26 km road distance, 16.27 min OSRM duration, 489 route geometry points, 18 scheduled driving minutes, 480 visit minutes, 0 wait, and 5 restaurants.

The fixed-base request was schema 1.0, three days/two nights, Kandy start/end, 09:00–18:00, max 240 driving minutes, with an explicitly labelled `FIXTURE-KANDY-01` hotel at (7.2906, 80.6337). It returned `planned` in 16.41 s. All three days started and ended at the selected fixture hotel. Daily results were: 3.51 km / 8.94 min, 8 attractions, 11 drive + 480 visit + 0 wait = 491 min, 245 geometry points, 5 restaurants; 14.94 km / 31.62 min, 6 attractions, 28 + 510 + 0 = 538 min, 897 geometry points, 5 restaurants; 27.20 km / 51.40 min, 8 attractions, 49 + 480 + 0 = 529 min, 1,288 geometry points, 5 restaurants. The fixture did not represent a C2 recommendation or booking.

The earlier Phase 5B run log reported these additional real-OSRM results. The original raw request/stop-level payload for these prior runs was not retained in the working tree, so only the captured fields are repeated here; missing inputs and attraction names are not reconstructed.

| Run | Captured request/behavior | Captured result |
|---|---|---|
| Four-day Galle → Anuradhapura | 4 days / 3 provisional nights; 180 min max daily drive | `accommodation_required`; Bandaragama (OSM `129616015`), Pasyala (`51237546`), Wariyapola (`6764808364`); daily routes 94.20, 83.03, 102.63 and 93.96 km; daily schedule totals 562, 583, 548 and 545 min; geometry points 1,011, 2,090, 1,957 and 1,213; 5 restaurants/day. Earlier captured drive/visit/wait minutes: 82/480/0, 103/480/0, 128/420/0, 125/420/0. Runtime 49.38 s. |
| Kandy return-to-start | 3 days / 2 provisional nights; 240 min max daily drive | `accommodation_required`; Rambewa (OSM `1981159940`), Mihintale (`1880627994`); starts/ends Kandy; daily routes 142.14, 13.12 and 136.23 km; geometry points 3,417, 272 and 3,535; restaurant counts 5, 1 and 5. Daily drive/visit/wait totals 174/420/0, 22/540/0, 167/420/0; runtime 38.93 s. |
| Required Dambulla stop | 3 days; Dambulla was required outside the initial 25 km corridor | `accommodation_required`; Kottawa (`3689548032`) then required Dambulla (`258031093`); check-in dates 2027-01-10 and 2027-01-11; route distances 112.44, 166.85 and 75.57 km; geometry points 1,289, 2,777 and 1,504; 5 restaurants/day. Daily drive/visit/wait totals 96/480/0, 175/360/0, 96/480/0; runtime 38.92 s. |
| Restrictive route budget | Galle → Anuradhapura; 3 days; maximum 30 driving minutes/day | `infeasible`, reason `road_driving_lower_bound_exceeds_trip_budget`; OSRM direct-route lower bound was about 312 min versus 90 min total permitted driving. |
| Single-day regression | Galle → Matara, one day | `planned`; 9 attractions; 51.06 km / 50.64 min road route; 885 geometry points; 5 restaurants; 54 drive + 540 visit + 0 wait = 594 scheduled min; runtime 16.03 s. |

The Phase 5B baseline also verified fixed-base multi-day behavior with automated tests. No live C2 hotel recommendation or real booking was involved in any multi-destination run.

## Limitations of these checks

- The endpoint selection is corridor/beam bounded. These runs do not establish a global optimum or global infeasibility outside the stated lower-bound case.
- Attraction opening-hour data can be unknown; unknown status is represented by the planner. The above scenarios did not require verified opening hours.
- Fixture hotel inputs validate route re-optimization mechanics only. C2 has not returned recommendations for these generated OSM requirements in this verification.
- Route distance/time changes reflect these particular fixture coordinates and optimizer outcomes; they are not general expected deltas.
- C3 carries supplied prices and nearest-hospital/accessibility evidence but does not optimize budget or claim medical/accessibility constrained routing.
