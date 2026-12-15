# C3 Phase 6A: Cost modelling and advisory budget assessment

This is an evidence-aware accounting layer. It reports costs and uncertainty after itinerary generation; it does **not** select a cheaper route, hotel, attraction set, or restaurant. It never treats missing amounts as zero. The optional request extension is implemented in C3 and requires agreement with Component 4 before it is treated as a shared contract.

## Existing data and contract audit

The structured request already contains:

- `trip.total_budget` (positive numeric trip total) and optional `trip.currency` (three-letter code).
- `trip.party_size` (optional integer count).
- `preferences.meal_budget` (positive numeric limit). The existing validator requires `trip.currency: "LKR"` when this is supplied.
- Fixed-base hotel data under `hotel.recommended_hotels`: `price_per_night` and `total_accommodation_cost` are optional LKR values; the selected ID is explicit. The C2 ranker calculates `price_per_night_lkr` by summing prices across its requested room plan, and `total_hotel_cost_lkr` as that amount times nights. C2 does not include its room plan count in `for_c3`; these two fields are all-rooms amounts, not per-room prices. C4 maps C2 nightly amounts with `price_pricing_basis: "per_stay_per_night"` and prefers C2's total stay amount when present. A standalone per-room nightly amount requires `price_pricing_basis: "per_room_per_night"` and explicit room quantity.
- Confirmed overnight hotels carry optional `price_per_night`, `total_accommodation_cost`, `currency`, dates and an optional room count. A supplied stay total takes precedence over nightly cost.

The C3 attraction master has 2,230 POIs and a `fee` field; 15 current records have `yes` or `no`, with no fee amounts. Restaurant datasets have no monetary price field. OSRM supplies routed distances and durations, not transport prices. The C2 contract provides hotel prices in LKR, but C3 cannot establish that an amount is a current live booking price independently. No fuel, per-kilometre, rental, taxi, toll, parking, or exchange-rate data is embedded.

## Request extension

The structured API accepts schema versions `1.0` and `1.1`; existing 1.0 callers remain valid. C4 should use 1.1 for the additive cost-assessment fields. `budget_assessment_mode: "advisory"` explicitly requests assessment without making the budget a hard route constraint. When a budget field is supplied without this mode, C3 preserves the existing `unsupported_constraints` response; it will not silently downgrade a mandatory budget to advisory. `cost_assumptions` may be supplied for assessments even when there is no total budget.

```json
{
  "schema_version": "1.1",
  "journey_type": "single_day",
  "trip": {"duration_days": 1, "party_size": 2, "total_budget": 20000, "currency": "LKR"},
  "locations": {
    "starting_location": {"name": "Kandy", "coordinates": {"latitude": 7.2906, "longitude": 80.6337}},
    "final_destination": {"name": "Peradeniya", "coordinates": {"latitude": 7.27, "longitude": 80.59}}
  },
  "preferences": {"meal_budget": 4000},
  "budget_assessment_mode": "advisory",
  "cost_assumptions": {
    "currency": "LKR",
    "transportation": {"method": "per_km", "cost_per_km": "50.00", "vehicle_quantity": 1},
    "attraction_estimates": [{"poi_id": "POI_OSM_000001", "amount": "500.00", "pricing_basis": "per_person"}],
    "meal_estimates": [{"amount": "1200.00", "pricing_basis": "per_person_per_meal", "quantity": 2}],
    "meal_estimates_complete": false,
    "accommodation_estimates": [],
    "other_expenses": [{"name": "Parking", "amount": "300.00", "pricing_basis": "per_group"}],
    "other_expenses_complete": false
  }
}
```

Cost inputs accept finite, non-negative decimal amounts, including explicit zero. The currency is currently LKR only; another valid three-letter currency produces an explicit unsupported-currency assessment without conversion. Per-kilometre and fuel methods require an explicit `vehicle_quantity`; party size is never interpreted as vehicle count. Fuel inputs use `fuel_price_per_litre` and `fuel_efficiency_km_per_litre`. Alternative transport methods cannot be combined in one transportation assumption. `fixed_trip` is a user-entered trip total; use `daily_transportation_costs` for one or more day-specific fixed totals. Days without an entered amount remain unknown. Per-vehicle toll/parking estimates require an explicit `quantity`.

Attraction estimates are keyed by stable `poi_id`; their basis is `per_person` or `per_group`. Meal estimates support per-person/per-group per-meal, daily and trip totals; `quantity` is meal count or applicable daily/trip count. `preferences.meal_budget` remains a limit, not evidence of expected spend. `meal_estimates_complete` and `other_expenses_complete` are explicit user assertions that estimates cover those categories; they are not C3-verified market data. Accommodation estimates may target an overnight requirement ID or selected hotel ID. Per-night/per-room estimates require both `room_quantity` and `night_quantity`; a per-stay estimate is counted once. Set `cost_assumptions.fixture_label` for synthetic test values: records derived from those assumptions are tagged with that fixture label and are not market evidence.

## Accounting rules

Amounts use Python `Decimal` internally and are serialized as two-decimal strings. Cost records include category, amount or null, currency, unit, quantity, pricing basis, day/night/date, source, evidence status, estimation method, reference ID, and limitation note.

