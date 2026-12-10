# Component 1: Trust-Aware Review Analysis & Aspect Sentiment Engine

**Project ID:** J26-DS-345  
**Owner:** DISSANAYAKE L.G.D.P.M. – IT23252554  
**Supervisors:** Prof. Samantha Thelijjagoda, Dr. Junius Anjana  
**Port:** `8001`

---

## 1. Overview
Component 1 is the foundational data and intelligence engine for the Sri Lankan Hotel Recommendation System. It continuously transforms multi-source customer reviews into trust-weighted, time-decayed aspect ratings (Food, Staff, Room, Cleanliness, Location, WiFi) and grounded factual snippets for downstream RAG assistance.

> 🎓 **Complete Academic Defense Guide (A to Z):** For an all-in-one plain English explanation of Component 1 prepared for your supervisor and examination panel, see **[COMPONENT_1_COMPLETE_EXPLANATION_A_TO_Z.md](file:///d:/RESEARCH%20PROJECT/J26-DS-345/services/c1-review-engine/COMPONENT_1_COMPLETE_EXPLANATION_A_TO_Z.md)**.  
> 📖 **Operational & Terminal Manual:** For a file-by-file terminal command reference and troubleshooting, see [COMPONENT_1_OPERATIONAL_GUIDE.md](file:///d:/RESEARCH%20PROJECT/J26-DS-345/services/c1-review-engine/COMPONENT_1_OPERATIONAL_GUIDE.md).

## 2. Directory Layout
```
services/c1-review-engine/
├── src/
│   ├── 01_data_preparation/      # Ground truth, 50 hard challenges & Kappa study
│   ├── 02_trust_classification/  # ASD metrics, LightGBM/XGBoost & feature ablation
│   ├── 03_aspect_sentiment/      # DeBERTa-v3 ABSA & 4-way benchmark comparison
│   ├── 04_aggregation_alerts/    # 39k bulk enrichment & weak aspect alert engine
│   ├── 05_scientific_evaluation/ # Half-life sensitivity, backtesting & ranking ablation
│   ├── models/                   # Runtime engines (ASD, Trust, ABSA, Alert, Aggregator)
│   ├── __init__.py               # Central dynamic loader & module exports
│   ├── config.py                 # File paths, thresholds & hyperparameters
│   └── main.py                   # FastAPI microservice endpoint (Port 8001)
├── tests/                        # 36 Automated pytest / contract tests (100% passing)
├── data/                         # Processed research datasets & precomputed profiles
├── notebooks/                    # Research notebooks & Colab GPU fine-tuning
├── Dockerfile                    # Container configuration
```

## 3. Running the Service Locally

### Install Dependencies
```powershell
pip install -r requirements.txt
```

### Run Automated Unit Tests
```powershell
python run_test.py --unit-tests
# or
pytest
```

### Start the Microservice API
```powershell
uvicorn src.main:app --reload --port 8001
```
- Health Check: `http://localhost:8001/health`
- Aspect Scores API: `http://localhost:8001/hotels/{hotel_id}/aspect-scores`

## 4. Contract Conformance
Conforms 100% to `contracts/c1_aspect_scores.json`:
- `hotel_id`: String
- `aspect_scores`: Normalized 0.0 to 5.0 for 6 core aspects
- `overall_trust_score`: 0.0 to 10.0
- `time_decay_rating`: 1.0 to 5.0
- `verified_aspect_facts`: List of factual sentences for Component 4
- `last_updated`: ISO Timestamp

## 5. Outputs for Component 2 (added 2026-11-28)
Component 2 (hotel ranking + fair price) uses the **Booking.com hotel id** (e.g. `orchard-house-galle`, the last part of
the hotel's Booking.com URL). This export only passes on the stage 04 results by that id. It does not change any
trust, aspect or time-decay calculation.
```powershell
# after stage 04 (04_batch_precompute_profiles.py)
python src/04_aggregation_alerts/05_export_c2_inputs.py --c2-hotels "<Component 2 hotels_booking.csv>"
```
- `data/c2_hotels.json`: `{booking_hotel_id: record}` = the contract fields + `c1_hotel_id`, `quality_rating`
  (= `time_decay_rating`), review counts
- `data/processed/c2_trusted_reviews.csv.gz`: every **trusted** review (`is_suspicious = 0`) with text, date
  (YYYY-MM-DD), `trust_score` (gzip CSV, `pandas.read_csv` opens it directly; not in git)
- `data/processed/c2_export_report.json`: counts and how many of Component 2's hotels are covered
- API: `GET /c2/hotels`, `GET /c2/hotels/{booking_hotel_id}`, `GET /c2/hotels/{booking_hotel_id}/trusted-reviews`
- More of Component 2's hotels: `scraper/add_c2_hotels.py` adds them to `hotels_seed.csv` (backup first), then run the
  usual review extraction, stage 04 and this export.

## 6. Review-reading fixes (added 2026-12-01)
Only how the scrapers **read** the review pages, and the score scale, were fixed. Trust scoring, fake-review
detection, ABSA, time decay and the outputs work exactly as before.

| Problem in the data of 28 Nov | Cause | Fix |
|---|---|---|
| Every Booking.com review had `rating_score` 8.0 | The page shows "Scored 10"; the number search in the card reader never matched (it looked for a backslash), so the fallback 8.0 was saved | `scraper/src/processing/review_fields.py` `parse_booking_score` reads the number (checked on live pages: 10, 9, 8, 7, 6, 4, 1 ...) |
| Every Booking.com reviewer had `author_country` "Unknown" | Same backslash problem: name and country were never split | `split_booking_avatar` reads the country; the reviewer key stays the whole box text, so review ids and author ids do not change |
| 99.5% of Google Maps reviews had 5.0 and 97% had no date | Hotel reviews show "4/5" and "4 months ago on Google" (no star icon, other date place) | Google reader also reads `span.fzvQIb` and `span.xRkPPb` |
| A Booking.com review of 5/10 or less would count as out of 5 (5/10 -> 10/10) | Scale guessed from the value | `trust_engine.review_score_on_10`: Booking.com 1-10, Google Maps / TripAdvisor 1-5; unknown site = old guess |
| 565 long German, Dutch, Russian ... reviews passed the English check | Any 3 common words ("in", "we", "hotel") were enough; Cyrillic words were not counted | `language_filter.is_english_heuristic`: 15+ word reviews need 12% common English words over all words (0 English reviews dropped in the 28 Nov data) |
| Without the `langdetect` package, 228 English reviews with few common words ("Moldy ceilings, broken floorboards, cobwebs ...") are dropped as not English, so the result depends on the computer (the 28 Nov data was made with it) | `langdetect` was not in `requirements.txt` | Added to `requirements.txt` |
| Running the extraction again added the same reviews again (14,318 repeated rows in `reviews_raw_booking.csv`; the export removed them) | The saved file keeps the anonymised author id, the check used the plain name | The check uses the anonymised id, and also hotel + date + title + text |

With the 28 Nov scores (all 8.0) the scale fix changes nothing yet. The English fix removes 565 reviews (515 trusted)
the next time the export and stage 04 are run: 241 of 1,012 hotels lose some reviews, 9 fall below 10 trusted reviews.

**Real scores for the reviews already collected** (Booking.com shows each hotel's newer reviews only, so some old
ones cannot be found any more; in a test on 3 hotels 53 of 85 were found):
```powershell
cd scraper
python scraper_main.py --phase extraction --platform booking --refresh-scores --max-reviews 50
python scraper_main.py --phase export
cd ..
python src/04_aggregation_alerts/04_batch_precompute_profiles.py
python src/04_aggregation_alerts/05_export_c2_inputs.py --c2-hotels "<Component 2 hotels_booking.csv>"
```
`--refresh-scores` collects nothing new: it writes the real score and country of reviews already collected to
`data/raw/reviews_booking_score_fixes.csv` (the collected file is not changed) and the export step uses them. It can
be stopped and run again (hotels already done are skipped). Reviews collected from now on get their real values
directly. TripAdvisor (425 reviews, all 5.0, no dates) was not checked.

### Random sample of 50 reviews per hotel (`--random-sample`, added 2026-12-01)
The first collection took each hotel's first reviews in Booking.com's "Most relevant" order (mostly recent ones).
`--random-sample` takes a random sample instead, for every hotel in `hotels_seed.csv`:
1. In the hotel's reviews list, the language box is set to English and the order to "Newest first", so the pages run
   from today back about 3 years (Cinnamon Grand: 136 pages of 10, December 2026 back to December 2023).
2. A hotel with 5 pages or fewer gives all its reviews. Otherwise 5 pages are picked at random over the whole list
   (the same hotel always gets the same pages, so the sample can be repeated) and opened with the page buttons.
3. Reviews with no written text (only a score word such as "Exceptional") are not taken; Component 1 drops them
   anyway. If the 5 pages give fewer than 50 written reviews, up to 5 more random pages are read.
4. The sample goes to `data/raw/reviews_raw_booking_random.csv`. `--phase export` uses a hotel's random sample
   **instead of** its older Booking.com reviews; hotels not sampled yet keep their older ones (so a half-finished run
   is fine). A sampled hotel with no written English reviews now gets no Booking.com reviews (not its older ones), so
   every sampled hotel is treated the same way. `reviews_raw_booking.csv` itself is not changed.

Booking.com sometimes lists only reviews with text (Cinnamon Grand: 75 pages instead of 136); the sample works the
same way with both. Live test (1 Dec): Cinnamon Grand 50 reviews from pages spread over 3 years (about 70-100 s),
The Covanro 18 (all its written English reviews), Lake Entrance 10. A stopped run continues where it stopped.

```powershell
cd scraper
python scraper_main.py --phase extraction --platform booking --random-sample --max-reviews 50
python scraper_main.py --phase export
cd ..
python src/04_aggregation_alerts/04_batch_precompute_profiles.py
python src/04_aggregation_alerts/05_export_c2_inputs.py --c2-hotels "<Component 2 hotels_booking.csv>"
```

Not changed, for the C1 owner to decide: the trained LightGBM trust classifier compares a review score with the
hotel rating without the 1-5 / 1-10 scale (`ml_trust_classifier.py`, `rating_disp`); fixing that means retraining it.

## 7. Live update of one hotel for Component 2 (added 2026-12-09)
When Component 2 recommends a hotel that Component 1 has no reviews for yet, Component 1 collects and checks that
hotel's reviews **now**, instead of waiting for the next full run. Component 1's concept does not change: the live
update runs the **same** code as the full run (scraper, normalizer, trust engine, ABSA, aggregator, C2 export), only
for one hotel. Tested: a hotel added live gets exactly the same rows, trust scores, profile and `c2_hotels.json`
record as a full run of all the stages (`tests/test_live_update.py`).

```powershell
# one hotel (Component 2 starts this by itself, in the background)
python live_update.py --booking-id <Booking.com id> --c2-hotels "<Component 2 hotels_booking.csv>"
# Component 2's new hotels -> hotels_seed.csv, without reviews yet (= scraper/add_c2_hotels.py --append)
python live_update.py --add-hotels --c2-hotels "<Component 2 hotels_booking.csv>"
```

| Step | File | What it does for the one hotel |
|---|---|---|
| 1 | `scraper/live_hotel.py` | adds the hotel to `hotels_seed.csv` if needed (a backup `hotels_seed_backup_live_<day>.csv` once a day); random sample of 50 English reviews with the Booking.com scraper (`only_urls`); unifies them with `normalizer.unify_review_row` (the export's own function) and **appends** the new ones to `research_dataset_unified.csv` |
| 2 | `src/04_aggregation_alerts/06_live_hotel_update.py` | stage 04 (`enrich_reviews`, `precompute_hotel_profiles`) and stage 05 (`hotel_export`) for the hotel: appends its new reviews to `reviews_enriched.csv` and its new trusted reviews to `c2_trusted_reviews.csv.gz`; adds or replaces its entry in `hotel_aspect_profiles.json` / `.csv` and `c2_hotels.json` (written to a temporary file first, then put in place in one step) |

- Nothing is removed or rewritten: the next full run makes all these files again from the raw files, which now
  include the hotel. `reviews_by_hotel.json` is only made by the full run.
- Only one live update runs at a time (`data/processed/live/live_update.lock`). Every job is listed in
  `data/processed/live/live_updates.csv`; the programs' output is in `data/processed/live/live_update_<day>.log`.
- Do not run the full scraper at the same time (both write `data/checkpoints/scraper_state.json`).
- `--no-scrape`: only reviews already in the raw files (e.g. collected by the full scraper, not exported yet).
- Results: `added` / `updated` / `unchanged`; `no_english_reviews` (Booking.com shows no written English reviews);
  `not_collected` (the page did not load); `blocked` (Booking.com showed its bot page); `busy` (another live update).
- Two small changes to existing files, behaviour unchanged: the per-review body of `normalize_and_export_dataset()`
  became `unify_review_row()` and the per-hotel body of `C2InputsExporter.build()` became `hotel_export()` (both
  checked to give byte-identical outputs); `booking_extractor.extract_all()` got `only_urls`.
- Fix (9 Dec): Booking.com's "403 Access Forbidden - You have been detected as a robot" page was taken as
  "0 reviews" and the hotel was marked done for good. It is now treated like a CAPTCHA (the run stops, the hotel is
  not marked).
- A hotel on the random-sample done-list whose sample saved **no** review is sampled again by the live update
  (`only_urls` hotels are sampled even if they are on the done-list). On 9 Dec, 396 of the 3,022 sampled hotels had
  no saved review; 131 of them have 50 or more Booking.com reviews (e.g. 1,266), so most of these were probably not
  read (a bot page or a page that did not open), not "no English reviews".
