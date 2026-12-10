"""
Gap 5 proof: what changes when "near a hospital" means a hospital WITH AN EMERGENCY UNIT within 20 minutes by car,
instead of any hospital within 5 km in a straight line.

Part 1 - every hotel with a measured road time (hotel_hospital_access.csv): how often the old rule's "nearest
         hospital" has no emergency unit, how the two rules disagree, and the towns farthest from emergency care.
Part 2 - heart-patient requests (must-have "near a hospital"): every data town x 3 dates, 2 adults; the top 5 with the
         old rule vs the new rule, checked with the measured road times.

    python experiments/hospital_access_check.py <extra folder WITHOUT the access files> <extra folder WITH them>
    -> experiments/hospital_access_check.csv
(on the laptop: make a copy of D:\\Research without sl_hospitals_levels.csv / hotel_hospital_access.csv for the old rule)
"""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("C2_LIVE", "0")
os.environ.setdefault("C1_MODE", "dummy")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from src.c2 import settings                                  # noqa: E402
from src.c2.c1_client import make_c1                        # noqa: E402
from src.c2.data import HotelData                           # noqa: E402
from src.c2.ranker import recommend                         # noqa: E402
from registration_check import DATES, TODAY, TOP, request   # noqa: E402

OLD_EXTRA, NEW_EXTRA = Path(sys.argv[1]), Path(sys.argv[2])
EMERGENCY = ("emergency unit", "emergency unit (private)")


def main():
    rows = []

    def add(part, measure, value, n, note=""):
        rows.append({"part": part, "measure": measure, "value": value, "n": n, "note": note})

    a = pd.read_csv(NEW_EXTRA / settings.HOSPITAL_ACCESS_FILE).dropna(subset=["er_min_drive"])
    old = a.nearest_any_km_straight <= settings.NEAR_HOSPITAL_KM
    new = a.er_min_drive <= settings.NEAR_HOSPITAL_MINUTES
    no_er = ~a.nearest_any_level.isin(EMERGENCY)
    n = len(a)
    add("all hotels", "old rule says near (any hospital <= 5 km straight) (%)", round(100 * old.mean(), 1), n)
    add("all hotels", "new rule says near (emergency unit <= 20 min by car) (%)", round(100 * new.mean(), 1), n)
    add("all hotels", "old 'nearest hospital' has no emergency unit (% of old-near hotels)",
        round(100 * (old & no_er).sum() / old.sum(), 1), int(old.sum()))
    add("all hotels", "old says near, new says not (%)", round(100 * (old & ~new).mean(), 1), n)
    add("all hotels", "old says not near, new says near (%)", round(100 * (~old & new).mean(), 1), n)
    for q in (0.5, 0.9):
        add("all hotels", f"minutes by car to an emergency unit, {int(q * 100)}th percentile",
            round(float(a.er_min_drive.quantile(q)), 1), n, "OSRM, no traffic")
    add("all hotels", "road km / straight km (median)", round(float((a.er_km_road / a.er_km_straight).median()), 2), n)

    new_data = HotelData(extra_dir=NEW_EXTRA)
    old_data = HotelData(extra_dir=OLD_EXTRA, model_from=new_data)
    town = new_data.hotels.reindex(a.booking_hotel_id)["town"].to_numpy() if "town" in new_data.hotels else None
    if town is not None:
        t = a.assign(town=town).dropna(subset=["town"]).groupby("town").agg(
            hotels=("er_min_drive", "size"), median_min=("er_min_drive", "median"),
            over=("er_min_drive", lambda s: (s > settings.NEAR_HOSPITAL_MINUTES).mean()))
        for name, r in t[t.hotels >= 20].sort_values("over", ascending=False).head(8).iterrows():
            add("towns", f"{name}: hotels more than 20 min from an emergency unit (%)", round(100 * r.over, 1),
                int(r.hotels), f"median {r.median_min:.0f} min")

    c1 = make_c1(new_data.hotels)
    minutes = a.set_index("booking_hotel_id").er_min_drive
    shown = {"old": [], "new": []}
    for t in new_data.towns.data_towns:
        for d in DATES:
            req = request(t, d, must=["near_hospital"])
            req["health"] = ["heart"]
            for name, data in (("old", old_data), ("new", new_data)):
                for res in recommend(req, top_k=TOP, today=TODAY, data=data, c1=c1)["results"]:
                    for h in res["ranked_hotels"]:
                        shown[name].append(minutes.get(h["hotel_id"], np.nan))
    for name, m in shown.items():
        m = pd.Series(m, dtype=float).dropna()
        add("heart-patient top 5", f"{name} rule: hotels more than 20 min from an emergency unit (%)",
            round(100 * float((m > settings.NEAR_HOSPITAL_MINUTES).mean()), 1), len(m))
        add("heart-patient top 5", f"{name} rule: median minutes to an emergency unit", round(float(m.median()), 1), len(m))
    out = pd.DataFrame(rows)
    out.to_csv(HERE / "hospital_access_check.csv", index=False)
    pd.set_option("display.width", 200, "display.max_colwidth", 90)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
