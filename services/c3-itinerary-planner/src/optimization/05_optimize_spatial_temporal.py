"""Run the validated spatial-temporal optimizer for Component 4 requests."""

from pathlib import Path
import json
import sys

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
from src.optimization.spatial_temporal import optimize_spatial_temporal

INPUT_FILE = PROJECT_ROOT / "Data" / "input" / "c2_c3_input.json"
POI_FILE = PROJECT_ROOT / "Data" / "processed" / "poi_preference_scores.csv"
MASTER_FILE = PROJECT_ROOT / "Data" / "processed" / "destination_master_road_access.csv"
MEDICAL_FILE = PROJECT_ROOT / "Data" / "processed" / "poi_medical_access.csv"
OUTPUT_FILE = PROJECT_ROOT / "Data" / "processed" / "optimized_itinerary.csv"

with INPUT_FILE.open(encoding="utf-8") as file:
    input_data = json.load(file)

pois = pd.read_csv(POI_FILE)
if MASTER_FILE.exists():
    master = pd.read_csv(MASTER_FILE, usecols=lambda column: column in {"poi_id", "opening_hours"})
    if "opening_hours" in master.columns:
        master = master.drop_duplicates("poi_id", keep="first")
        pois = pois.drop(columns=["opening_hours"], errors="ignore").merge(
            master[["poi_id", "opening_hours"]], on="poi_id", how="left"
        )
medical = pd.read_csv(MEDICAL_FILE) if MEDICAL_FILE.exists() else None
itinerary, summary = optimize_spatial_temporal(
    input_data,
    pois,
    medical_frame=medical,
    independent_days=(input_data.get("trip") or {}).get("independent_days", False),
    solve_seconds=(input_data.get("trip") or {}).get("optimizer_solve_seconds", 10),
)
OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
itinerary.to_csv(OUTPUT_FILE, index=False)

print("SPATIAL-TEMPORAL OPTIMIZATION: SUCCESS")
print(json.dumps(summary, ensure_ascii=False, indent=2))
print(f"Output: {OUTPUT_FILE}")
