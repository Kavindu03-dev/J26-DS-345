# C3 Phase 6A cost functional verification

These are functional checks, not market-price observations, cost comparisons, research findings, or claims of globally optimal planning. All routes below used the existing local Sri Lanka OSRM graph and C3's existing attraction, restaurant and place data. The planner and output datasets ran in a disposable copy of the service; production datasets were not changed. The synthetic cost inputs are explicitly identified as fixtures. No live C2 hotel recommendations or reservations were used.

## Run configuration

- OSRM Route and Table APIs on `http://127.0.0.1:5000`, using the already-installed `c3-osrm` container and read-only graph mount.
- Python runtime imported from a temporary copy of C3 source and `Data/`.
- Common multi-day route: three days, Galle to Anuradhapura, 10 January 2027 to 13 January 2027, party size 2, culture/nature attraction interests, Sri Lankan cuisine preference, 08:00–18:00 schedule and 240-minute maximum daily driving.
- Multi-day cost request used advisory mode and a synthetic **LKR 40 per routed kilometre per explicitly supplied vehicle (one vehicle)** estimate. It also supplied synthetic, fixture-labeled attraction estimates of LKR 300 per person for a bounded set of POI IDs, meal estimates of LKR 1,000 per person per day (three days), and LKR 1,500 group other-expense allowance. These are test values only; they are not Sri Lankan market prices. Several chosen POIs were outside the bounded estimate list, so attraction costs remained partially unknown.

## Scenario results

| Scenario | Route result | Financial assessment |
|---|---|---|
| 1. Hotel-free Kandy–Peradeniya single-day trip; LKR 50/km, no attraction or meal amounts | `planned`; actual OSRM route 10.26 km, 16.27 min, 489 geometry points; runtime 15.78 s | `budget_feasibility_unknown`; transport LKR 513.00; accommodation explicitly not applicable; attraction, meal, and other subtotals `null`; accounted expenditure LKR 513.00. A LKR 10,000 advisory budget was requested. |
| 2. Three-day provisional Galle–Anuradhapura; LKR 100,000 advisory budget; no lodging prices | `accommodation_required`; OSRM days 112.44, 96.46, 120.76 km; durations 97.07, 111.36, 156.01 min; geometry points 1,289, 1,954, 1,488; runtime 38.78 s | `budget_feasibility_unknown`; accommodation subtotal `null`, not zero. Fixture-based transport LKR 13,186.40, attraction LKR 7,800.00, meals LKR 6,000.00, other LKR 1,500.00; accounted subtotal LKR 28,486.40; complete estimated total `null`. |
| 3. Same journey, two explicitly labeled fixture hotels and the fixture cost inputs above | `planned`; OSRM days 111.98, 99.48, 122.93 km; durations 97.59, 117.62, 161.50 min; geometry points 1,294, 2,013, 1,558; confirmation runtime 38.41 s | `budget_feasibility_unknown`; fixture accommodation LKR 24,000.00; transport LKR 13,375.60; fixture attraction estimates LKR 7,800.00; fixture meals LKR 6,000.00; fixture other expenses LKR 1,500.00; accounted subtotal LKR 52,675.60; unknown attraction costs remain. |
| 4. Same confirmed route assessed with an advisory trip budget of LKR 1 | No replanning; same actual OSRM route as Scenario 3 | `exceeds_budget_under_assumptions`; known accounted subtotal LKR 52,675.60. This is an overrun under fixture assumptions, not proven financial infeasibility. |
| 5. Same fixture hotels moved by 0.004° in latitude and longitude; C3 confirmation rerun | `planned`; OSRM days 111.71, 99.32, 120.30 km; durations 96.93, 115.05, 155.34 min; geometry points 1,290, 2,203, 1,620; confirmation runtime 38.59 s | `budget_feasibility_unknown`; accommodation remains LKR 24,000.00; recalculated transport is LKR 13,253.20; fixture attraction LKR 7,800.00, meals LKR 6,000.00, other LKR 1,500.00; accounted subtotal LKR 52,553.20; unknown attraction costs remain. |

For Scenario 2, total route distance was 329.66 km and the per-kilometre estimate was 329.66 × LKR 40 = LKR 13,186.40. For Scenario 3, total route distance was 334.39 km and the estimate was LKR 13,375.60. In Scenario 5 the reoptimized route total was 331.33 km and transport was LKR 13,253.20. Moving selected coordinates changed actual OSRM route geometry/cost; the 0.004° fixture offset reduced this specific route's calculated transport estimate by LKR 122.40. This is a fixture-specific functional comparison only.

The fixture hotel totals are LKR 12,000 per night for two nights, or LKR 24,000. Although each fixture also carried a nightly price, the assessment counted the supplied stay totals once and did not add the nightly figures again. Fixture inputs and derived records were labeled `Synthetic Phase 6A test values; not Sri Lankan market prices`. Their costs are not C2 outputs, real quotes, current rates, or bookings.

## Interpretation and limitations

- A spatially and temporally valid route can still have unknown affordability. All applicable results remain distinct from route feasibility.
- `complete_estimated_total` was null in Scenarios 1–3 and 5 because relevant cost records remained unknown. Remaining unallocated budget is not savings.
- Attraction costs were estimated for only 13 matched selected POIs in the multi-day run; other selected POIs lacked a supplied amount/tag. Restaurant data still supplies no monetary price.
- Fuel-only calculations, if used, cover fuel only. This verification used per-kilometre estimates instead. Transport costs exclude restaurant detours because restaurant stops are not scheduled.
- Scenario 4 demonstrates an over-budget advisory calculation. The available data does not provide a reliable complete-trip monetary lower bound, so the implementation does not label this as proven budget infeasibility.
