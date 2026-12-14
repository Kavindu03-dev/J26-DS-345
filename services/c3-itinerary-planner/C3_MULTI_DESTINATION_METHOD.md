# C3 multi-destination itinerary planning: audit and method proposal

**Status:** Phase 5A added an OSM place-node extraction and validated catalogue lookup (`OSM_PLACE_CATALOGUE.md`). Multi-destination routing, overnight town selection, provisional accommodation requests, and confirmed-accommodation replanning remain unimplemented. The current API returns `unsupported` with `reason_code: multi_destination_planning_unavailable`.

## Repository data and contract audit

The C3 attraction master has 2,230 rows and latitude/longitude, road-access fields, administrative district, and optional OSM address fields. `addr_city` is present on 249 rows (171 distinct values); these are attraction address tags, not a complete or validated list of overnight towns or town centres. An attraction coordinate must not be relabelled as a town-centre coordinate.

The C2 README documents a November `town_centres.csv` with 46 town centres. C2 source reads `town`, `centre_lat`, and `centre_lng` from that file. It is looked up under `C2_DATA_DIR/output_clean_v5/`; the documented default and external paths were absent in the audited environment. C2 also documents an external `sl_places_osm.csv`, which was absent. C2's checked-in recommendation request takes one `destination` per call. Its C2-to-C3 formatter can carry recommendations from multiple results, but this does not provide a C3 town-centre catalogue.

The fetched C2 branch contract (`origin/Hotel_Recommendation`) uses `for_c3.tourist_trip_details` and returns recommended hotels with `hotel_id`, name, `town`, `stay_in`, latitude, and longitude. A hotel is a C2 recommendation, not a candidate-town record. The current C3/C4 request contract has a single `selected_hotel_id`; it cannot associate separate selected hotels with several overnight dates.

An existing Sri Lanka OSM PBF and preprocessed OSRM MLD graph are mounted read-only by the `c3-osrm` container. The PBF is `D:\Component3_OSRM\sri-lanka-261001.osm.pbf`. Phase 5A installed PyOsmium in the C3 development virtual environment and extracted named city, town, and village nodes to the ignored generated file `Data/reference/sl_place_catalogue.csv`; extraction metadata and quality findings are documented in `OSM_PLACE_CATALOGUE.md`. Docker inspection confirmed the PBF mount is read-only. The extracted coordinates are mapped place nodes, not verified town centres. No C2 hotel availability or multi-night accommodation contract was added.

## Required candidate-town dataset

Before C3 can select overnight towns, provide a versioned table with at least:

| Field | Purpose |
|---|---|
| `town_id` | Stable unique key |
| `town_name` | Display name |
| `latitude`, `longitude` | Validated town-centre or mapped place coordinate |
| `c2_destination_key` | Exact destination string accepted by C2, nullable only when no C2 hotel request is possible |
| `source`, `source_id`, `source_type` | Provenance, such as OSM object ID and `place` class, or the C2 town-catalogue row |
| `source_timestamp` | PBF/data vintage for reproducibility |
| `region` | Optional district/province label for filtering and explanation |

Preferred source: the C2 team's actual `town_centres.csv`, supplied with permission and its data version, then joined to exact C2 destination keys. The OSM node catalogue now provides a supplementary geographic candidate source; it does not satisfy the C2 mapping or accommodation-availability requirements. Retain OSM IDs, place class, names, coordinates, and PBF timestamp; map each supported town to a C2 destination key only from a verified contract. Do not derive centres by averaging attraction coordinates.

## Proposed algorithm (not implemented)

Use a **layered daily graph with dynamic programming**, calling the existing spatial-temporal daily optimizer to test each candidate day. This fits the current code better than replacing it with a single country-wide RoutingModel: C3 already has a tested daily route optimizer with OSRM travel matrices, attraction selection, visit durations, opening windows, waiting, and daily driving limits. The outer planner would choose overnight nodes and the order of daily legs; the inner planner would sequence that day's attractions.

For each request, construct nodes for the starting location, requested destinations, grounded candidate overnight towns, and final location. Obtain OSRM Route geometry for the requested start-to-final corridor (and additional required waypoints when supplied). Use a configurable point-to-corridor distance only to shortlist non-required towns and attractions. Always retain required destinations and mandatory attractions even when outside the corridor. Obtain OSRM Table durations/distances for all retained candidate transitions; straight-line distance never enters route feasibility or objective cost.

