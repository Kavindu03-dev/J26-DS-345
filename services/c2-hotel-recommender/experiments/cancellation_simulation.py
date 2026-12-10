"""
Gap 6 proof: how much money each free-cancellation strategy loses on real floods, landslides and storms.

Trips: every hotel in the top-5 answers that offers a choice (free cancellation at a measured extra cost, from
experiments/cancellation_costs_top5.csv), staying in every month of 2020-2025 (72 months). A trip is HIT when its
district had a disruptive flood / landslide / storm that month (DesInventar; see build_disaster_risk.py). The rules only
know the records of 2000-2019, so 2020-2025 is a fair test (it includes Cyclone Ditwah, November 2025).

Money lost per trip, in % of the stay price: the extra paid for free cancellation, or - without it - the whole stay
when a hit trip is cancelled. Nobody knows how many hit trips are really cancelled, so it is shown for q = 25%, 50%,
75% and 100% of them.
    always cheapest            never pays the extra
    always free cancellation   always pays the hotel's extra
    old: rainy months          pays in the rough rainy months of the town's area (settings.RAINY_MONTHS)
    district hit 1 year in 4   pays when the district was hit in that month in 1 year in 4 or more
    chance x 0.5 > extra       pays when half the district-month's chance is more than the hotel's extra cost
                               (the rule the service uses; settings.CANCEL_SHARE = 0.5)

    python experiments/cancellation_simulation.py [folder with the DesInventar .xls files]
    -> experiments/cancellation_simulation.csv
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import build_disaster_risk as b                              # noqa: E402
from src.c2 import settings                                  # noqa: E402

FOLDER = Path(sys.argv[1]) if len(sys.argv) > 1 else b.FOLDER


def main():
    d = pd.concat([b.read_table(FOLDER / f) for f in b.FILES], ignore_index=True)
    known = b.risk_table(d, b.FIRST, b.LAST_TRAIN).set_index(["district", "month"]).share
    test = b.disrupted(d[d.year.between(b.LAST_TRAIN + 1, b.LAST)])
    hit = set(zip(test.district, test.year, test.month))

    hotels = pd.read_csv(Path(settings.data_dir()) / "output_clean_v5" / "hotels_booking.csv",
                         usecols=["booking_hotel_id", "town", "district"]).set_index("booking_hotel_id")
    top = pd.read_csv(HERE / "cancellation_costs_top5.csv")
    top = top[top.offers.isin(["both", "unknown"])].drop_duplicates("hotel_id")
    top["district"] = top.hotel_id.map(hotels.district)
    top = top.dropna(subset=["district", "extra_pct"])
    h = hotels.dropna().assign(area=lambda x: x.town.map(settings.TOWN_AREA)).dropna()
    area = h.groupby("district").area.agg(lambda x: x.value_counts().index[0]).to_dict()

    trips = pd.DataFrame([(r.district, y, m, max(r.extra_pct, 0) / 100, known.get((r.district, m), 0.0),
                           (r.district, y, m) in hit,
                           r.district in area and m in settings.RAINY_MONTHS[area[r.district]])
                          for r in top.itertuples() for y in range(b.LAST_TRAIN + 1, b.LAST + 1) for m in range(1, 13)],
                         columns=["district", "year", "month", "extra", "chance", "hit", "rough"])
    rules = {"always cheapest": np.zeros(len(trips), bool),
             "always free cancellation": np.ones(len(trips), bool),
             "old: rainy months": trips.rough.to_numpy(),
             "district hit 1 year in 4": (trips.chance >= b.HIGH_SHARE).to_numpy(),
             "chance x 0.5 > extra (used)": (settings.CANCEL_SHARE * trips.chance > trips.extra).to_numpy()}
    rows = []
    for q in (0.25, 0.5, 0.75, 1.0):
        row = {"hit trips cancelled": f"{q:.0%}"}
        for name, pay in rules.items():
            row[name] = round(100 * float(np.where(pay, trips.extra, np.where(trips.hit, q, 0)).mean()), 2)
        rows.append(row)
    rows.append({"hit trips cancelled": "pays the extra on (% of trips)",
                 **{name: round(100 * float(pay.mean()), 1) for name, pay in rules.items()}})
    out = pd.DataFrame(rows)
    out.to_csv(HERE / "cancellation_simulation.csv", index=False)
    print(f"{len(top)} hotels with a choice x 72 months = {len(trips):,} trips; hit {100 * trips.hit.mean():.1f}%; "
          f"median extra {100 * trips.extra.median():.1f}%")
    pd.set_option("display.width", 220)
    print("money lost, % of the stay price (lower is better):")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
