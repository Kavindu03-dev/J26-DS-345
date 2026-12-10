# Notebooks: the evidence for Component 2's price model

These are **copies** of the notebooks, with their saved results (every table and chart), so they can be read here,
on GitHub or in VS Code, **without running anything**. The originals, which run, stay in
`D:\Research\hotel_preprocessing\hotel_preprocessing\notebooks\`: they read the data and the model files with paths
such as `../data/` and `../models_v5_lgbm/`, which exist only there (the scraped Booking.com data and the model files
are not in this repository). Only `5_weekly_model/` runs from this repository (it reads `../../evidence/`).

## The order to show them

| # | Notebook | The question it answers | Result |
|---|---|---|---|
| 1 | `1_data/preprocessing.ipynb` | How were the September prices (Booking.com, Agoda, Trip.com; 15 towns) cleaned? | the clean tables of `output_clean/` |
| 2 | `1_data/statistical_analysis.ipynb` | What drives Sri Lankan hotel prices? 7 questions with tests (stars, town, facts, other websites, event dates) | a summary table for the viva at the end |
| 3 | `2_price_models/model_training_booking.ipynb` | Which model predicts a Booking.com price best (September)? 5 models, cross-validation by hotel, one final test | gradient boosting, test **26.1%** typical error, R² 0.75 |
| 4 | `2_price_models/model_training_allsites.ipynb` | The same with all three websites | gradient boosting, test 28.4%, R² 0.70 |
| 5 | `1_data/preprocessing_v5_nationwide.ipynb` | How was the November nationwide run (46 towns, 2,238 hotels) cleaned? | the clean tables of `output_clean_v5/` (the weekly pipeline uses the same rules) |
| 6 | `2_price_models/model_training_booking_v5.ipynb` | The September method on the nationwide data | gradient boosting, test 29.9%, R² 0.67 |
| 7 | `2_price_models/model_training_booking_v5_lightgbm.ipynb` | Is LightGBM better? 6 models, the same steps, tuning on training hotels only | **LightGBM, test 27.1%** (95% range 24.7-30.0%), 54.5% within ±30%, R² 0.71: **the thesis model** |
| 8 | `2_price_models/compare_v5_vs_september.ipynb` | Did the nationwide data make the model better? Both saved models price **the same** test rows (the fair way: the two training notebooks used different test hotels) | the September vs November model on hotels neither has seen |
| 9 | `3_using_the_model/personal_fair_price.ipynb` | What is the fair price for **this** tourist (facilities they don't need)? | the personal fair price, and the user study design (section 7) |
| 10 | `3_using_the_model/what_if_explanations.ipynb` | How much of a price is for one facility? | "Rs X is for the pool" (pool, bar, breakfast, beachfront) |
| 11 | `3_using_the_model/where_to_book.ipynb` | Which website is cheapest for the same deal? | where-to-book advice (September, 3 sites) |
| 12 | `4_registration/sltda_matching.ipynb` | Is the hotel registered with SLTDA? | hotel to register matching |
| 13 | `5_weekly_model/weekly_model_evidence.ipynb` | Daily prices, a new model every Sunday: is it good on **next week's** prices? | see below |

## The numbers at a glance

| Model | Data | Training hotels | Test: typical error | Within ±30% | R² |
|---|---|---|---|---|---|
| September gradient boosting (Booking.com) | 15 towns, Sept 2026 | 843 | 26.1% | 55.9% | 0.75 |
| September gradient boosting (3 websites) | 15 towns, Sept 2026 | 1,712 | 28.4% | 52.1% | 0.70 |
| November gradient boosting | 46 towns, 20-23 Nov 2026 | 1,660 | 29.9% | 50.1% | 0.67 |
| **November LightGBM (thesis model, frozen)** | 46 towns, 20-23 Nov 2026 | 1,660 | **27.1%** | 54.5% | 0.71 |
| Weekly LightGBM (in Component 2 since 9 Dec) | every day, 20 Nov - 6 Dec 2026 | 2,553 | 25.3% * | 57.4% | 0.76 |

Typical error = the middle error: half of the predicted prices are closer to the real price than this.
The September and November rows are tested on **different** test hotels (15 towns vs 46 towns); notebook 8 compares
them on the same hotels. \* The weekly model is tested on the prices of unseen hotels collected 30 Nov - 6 Dec.
**Quote the frozen November model (27.1%) in the thesis**: the weekly numbers change every Sunday.

## The weekly model (notebook 13)

The prices are collected every day in the cloud (GitHub Actions, the repository `hotel-price-weekly`), and every
Sunday a new LightGBM model with the same settings as notebook 7 is trained on all prices so far. Notebook 13 does not
train anything: it reads the saved results in `../evidence/weekly/2026-12-09/` and shows:

- **Next week's prices** (the model in use, on prices collected after it was made), 6 Dec check: unseen hotels
  **27.3%** typical error, known hotels **10.4%**.
- **The Sunday choice:** the new model was better than the old one on the same prices every week (kept 3 of 3;
  6 Dec: 25.3% vs 27.3%).
- **Retrained vs frozen November model** on the same new prices (6 Dec): unseen hotels 27.3% vs 28.4%, known hotels
  10.4% vs 15.8%.
- Predicted vs real prices, the error by province, lead time, guests and event, the model Component 2 uses now, and
  the "Good deal / Looks high" limits per town.

**To show the newest weeks** (e.g. before the viva): `git pull` in `D:\Research\hotel-price-weekly`, copy its
`results\` and `models\*\info.json` into a new folder `evidence\weekly\<day>\` (the same layout as `2026-12-09\`),
set `EVIDENCE` in the notebook's settings cell to that folder, run all cells and save. Keep the old folder as it is.
To run it: `pip install pandas matplotlib notebook` (or open it in VS Code).

## Other evidence

- `../evidence/`: the small result files behind these numbers (model comparisons, model info, weekly logs).
- `../experiments/`: the checks of Component 2's research gaps (must-haves, free cancellation, hospitals, hills,
  SLTDA register, Christmas and New Year charges), each with its result CSV.
