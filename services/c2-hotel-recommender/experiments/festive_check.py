"""
How much do the compulsory Christmas / New Year charges change? (festive.py, gala_charges.csv)

For every hotel whose fine print gives a compulsory amount, and that has collected prices, price two stays with and
without the charges, the way the ranking does:
    Christmas      check-in 23 Dec, 2 nights (covers the night of 24 Dec)
    New Year's Eve check-in 30 Dec, 2 nights (covers the night of 31 Dec)
for 2 adults, and 2 adults + 2 children (8 and 10). Prints how much the charges add to a night, and how many price
labels change (good value -> within range -> potentially overpriced).

    python experiments/festive_check.py          (needs the real data and gala_charges.csv; see README.md)
"""
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.c2.c1_client import make_c1                       # noqa: E402
from src.c2.data import get_data                            # noqa: E402
from src.c2.features import check_features                  # noqa: E402
from src.c2.ranker import price_hotels                      # noqa: E402

HERE = Path(__file__).resolve().parent
STAYS = {"Christmas": date(2026, 12, 23), "New Year's Eve": date(2026, 12, 30)}
GROUPS = {"2 adults": [(2, 0)], "2 adults + 2 children": [(2, 2)]}
TODAY = date(2026, 12, 9)


def label(pct, limits):
    if pct is None:
        return None
    if pct > limits["looks_high_above_pct"]:
        return "overpriced"
    return "good value" if pct <= -limits["good_deal_below_pct"] else "within range"


def main():
    data = get_data()
    if not data.festive.loaded:
        raise SystemExit("No gala_charges.csv (see README.md: python pipeline/gala_charges.py in hotel-price-weekly).")
    hotels = [h for h, rows in data.festive.by_hotel.items()
              if any(r["status"] == "compulsory" for r in rows) and h in data.stay_index]
    cand = data.hotels.loc[[h for h in hotels if h in data.hotels.index]]
    c1 = make_c1(data.hotels)
    checks = {h: check_features(cand.loc[h], c1.get(h)) for h in cand.index}
    out = []
    for stay, check_in in STAYS.items():
        for group, rooms in GROUPS.items():
            prices = price_hotels(data, cand, rooms, check_in, 2, TODAY, [], checks)
            for h, p in prices.items():
                fest = p.get("festive_charges")
                if not fest or not fest["added_lkr"]:
                    continue
                before = label(p["price_vs_your_fair_pct"], p["price_limits"])
                after = label(p["price_vs_your_fair_with_festive_pct"], p["price_limits"])
                out.append({"stay": stay, "group": group, "hotel_id": h, "night_lkr": p["price_per_night_lkr"],
                            "added_per_night_lkr": fest["added_lkr"] / 2,
                            "added_pct": 100 * fest["added_lkr"] / 2 / p["price_per_night_lkr"],
                            "before": before, "after": after, "vs_fair": p["price_vs_your_fair_pct"],
                            "vs_fair_with_festive": p["price_vs_your_fair_with_festive_pct"]})
    t = pd.DataFrame(out)
    print(f"{len(cand)} hotels with a compulsory Christmas / New Year amount and collected prices "
          f"(of {sum(any(r['status'] == 'compulsory' for r in rows) for rows in data.festive.by_hotel.values())} "
          f"in gala_charges.csv)\n")
    for (stay, group), g in t.groupby(["stay", "group"], sort=False):
        moved = Counter(f"{a} -> {b}" for a, b in zip(g.before, g.after) if a != b)
        print(f"{stay:15s} {group:22s} {len(g):3d} hotels | added a night: median Rs {g.added_per_night_lkr.median():,.0f} "
              f"({g.added_pct.median():.0f}% of the room price; up to {g.added_pct.max():.0f}%) | label changed: "
              f"{sum(moved.values())} ({', '.join(f'{k} {v}' for k, v in moved.items()) or 'none'})")
    t.to_csv(HERE / "festive_check.csv", index=False)
    print("\nhotel by hotel: experiments/festive_check.csv (vs_fair: the room price against the fair price, %; "
          "vs_fair_with_festive: with the compulsory charges)")
    return t


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
