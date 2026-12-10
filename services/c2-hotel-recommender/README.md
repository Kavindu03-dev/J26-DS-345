# C2: Personalised hotel ranking and price intelligence

Owner: Hansada S.A.B. This service takes a tourist's requirements as JSON and returns ranked hotels. For each hotel
it checks the must-haves, the features, the fair price and where to book. It also sends what Component 3 needs.
Understanding the tourist's own words (a sentence) is **Component 4's** part: Component 4 turns them into this JSON
and calls `POST /recommendations`. C2 has no language model and needs no Ollama.

```
tourist's requirements as JSON (team contract: destination, dates, guests, budget_lkr, must, wishes, health, ...)
  -> hotels in the town (our 46 data towns, or hotels within 10-25 km of any other town)
  -> Gap 2  feature check: listing + Component 1 reviews     -> yes / no / not sure (and is it true NOW?)
  -> Gap 5  nearest hospital WITH AN EMERGENCY UNIT, minutes by car (OSRM), lift / steps, wheelchair access,
            not on a steep hill (30 m height map)
  -> must-haves: a hotel that fails one is removed; "not sure" hotels come last and are marked
  -> Gap 3  fair price (price model) + what you pay for things you don't need or don't get
  -> SLTDA  is it in the tourism board's register? + the cheapest registered hotel within 3 km if not
  -> score  wishes 40% + trusted rating 30% + value 20% + interests 10%  (weights in src/c2/settings.py)
  -> Gap 4  where to book: Booking.com vs Trip.com vs Agoda, same-deal rules (September data only)
  -> answer for Component 4 (team contract) + Output 2 for Component 3
```

## Component 1: real trusted reviews (since 1 Dec 2026; new C1 data 3 Dec 2026)

C2 reads **Component 1's export** by itself: `services\c1-review-engine\data\c2_hotels.json` in the team repo (one
record per Booking.com hotel id, made in C1's folder by `python src/04_aggregation_alerts/05_export_c2_inputs.py`).
C1 decides which reviews are real; C2 uses what they say.

| Setting | What |
|---|---|
| nothing set | the export file if it is there (`c1_mode: file`), else made-up scores (`dummy`) |
| `$env:C1_MODE="http"; $env:C1_URL="http://localhost:8001"` | ask Component 1's service: `GET /c2/hotels/{booking_hotel_id}` (404 = no reviews for that hotel; if the service is down, hotels are ranked without it) |
| `$env:C1_MODE="dummy"` | made-up scores (the tests always use these) |
| `$env:C1_FILE="..."` | another export file |

**C1's data of 3 Dec 2026:** a random sample of up to 50 written English Booking.com reviews per hotel, for all
3,022 hotels in C1's list (C2's 2,238 added), read with C1's fixed scraper (real review scores; see C1's README
section 6) -> 87,307 reviews, 22,842 left out as suspicious, 64,465 trusted. **1,958 of C2's 2,238 hotels (87.5%)
have C1 records** (28 Nov: 303, 13.5%); 1,425 have at least 10 trusted reviews, so C1's opinion is used for them
(28 Nov: 269).

What C2 takes from Component 1:

- **Guests' opinion** (the "quality" part of the score, 30%): C1's six aspect scores (food, staff, room,
  cleanliness, location, WiFi; 0-5, from its trusted reviews) put on the Booking.com 10-point scale:
  `2.118 x mean aspect score - 0.818`, fitted on the 1,425 hotels with a Booking.com rating and at least 10 trusted
  reviews (r = 0.93, typical gap 0.18 points; the 1 Dec fit `2.463 x - 2.529` read 0.19 points too low on the new
  data), so hotels with and without C1 data are judged on the same scale. A hotel with fewer than 10 trusted
  reviews, or none in C1, uses its Booking.com rating. The explanation says which: *"Guests' opinion 8.8/10
  (Component 1 from 39 trusted reviews; 11 left out as suspicious)"* or *"Booking.com rating 8.7/10 (no Component 1
  reviews for this hotel yet)"*; the answer has `quality` (`rating`, `source`, `trusted_reviews`, ...).
  Not C1's `overall_trust_score` (how genuine the reviews are, not how good the hotel is; r = -0.22). C1's
  `time_decay_rating` works now that real review scores are read (r = 0.86; it was -0.16 when every score was 8.0),
  but the aspect scores follow the Booking.com rating more closely.
- **Verified facts** (`verified_aspect_facts`, sentences from trusted reviews): a listed feature is **confirmed**
  ("great pool") or **contradicted** - only when the problem is tied to the feature: "the pool was closed / under
  repair", "no pool", "no lift", "the WiFi did not work", "noisy". Not: "the pool shower was not working", "no pool
  towels", "pool table", "a pool in the river", "the pool was closed until 8:30" (opening hours). "Far from noise",
  "away from the loud main street" and "traffic noise is not an issue" count as quiet. "On or near the beach" is
  confirmed only by where the beach is ("2 minutes to the beach", "beach access"), not by "a day on the beach" or a
  hotel name. These rules were tightened on 3 Dec after reading the changed answers on the bigger data.
  On the 1,958 hotels: 2,345 confirmations, 145 contradictions (quiet 44, pool 35, not on a steep hill 25, parking
  11, WiFi 8, ...), 389 feature answers changed (e.g. beach no -> yes 85, quiet not sure -> yes 70, breakfast
  no -> yes 60, quiet yes -> no 31, pool yes -> no 18; "not on a steep hill" is decided by the height map). C1's WiFi aspect score is not used for WiFi (it follows the
  overall rating, not Booking.com's WiFi score).

**Effect on the ranking (46 towns x 3 dates, top 5, no must-haves):** 405 of the 681 hotels shown (59.5%) now use
C1's opinion (28 Nov data: 21.5%); compared with no C1 at all, 26% of the top-5 lists keep the same order and 90% of
their hotels stay.

### Hotels Component 1 has not checked yet: their reviews are collected when C2 recommends them (since 9 Dec 2026)

The master data of the reviews stays **Component 1's** (its hotel list, its master review dataset, its
`c2_hotels.json`). C2 only asks Component 1 for more, in two cases (`src/c2/live/reviews.py`):

