# Evidence files of the price model

Small result files, copied here so the numbers in `../notebooks/` can be checked. Nothing here is used by the running
service. The model files (`.joblib`), the big prediction tables and the scraped Booking.com data are **not** copied
(they stay in `D:\Research`; the team repository does not keep model files).

| Folder | Copied from | What is in it |
|---|---|---|
| `september/` | `D:\Research\hotel_preprocessing\hotel_preprocessing\models\` | the September models (Booking.com; all 3 websites): every model compared (`*_model_comparison.csv`) and the chosen model's settings, inputs and test result (`*_best_model_info.json`) |
| `november/` | `...\models_v5\`, `...\models_v5_lgbm\`, `...\data\` | the November models: gradient boosting and LightGBM comparisons and info; `evidence_all_models.csv` (September, November gradient boosting, LightGBM side by side); `evidence_same_test_hotels.csv` (the two November models on the same test hotels); `model_comparison_cloud_2026-11-23.csv` (CatBoost, XGBoost, neural networks and blends, tested in a cloud workspace on the same data and hotel split; the laptop runs in the notebooks are the numbers to quote) |
| `weekly/2026-12-09/` | `D:\Research\hotel-price-weekly\results\`, `...\models\*\info.json`, and Component 2's export of 9 Dec (`output_clean_weekly\2026-12-09\export_info.json`, `models_weekly\2026-12-09\`) | the weekly model as it was on 9 Dec 2026: the Sunday logs, the checks in detail and row by row, every model's info, the "Good deal / Looks high" limits. Read by `../notebooks/5_weekly_model/weekly_model_evidence.ipynb` |

The weekly folder is a **snapshot**: the weekly repository changes every Sunday. For a newer snapshot, make a new
folder `weekly/<day>/` with the same layout and keep this one as it is.