- **Accommodation:** use supplied `total_accommodation_cost` once when present, even if a nightly price is also present. Otherwise a C2 all-rooms nightly amount is multiplied by applicable nights only. A per-room amount is multiplied by explicit rooms and nights. Missing basis, rooms, or dates leave the total unknown. Derived totals are labeled as estimates. A provisional OSM town is not a hotel; it remains unknown unless a clearly identified user estimate is supplied. Fixture accommodation remains labeled `fixture` in its cost source and is not represented as a C2 quote or booking.
- **Transportation:** per-kilometre is OSRM kilometres × user LKR/km rate × explicitly supplied vehicle count. The rate is assumed to include fuel. Fuel-only is distance ÷ user km/litre × user LKR/litre × vehicle count; it excludes rental, driver, tolls, parking and maintenance. Fixed trip/day costs are counted exactly as entered. Actual route distances are taken from the final itinerary response, so confirmation recomputes transport cost after hotel-coordinate reoptimization. Restaurant detours are excluded because meals are not scheduled stops.
- **Attractions:** `fee=no` creates a source-indicated zero **entrance fee** only; it does not exclude other activity charges. `fee=yes` means fee amount unknown. Blank/missing fee is unknown. Explicit user estimates match by `poi_id` and apply the stated per-person/group basis; a per-person total needs party size.
- **Meals/restaurants:** no restaurant price is inferred. User estimates are expected expenditure and use the stated person/group and meal/day/trip quantity. No meal estimate means unknown expenditure. Restaurant ranking weights are unchanged.
- **Other:** optional user estimates such as tolls and parking are included only with explicit pricing basis and quantity where needed.

No actual savings are reported. `remaining_unallocated_budget_after_accounted_costs` is budget minus known accounted amounts, can be negative, and is not savings. `complete_estimated_total` is null while any applicable category remains unknown. Coverage is reported by category, not as a percentage that might imply completeness.

## Assessment statuses and example response

- `budget_not_requested`: no total budget was supplied; the cost ledger may still be returned.
- `within_budget_under_assumptions`: all categories are accounted under supplied evidence/estimates, and the total is within budget.
- `exceeds_budget_under_assumptions`: known accounted amounts exceed the budget. This is not automatically proof of infeasibility where costs are estimates.
- `budget_feasibility_unknown`: the known total does not exceed budget, but one or more relevant categories are missing or partial.
- `clarification_required`: a trip budget lacks currency.
- `unsupported`: currency other than LKR was requested.

```json
{
  "status": "budget_feasibility_unknown",
  "currency": "LKR",
  "requested_total_budget": "20000.00",
  "meal_budget_limit": "4000.00",
  "meal_budget_assessment": "budget_feasibility_unknown",
  "category_subtotals": {"accommodation": "0.00", "transportation": "625.00", "attraction": "1000.00", "meal": "2400.00", "other": "300.00"},
  "total_accounted_expenditure": "4325.00",
  "complete_estimated_total": null,
  "remaining_unallocated_budget_after_accounted_costs": "15675.00",
  "remaining_is_savings": false,
  "missing_cost_categories": ["attraction", "meal", "other"],
  "financial_feasibility": "budget_feasibility_unknown",
  "route_feasibility_is_separate": true,
  "budget_optimization_performed": false
}
```

The sample is a schema illustration only; its values are not market observations. A `fee=no` entrance may be zero while other attraction costs remain missing, and a one-day trip can still have unknown meal, parking, or other costs. C3 currently has no data source that establishes a reliable lower bound for the complete cost of a trip, so it does not return proven monetary infeasibility. An estimated overrun is reported as such.

## Unsupported mandatory constraints and future optimizer formulation

Without explicit advisory mode, mandatory `trip.total_budget` and `preferences.meal_budget` remain unsupported because route selection does not enforce monetary limits. Advisory results do not alter route choice and do not claim that an itinerary is cheapest.

For a future OR-Tools model, let binary decision variable `x_i` indicate selected attraction `i`, and `y_ij` indicate travel arc `i→j`. A monetary resource constraint could take the form:

`fixed_accommodation + selected_meal_allowance + Σ_i(fee_i × party_basis_i × x_i) + Σ_ij(distance_ij × transport_rate × vehicle_count × y_ij) + supplied_other_costs ≤ total_budget`.

Accommodation for confirmed nights is a fixed term; provisional nights with unknown hotels cannot be treated as zero and would need a selected cost, explicit estimate, or a bounded unknown-cost capability response. Per-person attractions and meals scale by party size; per-group amounts do not. Fuel estimation would substitute `distance × fuel_price / efficiency`. A cost dimension/cumulative arc cost in OR-Tools can enforce supported integer minor-unit monetary limits, but only after currency conversion policy (currently LKR), fee/price coverage, fixed/variable costs, missing-data policy, and feasible bounds are agreed. Bounded multi-destination search would also need cost-aware chain ranking and pruning. No such optimizer changes are implemented in Phase 6A.

## Data required for later phases

Future collection should add dated, sourced and currency-tagged attraction fee amounts and restaurant menu/meal prices; define whether fees are per person, group, or activity; collect lodging room quantity and quote validity; and obtain user-confirmed transport mode, vehicle count, unit rates, fuel efficiency, tolls/parking and their inclusions. Any live quote needs retrieval time and source evidence. Unknowns must remain explicit.