1. **A recommended hotel has no Component 1 record** (a new hotel of the weekly data, or one the live search found):
   C2 starts Component 1's `live_update.py --booking-id <id>` in the background. Component 1 adds the hotel to its
   hotel list, collects a random sample of 50 English Booking.com reviews with **its own scraper**, checks them with
   **its own trust engine** and aspect model (the same code as its full run, only for this hotel) and adds the hotel
   to `c2_hotels.json`. C2 reads that file again for every request, so **from the next request on** the hotel is
   ranked with its trusted reviews. The answer for the hotel says so: `review_collection` (`queued`, `collecting`,
   `done`, `no_reviews`, `failed`, `waiting`, `paused`) and one sentence, e.g. *"Component 1 will collect and check
   this hotel's guest reviews in the next few minutes; your next search uses them."*
2. **Once for every weekly export:** the export's new hotels are added to Component 1's hotel list without reviews
   (`live_update.py --add-hotels`, = C1's `add_c2_hotels.py --append`, which backs up the list first). Their reviews
   come when C2 recommends them, or with Component 1's next full run.

The answer is never slower: one hotel at a time in the background (about 1-2 minutes each), at most 3 hotels of one
answer and 20 an hour (Booking.com must not be asked too often); a hotel that failed is tried again after 7 days;
when Booking.com shows its bot page (CAPTCHA / 403), nothing is asked for an hour. Every job is listed in
`<live folder>\review_collection.csv` (C2) and `services\c1-review-engine\data\processed\live\live_updates.csv`
(Component 1). `GET /reviews/collection` shows the queue and the last jobs; `/health` has `c1_review_collection`.

| Setting | What |
|---|---|
| nothing set | on when C1's `live_update.py` is there, C2 reads C1's own `c2_hotels.json` (`c1_mode: file`) and the live search is on |
| `$env:C2_LIVE_REVIEWS="0"` | off (the tests always switch it off) |
| `$env:C1_PYTHON="..."` | the Python that runs Component 1 (default: a `.venv` / `venv` in C1's folder, else the same Python as C2; it needs C1's `requirements.txt` and `python -m playwright install chromium`) |
| `$env:C1_DIR="..."` | Component 1's folder (default: `services\c1-review-engine` of the team repo) |

Do not run Component 1's full scraper while C2 is running with this on (both write C1's scraper checkpoint).
Tested in the cloud with a copy of Component 1: a hotel added this way gets exactly the same trusted reviews, aspect
scores and `c2_hotels.json` record as a full run of all of Component 1's stages (C1's `tests/test_live_update.py`).

## Run it on your laptop (PowerShell)

```
cd "C:\Users\USER\Desktop\Research Project Code\J26-DS-345\services\c2-hotel-recommender"
pip install -r requirements.txt
pytest
```

The data folders are found automatically on your laptop (`D:\Research\hotel_preprocessing\hotel_preprocessing`
and `D:\Research`). On another computer, set them first:

```
$env:C2_DATA_DIR="D:\Research\hotel_preprocessing\hotel_preprocessing"   # the folder with output_clean_v5\ etc.
$env:C2_EXTRA_DIR="D:\Research"        # sl_hospitals_osm.csv, sl_places_osm.csv, hotel_urls.csv, sl_hospitals_levels.csv,
                                       # hotel_hospital_access.csv, hotel_hills.csv
```