Let `D` be trip days, `V` the retained location nodes, `P` attraction candidates, `R` mandatory destination/attraction requirements, and `x[d,i,j]` indicate the day-`d` transition from node `i` to `j`. Let `z[d,p]` indicate an attraction assigned to day `d`, and `q[d]` be the daily optimizer's feasible stop sequence. A candidate transition exists only when its complete daily route (road travel, attraction visits, and opening-hours waiting) is feasible. A dynamic-programming state is `(day, current_node, covered_required_set)`; transitions move to another grounded overnight node or the final location.

Proposed objective, subject to hard constraints:

`min Σ(OSRM_drive_minutes + estimated_visit_minutes + scheduled_wait_minutes) - λ Σ(attraction_utility) + μ Σ(backtrack_penalty)`

The backtrack penalty is based on progress along actual OSRM corridor geometry and is a soft term; mandatory destinations may require backtracking. `λ` and `μ` require calibration and evaluation before production use. Restaurant detours, meals, hotel prices, and budgets are excluded until those are modelled as scheduled constraints.

Hard constraints would require: day 1 starts at the requested origin; each next day starts where the previous day ends; final day ends at the requested endpoint (or origin when return-to-start is explicit); every required destination/attraction is covered exactly as requested; daily drive and complete schedule remain within limits; supported opening windows and service durations fit before closing; no attraction is assigned twice; intermediate overnight towns are used only when permitted; and the requested number of days/nights is respected. Missing town coverage, an unavailable mandatory node, and no route found must return distinct data-incomplete, unsupported, or infeasible/timeout outcomes.

This is a heuristic, not a global-optimality claim. With `K` town candidates and `|R|` flexible mandatory requirements, a direct DP over coverage masks is `O(D K² 2^|R|)` transition states before the inner OR-Tools solves. Limit/categorize candidates, cache OSRM matrices and daily subproblems by coordinate/request digest, and apply a bounded search budget. A timed-out search must remain `planning_timeout`/`not_solved`, not be reported as proven infeasible.

## Provisional and confirmed accommodation design (not implemented)

**Stage 1 provisional:** C3 returns a clearly provisional route with daily town endpoints, schedule, uncertainty, and one hotel-recommendation request per overnight. Each request includes the exact C2 destination key, check-in/check-out dates, party size, and available accommodation preferences. It contains no hotel IDs, prices, or claim that accommodation is booked. C4 calls C2 once per destination because the checked-in C2 request accepts one destination at a time.

**Stage 2 confirmed:** a versioned C3 request must carry an explicit selected C2 hotel for each required overnight, including its recommendation ID, town/destination key, coordinates, and stay dates. C3 validates coverage and dates, replaces provisional town endpoints with the chosen hotel coordinates, reruns OSRM matrices and affected daily optimizers, rebuilds route geometry and restaurant rankings, then checks every hard constraint again. If the selected hotel makes the journey infeasible, return a structured alternative-accommodation/journey-adjustment response; never move it silently. The current `HotelInformation` single-hotel field cannot express this stage.

No C2 API call, live hotel recommendation, hotel selection, or price optimization was tested or is claimed here.

## Existing pipeline boundaries and evaluation

The existing route geometry builder accepts ordered daily start, attraction, and end points, and the route-based restaurant pipeline consumes those route geometries. Phase 4 isolated OSRM verification exercised this on changing endpoints. Restaurant candidates/rankings are returned after route construction; restaurant detours and meal durations are not included in route feasibility. Existing ABSA evidence and fallback handling remain owned by the ranking stage.

Future evaluation should report mandatory destination/attraction coverage, daily drive/schedule violations, opening-hours violations and unknown-hours share, route distance/time excess against a feasible baseline, attraction utility, wait time, overnight count, confirmed-hotel feasibility rate, solver timeout rate, runtime by candidate count, and optimality gap only where a valid bound exists. Separate fixture tests from real OSRM and C2 integration results.

## Remaining Phase 5 blockers and safe next step

The existing PBF is now parsed for place nodes, and OSRM routing between the extracted Galle and Anuradhapura nodes was verified. This does not establish which intermediate overnight destinations C2 supports, or whether any lodging is recommended there. The versioned C3 contract also cannot confirm a hotel per overnight. The generic `multi_destination` API therefore stays explicitly unsupported. Obtain the versioned C2 town-centre/destination mapping and agree the per-night C2 hotel-selection payload with C4 before implementing the layered planner.
