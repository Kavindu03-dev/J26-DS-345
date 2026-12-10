"""
Before switching C2 to a new price model: how different are its answers?

Runs the 46 test requests (experiments/test_requests.jsonl) with two data versions and compares the top 5 hotels
of each town:
    - how many of the top 5 are the same hotels
    - the price verdict of the hotels shown (good value / within the expected range / overpriced)
    - hotels shown by both: how much their fair price moved, and how many changed verdict
    - must-haves: how many shown hotels break one (must stay 0 for both) or are "not sure"

    python experiments/compare_versions.py                         (weekly = the newest export, against november)
    python experiments/compare_versions.py weekly:2026-12-06 weekly (an older weekly export against the newest)

Each side is "<version>" or "weekly:<export day>". Needs the real data (see README.md). Saves the hotel-by-hotel
table to experiments/compare_versions_<a>_vs_<b>.csv.
"""
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.c2.c1_client import make_c1                       # noqa: E402
from src.c2.data import HotelData                           # noqa: E402
from src.c2.ranker import recommend                         # noqa: E402
from experiments.must_break_check import load_requests      # noqa: E402

HERE = Path(__file__).resolve().parent
TOP = 5


def load(side):
    version, _, export = side.partition(":")
    old = os.environ.get("C2_WEEKLY_EXPORT")
    if export:
        os.environ["C2_WEEKLY_EXPORT"] = export
    try:
        return HotelData(version=version)
    finally:
        if export:
            if old is None:
                os.environ.pop("C2_WEEKLY_EXPORT", None)
            else:
                os.environ["C2_WEEKLY_EXPORT"] = old


def verdict(price):
    if price.get("good_value"):
        return "good value"
    return "overpriced" if price.get("price_status") == "Potentially Overpriced" else "within range"


def answers(data, c1):
    out = []
    for rid, today, req in load_requests():
        for town in req["trip"]["stay_in"]:
            r = recommend({**req, "trip": {**req["trip"], "stay_in": [town]}}, top_k=TOP, today=today, data=data, c1=c1)
            res = r["results"][0]
            for h in res["ranked_hotels"]:
                p, checks = h["price"], h.get("must_check") or {}
                out.append({"request": rid, "town": town, "hotel_id": h["hotel_id"], "rank": h["rank"],
                            "fair": p.get("expected_price_lkr"), "price": p.get("price_per_night_lkr"),
                            "verdict": verdict(p), "musts": req["hotel"]["must"],
                            "breaks": any(v == "no" for v in checks.values()) if isinstance(checks, dict) else None,
                            "not_sure": any(v == "not sure" for v in checks.values()) if isinstance(checks, dict)
                            else None})
    return pd.DataFrame(out)


def main():
    a_side, b_side = (sys.argv[1:3] + ["november", "weekly"][len(sys.argv[1:3]):])[:2] if len(sys.argv) > 1 \
        else ("november", "weekly")
    a, b = load(a_side), load(b_side)
    for side, d in ((a_side, a), (b_side, b)):
        print(f"{side:22s} {d.version_label}")
    c1 = make_c1(pd.concat([a.hotels, b.hotels[~b.hotels.index.isin(a.hotels.index)]]))
    ra, rb = answers(a, c1), answers(b, c1)
    key = ["request", "town"]
    towns = ra[key].drop_duplicates().merge(rb[key].drop_duplicates(), how="outer")
    same = []
    for (rid, town), _ in towns.groupby(key):
        sa = set(ra[(ra.request == rid) & (ra.town == town)].hotel_id)
        sb = set(rb[(rb.request == rid) & (rb.town == town)].hotel_id)
        same.append(len(sa & sb))
    print(f"\n{len(towns)} request towns, top {TOP} hotels each")
    print(f"  hotels shown: {a_side} {len(ra)}, {b_side} {len(rb)}; the same hotel in both top {TOP}: "
          f"{sum(same)} of {len(ra)} ({100 * sum(same) / max(len(ra), 1):.0f}%)")
    for side, r in ((a_side, ra), (b_side, rb)):
        v = Counter(r.verdict)
        n = max(len(r), 1)
        print(f"  {side:22s} verdicts: " + ", ".join(f"{k} {v[k]} ({100 * v[k] / n:.0f}%)"
                                                     for k in ("good value", "within range", "overpriced")))
    both = ra.merge(rb, on=key + ["hotel_id"], suffixes=("_a", "_b"))
    if len(both):
        move = 100 * (both.fair_b / both.fair_a - 1)
        print(f"  shown by both ({len(both)}): fair price moved by a median of {np.nanmedian(move.abs()):.1f}% "
              f"(90% of them under {np.nanpercentile(move.abs(), 90):.1f}%); verdict changed for "
              f"{int((both.verdict_a != both.verdict_b).sum())}")
    print(f"  shown hotels that break a must-have: {a_side} {int(ra.breaks.fillna(False).sum())}, "
          f"{b_side} {int(rb.breaks.fillna(False).sum())}")
    name = f"compare_versions_{a_side.replace(':', '-')}_vs_{b_side.replace(':', '-')}.csv"
    pd.concat([ra.assign(side=a_side), rb.assign(side=b_side)]).to_csv(HERE / name, index=False)
    print(f"\nhotel by hotel: experiments/{name}")


if __name__ == "__main__":
    main()