**Which data and price model.** The service uses **the weekly model** when an export of it is there (see "The
weekly model" below), else the **November 2026 data** when its files are there, else the September data:

| | Weekly (default once exported) | November | September |
|---|---|---|---|
| tables | `output_clean_weekly\<day>\` (the newest export) | `output_clean_v5\` | `output_clean\` |
| price model | `models_weekly\<day>\booking_weekly_*` (the weekly LightGBM model, kept every Sunday only when better) | `models_v5_lgbm\booking_v5_lgbm_*` (LightGBM, typical error 27.1%) | `models\booking_*` (gradient boosting, 26.1%) |
| hotels | every hotel the daily runs have seen (3,220 with prices on 8 Dec 2026) | 2,238 Booking.com hotels in 46 towns | 1,116 hotels in 15 towns |
| sites | Booking.com only | Booking.com only | Booking.com, Agoda, Trip.com (where to book) |
| prices collected | every day since 20 Nov 2026 (C2 keeps check-in days from 4 weeks ago on) | 20-23 November 2026, 8 check-in dates | 25-27 September 2026, 20 check-in dates |

To choose: `$env:C2_DATA_VERSION="november"` (or `"september"`, `"weekly"`; nothing = the default above). Use
`"november"` when your results must match the thesis numbers of the November model.
In the November data a hotel belongs to the town whose centre is nearest (`town`, from `town_centres.csv`), or to
a town Booking.com listed it under if it is within 10 km of that town's centre. For small towns Booking.com also
lists hotels 15-50 km away, and those are not shown as "in" that town.

### The weekly model (since 9 Dec 2026)

The cloud pipeline (`D:\Research\hotel-price-weekly`) collects prices every day and trains a new model every Sunday;
it keeps the new model in `models\current\` **only when it is better** than last week's on that week's unseen hotels.
To give C2 that model and every price collected so far, after the Sunday model job:

```
cd D:\Research\hotel-price-weekly
git pull
python pipeline\c2_export.py           # about 10-20 minutes
```

Then restart `uvicorn`. `c2_export.py` builds the tables again (the same two steps as the Sunday job), gives every
price an **honest fair price** (test hotels: the model in use, which never learned them; training hotels: 5
cross-validation models, each never saw a fifth of the hotels - the same way the town limits are made), checks
the saved files give the same fair prices, and saves a **new** dated folder: `output_clean_weekly\<day>\` +
`models_weekly\<day>\` (an earlier export is never overwritten; a half-made one ends in `.partial` and is never used).
C2 uses the newest complete one; `$env:C2_WEEKLY_EXPORT="2026-12-08"` picks an older one. Run it again any day
for the newest prices (same model until the next Sunday).

What changes with the weekly model:
- **Inputs:** the weekly model has 655 inputs (November: 591). The new ones are more hotel-name words and facilities
  (they come from the hotels' own files) and `event_name` (Christmas, New Year's Eve, Vesak ...). C2 gives the model
  the event of the tourist's dates from the export's `event_calendar.csv` (the scraper's own event calendar), so the
  model sees exactly the names it learned (`src/c2/events.py`).
- **Prices:** C2 keeps the prices it needs, not every day ever collected: check-in days from 4 weeks before the
  export on, and per hotel one check-in day per week (the newest, with all its guest types).
- **Live search:** hotels found live are kept in `output_clean_weekly\live\` for every export; once the daily runs
  collect such a hotel, its collected prices are used instead.
- `GET /health` says which data and model are in use (`price_model`).

Before you rely on a new export, compare its answers with the November model (or two exports):

```
python experiments\compare_versions.py                          # November vs the newest weekly export
python experiments\compare_versions.py weekly:2026-12-06 weekly # an older weekly export vs the newest
```

First comparison (export of 8 Dec 2026, model learned up to 6 Dec; the same town limits for both; 46 test
requests, 47 request towns, top 5 each): 56% of the hotels shown are the same; verdicts good value / within range /
overpriced: November 22% / 78% / 0%, weekly 25% / 74% / 1%; the 120 hotels shown by both: fair price moved by a
median of 13.8%, verdict changed for 18; **no shown hotel breaks a must-have with either model**. Must-have proof
with the weekly export (35 requests): A 88 of 175 (50.3%), B 17 of 162 (10.5%), C 0 of 161 (0%), "not sure" 4.3%.
Honest fair prices of that export (typical error): test hotels 26.5%, training hotels (cross-validation) 28.5%.

**Demo from the command line** (a JSON file with the tourist's requirements):

```
python recommend.py my_request.json                            # the team contract JSON ("destination", ...)
python recommend.py experiments\example_request.json           # or the internal format (Output 1)
python recommend.py my_request.json --json                     # the full JSON answer
```

A request, as Component 4 sends it:

```json
{"destination": "Kandy", "check_in": "2026-12-20", "check_out": "2026-12-22", "adults": 2,
 "budget_lkr": {"max": 15000}, "must": ["pool"], "wishes": {"quiet": "high"}, "not_needed": ["bar"],
 "health": ["mobility"], "health_consent": false, "interests": ["culture"], "top_k": 5}
```

A nightly budget (`budget_lkr.max`) and every health need become must-haves (heart / breathing: near a hospital;
mobility / elderly: few steps or a lift; wheelchair: wheelchair access; with `hotel_hills.csv` also not on a steep
hill). Budgets are in rupees: converting dollars or lakhs is Component 4's job.

**As a service** (for Component 4):

```
uvicorn src.main:app --port 8002
```

Open http://localhost:8002/docs to try it in the browser.

| Endpoint | What it does |
|---|---|
| `GET /health` | is the service up, and which data / price model it uses |
| `POST /recommendations` | the tourist's requirements as JSON: team contract request (destination, dates, budget_lkr, ...), plus optional extras: `must`, `wishes`, `not_needed`, `health`, `health_consent`, `nights`, `budget_total_lkr`; the answer also has `for_c3` |
| `POST /recommendations/live` | `{"request": <the same JSON>, "town": "Tangalle"}`: search Booking.com live when an answer says `live_search.needed` |
| `GET /hotels/{hotel_id}` | one hotel: feature checks, nearest hospital, C1 scores |

## What comes back

Each hotel has the contract fields (`hotel_id, name, rank, score, price{expected_price_lkr, price_status,
best_platform, offers}, explanation`) plus extras: `latitude, longitude, nights, total_hotel_cost_lkr,
budget_left_lkr, booking_url, nearest_hospital, must_check, feature_checks, price.what_if, price.breakdown,
price.explanation, price.good_value, price.price_limits, free_cancellation, registration, registered_nearby`.
`for_c3` is Output 2 for Component 3: `tourist_trip_details` (the tourist's own trip as it came in - towns,
dates, people, total budget - passed on unchanged; C2 does not plan the trip, Component 3 does), `interests`,
`health` and C2's `recommended_hotels`. Health needs are in it only when `health_consent` is true, as categories only.

Prices are **per night for all rooms, taxes included**. They were collected on 20-23 November 2026 for 8
check-in dates (September data: 25-27 September 2026, 20 check-in dates; each answer says which in
`prices_collected`). The service uses the collected date closest to the tourist's date in the year, then moves the
price to the tourist's dates with the price model. A price far from the hotel's own usual price is skipped.

## Good deal / Looks high: each town has its own limits

"Potentially Overpriced" and "Good value" use **the hotel's own town's limits** from `price_margins.csv`, not one
fixed ±30% for the whole country. The weekly cloud pipeline (`hotel-price-weekly`) makes this file again every
Sunday: for every price, ratio = price / fair price from a model that never saw the hotel; Good deal = the cheapest
1 in 10 of the town's ratios, Looks high = the dearest 1 in 10. Small towns borrow from their province:
limit = (n x town + 60 x province) / (n + 60), n = the town's hotels. Example (file built 26 Nov 2026): Kandy,
Good deal = 45% or more below the fair price, Looks high = 78% or more above.

Where the service looks for the file (first found wins):

1. `$env:C2_PRICE_MARGINS="D:\path\to\price_margins.csv"` (`off` = the fixed 30% rule)
2. `price_margins.csv` in the price model's folder (e.g. `models_v5_lgbm\`; each weekly export has its own copy,
   made by the Sunday job for that same model)
3. `D:\Research\hotel-price-weekly\models\current\price_margins.csv` (run `git pull` there to get the newest)

A town that is not in the file uses its province's, then the whole country's limits; no file at all = the old fixed
30% rule. Each answer says which was used (`price.price_limits`, and a line in `notes`). Restart `uvicorn` after
a new file.

## Is the hotel registered with SLTDA?

Every hotel says whether it is in the **Sri Lanka Tourism Development Authority (SLTDA) register**. Booking.com
never shows this (0 of 2,796 hotels show an SLTDA number), and SLTDA's own website shows the register but no prices
and no recommendations. This service puts the two together: the register answer next to "overpriced or not".

| Answer on the hotel | What it means | How sure (hand check of 250 hotels, 29 Nov 2026) |
|---|---|---|
| SLTDA registered | in the register, licence valid | 98% of these matches were right |
| SLTDA licence not renewed | in the register, but no valid licence | same matching as above |
| SLTDA: not confirmed | a place with a similar name is in the register | right only about half the time |
| Not found in SLTDA register | no match | about 6 in 100 are registered under another name, so never "illegal" |
| SLTDA registered, licence renewal not checked | our copy of the register is older than the licence's end date | download the register again |

Example (Mirissa, 2 adults, 20 January 2027; none of the top 5 is confirmed), number 4, Mermaid Inn: *"Not found in
the SLTDA register. Our check misses about 6 in 100 registered hotels, so this does not mean it is illegal - ask the
hotel for its SLTDA registration number before you book. Registered option nearby: Sea Breeze Hotel, 0.8 km away,
about Rs 10,000 a night (Rs 1,100 more) - not overpriced."* With "registered hotels only", all 5 are registered
(Mirissa has 10).

- **"registered" as a must-have or a wish.** In the JSON: `"must": ["registered"]`, or
  `"wishes": {"registered": "high"}` (Component 4 decides which from the tourist's words). Only a valid licence counts
  as yes. Every other answer is "not sure", so a hotel is **never removed** for it: registered
  hotels come first, the others after them, marked NOT CONFIRMED.
- **A registered option nearby.** A hotel that is not confirmed also gets the cheapest registered hotel within 3 km
  that meets all the same must-haves (`registered_nearby`), so the tourist sees what choosing a registered hotel
  costs. A "Potentially Overpriced" one is shown only if there is no other.
- **No price warning.** "Potentially Overpriced" is no more common at registered hotels than at the others (9.0% vs
  10.1% of their prices), so the register answer is shown next to the price verdict, not mixed into it.

The file is the newest `hotel_sltda_match_<date>.csv(.gz)` (by the date in its name) from two places:

1. `D:\Research\hotel-price-weekly\data\sltda\match\` - the **monthly cloud job** (`sltda.yml` in the weekly
   pipeline: the 3rd of every month, and also 16 January and 16 February). It downloads the register and checks every
   hotel collected so far. Run `git pull` in `D:\Research\hotel-price-weekly` to get it.
2. `output_clean_v5\` - the laptop notebook `notebooks\sltda_matching.ipynb` (the 29 Nov 2026 file with the hand check).

On the same date the cloud file wins. `$env:C2_SLTDA_MATCH="D:\path\to\file.csv"` picks another file, `off` = no
file (every hotel: "SLTDA: not checked"). **327 of the 351 valid licences in the 29 Nov 2026 file end on 31 Dec
2026**: after the January cloud runs, `git pull` and restart `uvicorn`, else those hotels show "licence renewal not
checked". Restart `uvicorn` after every new file.

**Before / after** (`python experiments\registration_check.py`; every data town x 3 dates x {no budget, the town's
typical price}, plus the 46 test requests in `experiments\test_requests.jsonl`: 322 requests, 1,567 top-5 hotels, November data, town limits from
`price_margins.csv`):

| | Before | After |
|---|---|---|
| top-5 hotels where the tourist is told the register answer | 0% | 100% |
| top-5 hotels not confirmed in the register | 83.7% (cannot be seen) | 83.7%, each one marked |
| number-1 hotel not confirmed | 83.8% (cannot be seen) | 83.8%, marked |
| with the "registered" must-have: top-5 hotels registered | 16.3% (no such must-have) | 63.7% |
| ... requests where all 5 are registered | | 42.2% (the rest: not enough registered hotels in the town) |
| ... hotels removed | | 0 |
| ... average top-5 price | | +19.1% (median) |
| ... top-5 hotels Potentially Overpriced | 0.2% | 2.2% |

For the not-confirmed top-5 hotels, 58.2% get a registered option within 3 km (median 1.3 km away). It costs a median
Rs 3,540 (29.9%) more a night, is cheaper or about the same for 35.1%, is not overpriced for 97.6%, and its Booking.com
rating is a median 0.8 points lower. (The best-scored registered hotel nearby would cost a median 62% more, so the
cheapest is shown.)

## Christmas and New Year: compulsory gala dinners the price leaves out (since 9 Dec 2026)

Many Sri Lankan hotels add a compulsory Christmas Eve / New Year's Eve gala dinner or "festive supplement" that is
**not in the Booking.com price** - they write it only in Booking.com's "The fine print", in their own words, e.g.
Radisson Blu Resort Galle: "Guests staying over 24th December will be charged an additional mandatory Christmas Gala
Dinner charge of USD 126 ... per person (Children between age 6 to 11 will be charged USD 63 ...)".

The weekly cloud pipeline reads every hotel's fine print (about 200 hotels a day, all hotels by mid-December, then
again every 7 days in Nov-Dec). `pipeline\gala_charges.py` in `D:\Research\hotel-price-weekly` reads the words into
`gala_charges.csv`: per hotel and night (24 / 25 / 31 Dec) and meal plan - compulsory / listed / compulsory with no
amount / possible / optional / included / only extra guests, the adult and child amounts, the children's ages, and
the hotel's own words. Every weekly export brings it; to refresh it between two exports:

```
cd D:\Research\hotel-price-weekly
git pull
python pipeline\gala_charges.py      # a few seconds -> work\gala_charges.csv (the service uses the newer file)
```

For a stay that covers one of those nights (`src/c2/festive.py`):
- **compulsory** charges (and "only the 3rd and 4th person" charges) are added to the true cost of the stay: the
  price label compares the price **with** them to the fair price (`price_with_festive_per_night_lkr`,
  `price_vs_your_fair_with_festive_pct`), and the budget must-have and `total_hotel_cost_lkr` use them too;
- every other kind is a sentence only ("ask the hotel"), never a number in the price;
- each hotel's answer has `price.festive_charges` (the items, the rupees added, the sentences).
US dollars are turned into rupees at Rs 333 (Central Bank of Sri Lanka, early December 2026: buying 328.6, selling
337.5; `$env:C2_USD_LKR` to change it). A child counts as 8 years old when the hotel's price depends on age.

First reading (9 Dec 2026, 2,373 hotels' fine print): 52 hotels write about Christmas / New Year charges; 37 give a
compulsory amount. Each was checked by hand against the hotel's words. With collected prices (35 hotels, weekly
export of 9 Dec, run on the laptop 9 Dec; `python experiments\festive_check.py`), for 2 nights:

| Stay | Group | Hotels | Added a night (median) | Label changed |
|---|---|---|---|---|
| Christmas (23-25 Dec) | 2 adults | 31 | Rs 19,980 (28% of the room price, up to 93%) | 7: within range -> overpriced 5, good value -> within range 2 |
| Christmas (23-25 Dec) | 2 adults + 2 children | 25 | Rs 24,975 (19%, up to 43%) | 4: within range -> overpriced 4 |
| New Year's Eve (30 Dec-1 Jan) | 2 adults | 32 | Rs 24,975 (30%, up to 67%) | 9: within range -> overpriced 8, good value -> within range 1 |
| New Year's Eve (30 Dec-1 Jan) | 2 adults + 2 children | 26 | Rs 31,635 (23%, up to 45%) | 4: within range -> overpriced 4 |

## Free cancellation: what it really costs (Gap 6)

Each hotel's `free_cancellation` answer now says **what free cancellation costs in rupees**, measured on Booking.com's
room tables (`booking_room_rates`: every rate of every room). For the same hotel, dates, guests, room and meals, the
cheapest free-cancellation rate is compared with the cheapest non-refundable rate.

What the November 2026 room tables show (`python experiments\cancellation_costs.py`; 21,741 rates, 2,179 hotels):

| | |
|---|---|
| hotels showing only free-cancellation rates / both kinds / only non-refundable | 82% / 14% / 3% |
| extra for free cancellation, same room (728 pairs, 274 hotels) | median **+11.1% (about Rs 2,200 a night)**; 25% of pairs +5.3% or less, 10% +17.6% or more |
| free cancellation costs 2% or less / is even cheaper | 17% / 11% of pairs |
| free cancellation ends | a median 2 days before check-in (a quarter: until the day itself; 1 in 10: 14+ days) |
| in the top 5 answers (322 requests, 1,567 hotels) | 78% already include it; where it costs extra, median Rs 1,110 a night (85% measured at the hotel itself) |

**Floods, landslides and storms instead of "rainy months".** The weather reason now comes from the national disaster
database (DesInventar, Disaster Management Centre): for each of the 25 districts and 12 months, in how many years of
2000-2025 floods, landslides or storms disrupted it (1,000+ people affected, anyone killed or missing, or 50+ houses
damaged) - `src\c2\reference\disaster_risk_district_month.csv`, made by `python experiments\build_disaster_risk.py`
(needs `pip install xlrd` and the two downloaded tables in `D:\Research\hotel_preprocessing\hotel_preprocessing\data\desinventar\`).
The reason counts when **half the chance is more than what free cancellation costs at that hotel**
(`settings.CANCEL_SHARE = 0.5`, an assumption: about half of the stays hit by such an event are cancelled). Example:
Kandy district in November, 9 of 26 years (35%): half = 17%, more than the usual 11% extra, so it is a reason.
Nuwara Eliya in March, 4 of 26 years (15%): half = 8%, less than 11%, so it is not. A hotel whose district is unknown
uses its town's district; without any record the rough rainy months are used.

Proof (records of 2000-2019 only, checked on 2020-2025, which includes Cyclone Ditwah, November 2025):

| | flags | catches | disrupted when flagged / not |
|---|---|---|---|
| old rough rainy months | 34.0% of district-months | 61.0% of disruptions | 37.6% / 12.4% |
| district hit in 1 year in 4 or more | 22.3% | 43.5% | 40.8% / 15.2% |

The more often a district-month was hit in 2000-2019, the more often it was hit again in 2020-2025 (never: 5.8%,
1-2 of 20 years: 14.0%, 3-4: 23.6%, 5-6: 36.4%, 7+: 49.3%) - `experiments\disaster_risk_backtest.csv`.

Money lost on 5,328 simulated trips (74 top-5 hotels with a real choice x every month of 2020-2025; % of the stay
price; `python experiments\cancellation_simulation.py`):

| hit stays that are cancelled | always cheapest | always free cancellation | old rainy months | chance x 0.5 > extra (used) |
|---|---|---|---|---|
| 25% | 5.8 | 9.7 | 6.3 | **5.1** |
| 50% | 11.6 | 9.7 | 8.1 | **7.9** |
| 75% | 17.4 | **9.7** | 9.8 | 10.6 |
| 100% | 23.2 | **9.7** | 11.5 | 13.4 |

Honest reading: the records alone ("1 year in 4") are not better than the old rainy months; the records **together
with each hotel's measured extra cost** lose the least money when half or fewer of the hit stays are cancelled. If
every hit stay is cancelled, always taking free cancellation is cheapest (23% of district-months were hit in
2020-2025, more than the usual 11% extra). In November 2025 (Ditwah, all 25 districts hit) the old rule had warned
every hotel, the "1 year in 4" rule 60% of them.

The advice (3 reasons to stay flexible: trip more than a month away, the district's flood / landslide record, dates may
change; 2 or more = pay for it):

- Only free-cancellation rates: *"On the dates we checked, every rate at this hotel came with free cancellation, so you
  should not need to pay extra for it. Free cancellation usually lasts until 2 days before check-in (about 18 Jan for
  your stay) here."*
- Both kinds, 2+ reasons: *"Pay about Rs 2,000 more a night (11%) for free cancellation (the trip is more than a month
  away, your dates may change). That is about the usual extra (measured at this hotel, 5 same-room price pairs)."*
- Both kinds, fewer reasons: *"Only one reason to keep the booking flexible (floods, landslides or storms hit Kandy
  district in December in 7 of the 26 years 2000-2025), so the non-refundable rate is fine: it saves about Rs 2,200 a
  night (11%), about the usual extra."*
- Costs 2% or less: take it. Only non-refundable rates and 2+ reasons: choose a hotel with free cancellation.
- The free days are already over for the tourist's dates: it says so ("check the rate's terms before you book").

A hotel without room tables gets its town's median (towns with 5+ hotels measured, e.g. Kandy 6.3%, Mirissa 5.6%,
Mount Lavinia 17.6%), else the country's (11.1%). Where the service looks for the room tables:
`$env:C2_ROOM_RATES` (`off` = none), else `D:\Research\hotel-price-weekly\data\cumulative\booking_room_rates.csv.gz`,
else `<C2_DATA_DIR>\data\booking_room_rates.csv`.

## Near a hospital: an emergency unit, by road (Gap 5)

"Near a hospital" (the must-have for heart and breathing problems) now means **a hospital with an emergency unit
within 20 minutes by car**, not "any hospital within 5 km in a straight line".

- **Which hospitals count.** In Sri Lanka an A&E (emergency) unit is available in all government hospitals at Base
  Hospital level and above (WHO, Sri Lanka Health System Review); smaller Divisional Hospitals may have only a small
  emergency room, clinics and primary care units none. The 891 OpenStreetMap hospitals were sorted by name (National /
  Teaching / General / Base Hospital), by the official list of government hospitals (Ministry of Justice "Full Hospital
  List", 2026, matched by town inside its district) and large private chains with a 24-hour A&E (Asiri, Nawaloka,
  Durdans, Lanka Hospitals, Hemas, ...): 118 government + 19 private hospitals with an emergency unit. Maternity,
  children's, cancer, chest, eye, dental, mental and Ayurveda hospitals do not count.
- **By road.** Driving time and road distance from every hotel to its 3 nearest emergency units (straight line) with
  the OSRM router (OpenStreetMap roads, **no traffic** - real trips are often longer); the quickest is kept.
  `python experiments\build_hospital_access.py <hospital list pdf> <hotels csv> D:\Research` writes
  `D:\Research\sl_hospitals_levels.csv` and `D:\Research\hotel_hospital_access.csv` (needs internet; `pip install pypdf`
  on Windows). A hotel not in the file (e.g. found by the live search) gets an estimate: straight-line km x 1.8
  minutes. Without the files the old 5 km rule is used.
- **What the tourist sees:** *"Near a hospital (16 min by car)"*; under "Why this hotel": *"Emergency unit: Bandarawela
  Base Hospital, about 16 min by car (13.3 km by road, no traffic)"* and, if different, the closest hospital of any kind
  *"(may have no emergency unit)"*. `nearest_hospital` in the answer has `minutes_by_car`, `km` (by road),
  `emergency_unit`, `how`; Component 3 also gets `nearest_hospital_minutes`.

What changed (2,745 hotels, 30 Nov 2026; `python experiments\hospital_access_check.py <extra without the files> <extra with them>`):

| | |
|---|---|
| hotels the old rule called "near a hospital" whose nearest hospital has **no emergency unit** | **64.7%** |
| old rule says near, new rule says not / old says not, new says near | 10.4% / 13.6% of hotels |
| minutes by car to an emergency unit: median / 90th percentile | 9.6 / 22.6 (no traffic) |
| road km / straight-line km (median) | 1.32 |
| heart-patient requests (46 towns x 3 dates), top 5 more than 20 min from an emergency unit: old rule / new rule | **16.4% / 0%** |
| towns where most hotels are more than 20 min from an emergency unit | Ahangama 92%, Nilaveli 80%, Kitulgala 69%, Bentota 65%, Beruwala 57% |

## Not on a steep hill: knee pain, elderly guests, wheelchairs (Gap 5)

A tourist with walking difficulty, an elderly traveller or a wheelchair now also gets the must-have **"not on a
steep hill"**, measured from a free height map (Copernicus GLO-30, 30 m, ESA). For every hotel:
`altitude_m` (height above sea level) and `slope_pct` (how steep the ground is within 100 m of the hotel: a flat plane
fitted to the heights; 10% = 10 m up for every 100 m across).

| slope around the hotel | answer | why this number |
|---|---|---|
| under 10% | yes: "gentle ground around the hotel (slope about 7%)" | guests mention steep hills / many steps in about 0.5 of 100 reviews |
| 10-15% | not sure: "some slope around the hotel" | 2.4 of 100 reviews |
| 15% and more | no: "on a steep hillside ... expect steps or a steep road" | 5.4-6.3 of 100 reviews |

Trusted reviews (Component 1) that say "steep" or "many steps" still turn a yes into a no. Without
`D:\Research\hotel_hills.csv` nothing changes. The card shows *"Not on a steep hill (slope 7%)"* and, under "Why this
hotel", *"Ground: gentle (slope about 7%; 1,008 m above sea level)"*; the answer has `hills` (`altitude_m`,
`slope_pct`, `steepness`). Height is information only: every hotel is below about 2,100 m, and the American Heart
Association calls places under 2,000 m low altitude.

Make the file (once; about 270 MB of height tiles are downloaded to the folder you give):
`pip install tifffile imagecodecs` then
`python experiments\build_hills.py <hotels csv> <output_clean_v5\town_centres.csv> D:\Research\dem D:\Research`.

Proof (`python experiments\hills_review_check.py <c2_trusted_reviews.csv.gz> D:\Research`, 30 Nov 2026; reviews are
read only): 134 of 10,587 trusted reviews of 301 hotels say the hotel is up a steep hill, needs a climb or has many
steps.

| | |
|---|---|
| reviews mentioning hills / steps, by slope: under 5% / 5-10% / 10-15% / 15-25% / 25%+ | 0.5 / 0.7 / 2.4 / 5.4 / 6.3 per 100 |
| the same inside the hilly towns only (Ella, Kandy, Nuwara Eliya, ...): under 10% / 15-25% / 25%+ | 2.7 / 4.6 / 6.6 per 100 |
| steep hotels vs the rest, shuffled inside each town 5,000 times | 9x more mentions, p = 0.02 |
| climb from the town centre (tested too) | does not pick the right hotels inside a town (not used) |
| knee-pain requests (46 towns x 3 dates, must-have few steps / lift), top 5 on a steep hillside: without / with the check | **13.2% / 0%** |
| their guests mentioning hills / steps | 0.64 / 0.32 per 100 reviews |
| hotels marked NOT CONFIRMED (a must-have not sure) | 15 / 108 of 684 |
| Ella: hotels left out as steep (one request) | 52 of 97 |

## The hotel finder page (React)

Open **http://localhost:8002**: it goes to the hotel finder page (`/app`).

- Paste the tourist's requirements as JSON (the same JSON Component 4 sends), or click an example and change it,
  then press **Find hotels** (or Ctrl + Enter). "What the fields mean" lists every field. A mistake in the JSON is
  shown under the box; a field the service does not accept (e.g. a date not written as YYYY-MM-DD) is shown with
  its name. The page shows the request in plain words, how many hotels were removed and why, and the best hotels.
- Each hotel shows its photos, must-haves and wishes, and a **fair-price gauge**: where the price sits against the
  fair price (good value / expected range / overpriced). A hollow diamond shows the same price against the fair
  price for most guests, when the tourist doesn't need some facilities.
- Three tabs: **Price and booking** (fair price, where the money goes, Booking.com vs Agoda vs Trip.com),
  **Why this price** (the SHAP waterfall, made when you click "Explain this price"), **Why this hotel**.
- When our data is not enough, the live Booking.com search starts by itself (untick the box to do it by hand).
- Light and dark mode follow the computer's setting. It works offline: fonts and code are in the built files.

The page is built from `ui/` (React + Vite) into `src/ui/app/`. The Python service serves the built files, so
**running it needs no Node.js**. To change the page, install Node.js 18 or newer once, then:

```
cd ui
npm install
npm run dev        # live-reloading page on http://localhost:5173 (uvicorn must run on port 8002)
npm run build      # writes the finished page to src\ui\app
```

## Where the fair price goes, and why it is this number (SHAP)

The same two ideas as `personal_fair_price.ipynb` (sections 4 and 5), now in every answer:

**1. Where the fair price goes (`price.breakdown`).** For each hotel, about how many rupees and what % of the fair
price is for the **pool, bar, breakfast and beachfront**, and what is left for everything else (the room, the town,
the hotel's class, the dates). It is the what-if: switch the facility off, ask the model again. Each part says what
we do with it: *you don't need it* (taken off your fair price), *reviews say it is not there* (taken off), *you
may use it* (stays), *too small to be sure* (under Rs 1,000 or 5%: not shown) or *the hotel doesn't have it*.
The parts add up to the fair price. Only these 4 facilities are priced: the notebook tested all 14, and for the
other 10 (spa, gym, air conditioning, airport shuttle, ...) the model can't tell their cost apart from the type
of hotel. Checked again with the November model (same test): pool, bar, breakfast and beachfront still pass
easily (they add money at 98-100% of the prices). Air conditioning (80%) and restaurant (95%) now pass too, but
they are not priced until `personal_fair_price.ipynb` is run on the November data.

**2. Why the fair price is this number (`GET /hotels/{hotel_id}/price-explanation`).** Exact SHAP in rupees over 11
groups (town, hotel class and reviews, room, pool, bar, beach, breakfast and meals, other facilities, your dates,
your group, booking terms): it starts from the average of 20 typical prices, and each group adds or takes away
rupees until it reaches the fair price exactly. Each answer has `price.explanation.url` (with `row_id`, `check_in`,
`nights`). It takes about 5-20 seconds, so it is made only when the tourist clicks **"Why this fair price?"**, and
then kept in memory. Two checks come with every answer: the parts add up to the fair price, and they are the same
as the textbook Shapley formula. Without the `shap` package the service uses the textbook formula (same numbers).

**The model that never saw the hotel.** A fair price must come from a model that had not seen the hotel. The
final model never saw the test hotels and the live hotels, so it explains those. But it learned the training
hotels (its price for them is close to the real price), so for those we use the cross-validation model that made
their fair price. The training notebook did not save these 3 models, so `src/c2/unseen_models.py` makes them
again exactly (same rows, same hotel groups, same settings). The check: November gives the same 22,562 fair prices
of the 1,660 training hotels to 0.000000% (September: 10,359 fair prices, 843 hotels). The same model also moves
the fair price to the tourist's dates.

```
python -m src.c2.unseen_models          # once, 3-10 minutes -> models_v5_lgbm\booking_v5_lgbm_cv_models.joblib
python -m src.c2.unseen_models --version september      # -> models\booking_cv_models.joblib  (never commit these)
```

Without that file, SHAP is shown only for test hotels and live hotels (the page says why for the others).

## Live Booking.com search and hotel photos

Most requests are answered from the CSV files. A **live search** runs only when the CSV data is not enough:
- fewer hotels than asked for (top_k) meet every must-have, or
- the town is not in our data, or our hotels are more than 10 km away (for example Tangalle or Hikkaduwa).

It opens **one** Booking.com search for the tourist's town, dates and group. The budget and must-haves become
Booking.com's own filters (pool, air conditioning, beachfront, breakfast, wheelchair access and so on), and only
hotels are shown. Then it reads the hotel pages of **at most 4 hotels that are not already in the CSV files**. The
reading rules are copied from the team scraper, and the conversion rules are copied from preprocessing.ipynb.
After that:
- **Saved:** the new hotels go into `output_clean_v5\live\*.csv` (September data: `output_clean\live\`) next to
  the research files (same columns; November hotels also get their own town, district and province).
  The next request gets them from the CSV, not from the web.
  - `hotels_booking_live.csv`: facts and facilities
  - `hotel_words_facilities_live.csv`: the full facility list
  - `prices_live.csv`: price for those dates, fair price and where to book
  - `hotel_photos.csv`: photos of every hotel (photos saved with the September data are used too)
  - `live_search_log.csv`: what was searched (no request details)
- **Fair price:** the price model gives the fair price. The new hotel was not in its training data.
- **Three sites (September data only):** Booking.com is live. Agoda and Trip.com are compared when the same hotel
  is in our September data (same name-matching rule as preprocessing). The November data is Booking.com only. Their price is moved to the tourist's dates with the price
  model and marked "estimate". Agoda and Trip.com are never scraped live.
- **Photos:** each recommended hotel shows its photos. They come from `hotel_photos.csv`, or are read once from
  the hotel's Booking.com page and saved.
- **Human check:** if Booking.com shows an "are you a robot?" check, the search stops and says so. It never
  tries to answer it.
- **Original files:** the research files are never changed, so the model results stay reproducible.

One-time setup on the laptop:

```
pip install -r requirements.txt
python -m playwright install chromium
```

| Setting | What it does |
|---|---|
| `$env:C2_LIVE="0"` | switch live search off (no internet at the venue) |
| `$env:C2_LIVE_SHOW_BROWSER="1"` | open a visible browser window, to watch it work |
| `LIVE_MAX_NEW_HOTELS` in settings.py | hotel pages per search (4, each about 5–10 s) |

On the hotel finder page, the "Search Booking.com live when our data is not enough" box turns it on or off. From
the terminal, use `python recommend.py my_request.json --live`. Component 4 can call `POST /recommendations/live`
(with the same request JSON) when `live_search.needed` is true in an answer.

## Files

```
src/main.py              the API
src/c2/settings.py       paths, rules and weights (change numbers here)
src/c2/data.py           loads the data once (about 3 seconds)
src/c2/c1_client.py      Component 1: its export file (default) / its service / made-up; guests' opinion (c1_quality)
src/c2/features.py       Gap 2 + 5: yes / no / not sure for each feature
src/c2/pricing.py        rooms, dates, fair price, what-if, links, free-cancellation advice
src/c2/ranker.py         the join: must-haves, score, explanation, where the fair price goes
src/c2/margins.py        Good deal / Looks high limits per town (price_margins.csv; else the fixed 30% rule)
src/c2/cancellation.py   what free cancellation costs at each hotel (Booking.com room tables)
src/c2/disaster_risk.py  floods / landslides / storms by district and month (reference/disaster_risk_district_month.csv)
src/c2/hospitals.py      the nearest hospital with an emergency unit, by road (hotel_hospital_access.csv)
src/c2/hills.py          not on a steep hill: slope and height around each hotel (hotel_hills.csv)
src/c2/registration.py   the SLTDA register answer for each hotel (hotel_sltda_match_<date>.csv)
src/c2/explain.py        SHAP: why the fair price is this number (exact, 11 groups, in rupees)
src/c2/events.py         the event of a date as the weekly model learned it (event_calendar.csv of the export)
src/c2/festive.py        compulsory Christmas / New Year charges from the hotels' fine print (gala_charges.csv)
src/c2/unseen_models.py  makes the 3 cross-validation models again (the models that never saw each hotel; the weekly
                         exports bring their own 5)
src/c2/output.py         contract answer + Output 2 for Component 3
src/c2/live/             live Booking.com search: booking_pages.py (scraper's page readers), prep_rules.py
                         (preprocessing rules), to_rows.py (one hotel -> CSV rows), search.py (the flow);
                         reviews.py (asks Component 1 to collect the reviews of recommended hotels it has not checked)
src/ui/app/              the built hotel finder page (made from ui/ by npm run build)
ui/src/                  the page's React code: App.jsx (searches, live search), components/Composer.jsx (the
                         request JSON box), examples.js (example requests + what the fields mean),
                         RequestSummary.jsx (the request in plain words), TownResults.jsx, HotelCard.jsx,
                         PriceGauge.jsx (fair-price gauge), MoneySplit.jsx (where the fair price goes), PriceWhy.jsx
                         (SHAP), styles.css (theme)
recommend.py             command-line demo (a request JSON file)
notebooks/               the price model's evidence for the panel: COPIES of the preprocessing, statistics, training
                         and price notebooks with their saved results (the originals run in D:\Research\
                         hotel_preprocessing\hotel_preprocessing\notebooks), and weekly_model_evidence.ipynb (the
                         weekly model: next week's prices, new vs old, vs the frozen November model). Start with
                         notebooks/README.md
evidence/                the small result files behind those numbers (model comparisons, model info, the weekly logs
                         of 9 Dec 2026); no model files, no scraped data
experiments/             must_break_check.py (must-have proof), compare_versions.py (a new price model's answers vs
                         the old one's), festive_check.py (what the Christmas / New Year charges change),
                         registration_check.py (SLTDA before / after),
                         cancellation_costs.py, build_disaster_risk.py, cancellation_simulation.py (Gap 6),
                         build_hospital_access.py, hospital_access_check.py, build_hills.py, hills_review_check.py
                         (Gap 5), test_requests.jsonl (the 46 test requests both proofs use) and example_request.json
tests/                   run with pytest; uses a tiny made-up dataset, so it also runs in GitHub CI
```

## Must-have proof, first version (`python experiments\must_break_check.py`)

The test requests with must-haves where the town is in our data (`experiments\test_requests.jsonl`: 46 requests as
JSON; their `about` field is the tourist's own words, for reading only). For each one we looked at the top 5 hotels
and counted how many break at least one must-have:

| Method | First version (Oct, 32 requests) | 3 Dec, no C1 (34) | 3 Dec, C1 of 28 Nov (34) | 3 Dec, **C1 of 3 Dec** (34) |
|---|---|---|---|---|
| A. hotels in the town sorted by rating (like "top rated") | 82 of 155 (52.9%) | 91 of 170 (53.5%) | 91 of 170 (53.5%) | 91 of 170 (53.5%) |
| B. A + price filter | 17 of 144 (11.8%) | 19 of 156 (12.2%) | 19 of 156 (12.2%) | 19 of 156 (12.2%) |
| C. this system | 0 of 142 (0%) | 0 of 154 (0%) | 0 of 155 (0%) | 0 of 156 (0%) |
| C: a must-have "not sure" | | 3.9% | 3.9% | 3.8% |

The three 3 Dec columns use the same data (November data, hospitals with an emergency unit by road, hills from the
height map, the 3 Dec review rules); only Component 1's data changes. With more C1 reviews, C finds one or two more
hotels that meet every must-have (154 -> 156) and leaves slightly fewer must-haves "not sure".

## Honest limits

- Component 1 has trusted reviews for 1,958 of 2,238 hotels (87.5%; at least 10 for 1,425); the others use the
  Booking.com rating and the listing only. Review sentences are read with simple English word rules (other languages
  are skipped); the rules were checked by reading samples of the changed answers, not by a full hand-check.
- Christmas / New Year charges are read from the hotels' own words with rules (checked by hand on all 52 hotels of
  9 Dec 2026); a hotel that writes its charge in a new way may be missed or read as "ask the hotel". Hotels whose
  fine print has not been read yet (about 1,200 on 9 Dec, all by mid-December) have no answer. "Listed" amounts
  (not said to be compulsory) are not added to the price.
- November data: the prices are a snapshot (Nov 2026). Each hotel has prices for only some of the 8 dates, so the
  price for the tourist's dates is an estimate. The weekly data is as new as the last `git pull` + `c2_export.py`,
  but still collected prices, not the price at search time (the live search checks Booking.com at search time).
- Weekly data (export of 8 Dec 2026, 3,220 hotels with prices, 1,085 of them first seen after November): 1,196
  have no Component 1 reviews yet (the listing and the Booking.com rating only), and 643 have no road time to a
  hospital and no hill measure until experiments\build_hospital_access.py and build_hills.py are run for them
  (straight-line hospital distance until then; their hills are "not sure").
- We have hotels for 46 towns only. For other towns we search 10-25 km around the town, or say there are no hotels.
- The November data is Booking.com only, so "where to book" compares sites only with the September data.
- The SLTDA answer comes from matching names and places, not from the hotel: "not found" is never "illegal", and
  a valid licence can lapse after the register was downloaded. The answer says which, and asks the tourist to check
  the registration number with the hotel.
- Hospital access: driving times are OSRM estimates with no traffic (real trips are often longer); which hospitals
  have an emergency unit comes from their names, an official list and large private chains, not from each hospital;
  25 official Base Hospitals and above have no point with their town's name on OpenStreetMap (some are there under
  another name). The nearest hospital may not treat every condition. We say "near a hospital", never "safe". This is
  not medical advice.
- Hills: the height map is a 30 m surface model (trees and buildings included), so the slope is about the ground
  around the hotel, not the hotel's own steps or driveway; a hotel's pin on Booking.com can be off by tens of metres.
  In hilly towns few hotels are on gentle ground, so more answers are NOT CONFIRMED (Ella: 1 confirmed hotel). Hotels
  found by the live search have no slope yet ("not sure").
- The price model's typical error is about 27% (September model: 26%), so a price is called "Potentially
  Overpriced" only when it is among the dearest 1 in 10 for its town compared with the fair price (Kandy: 78% or
  more above). The limits come from the weekly cloud model, which is retrained every Sunday from the same LightGBM
  recipe; this service's fair prices come from the laptop LightGBM model, so the limits are close but not exact.
- The money for each facility and the SHAP parts are the model's estimates, not the hotel's bill, so we say
  "about" and round to Rs 100. SHAP explains one room; a stay priced as several rooms is the sum of the rooms.
- Free cancellation: the flood / landslide records are per district and month (not per hotel, not the forecast for
  the stay); "half of the hit stays are cancelled" is an assumption. The cost of free cancellation comes from one
  laptop run of room tables (21-23 Nov 2026, a few dates per hotel). The weekly cloud run reads room prices only
  since its US-layout fix (30 Nov 2026; 100 new hotels each Sunday); `read_rates` puts those rows on the same
  "taxes included" basis (stay price x the fees the page leaves out).