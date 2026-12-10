"""
Gap 6 numbers: what free cancellation really costs (Booking.com room tables), and what the advice says in the top 5.

Part 1 - room tables: for the same hotel + check-in + guests + room + meals, the cheapest free-cancellation rate vs the
         cheapest non-refundable rate (per night, taxes included); which rates each hotel offers; when free
         cancellation ends.
Part 2 - the top-5 answers for the same requests as experiments/registration_check.py (every data town x 3 dates x
         {no budget, the town's typical price} + the NLP test sentences): how often free cancellation is already
         included, what it costs where it is not, and how often its free days are already over.

    python experiments/cancellation_costs.py               (needs the real data and the room tables; see README.md)
    -> experiments/cancellation_costs_summary.csv

Honest limits: the room tables are one laptop run (21-23 Nov 2026, a few dates per hotel); a hotel's offer can differ
on other dates. The cloud runs saved no room prices until the US-layout fix of 30 Nov 2026 (read_rates reads both).
"""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("C2_LIVE", "0")
os.environ.setdefault("C1_MODE", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.c2 import settings                                  # noqa: E402
from src.c2.c1_client import make_c1                        # noqa: E402
from src.c2.cancellation import read_rates, same_room_pairs  # noqa: E402
from src.c2.data import HotelData                           # noqa: E402
from src.c2.ranker import recommend                         # noqa: E402
from registration_check import TOP, sentence_requests, town_requests   # noqa: E402

HERE = Path(__file__).resolve().parent


def main():
    data = HotelData()
    path = settings.room_rates_file(data.data_dir)
    if path is None:
        sys.exit("No room tables found (set C2_ROOM_RATES or git pull in D:\\Research\\hotel-price-weekly)")
    rows = []

    def add(part, measure, value, n, note=""):
        rows.append({"part": part, "measure": measure, "value": value, "n": n, "note": note})

    # ---- part 1: the room tables ----
    r = read_rates(path)
    pairs = same_room_pairs(r)
    kinds = r[r.kind != "other"].groupby("hotel_id_on_source").kind.agg(lambda s: "both" if s.nunique() == 2 else s.iloc[0])
    add("room tables", "rates with a price", len(r), r.hotel_id_on_source.nunique(), str(path.name))
    add("room tables", "same-room pairs (free cancellation vs non-refundable)", len(pairs),
        pairs.hotel_id_on_source.nunique(), "n = hotels")
    for q in (0.1, 0.25, 0.5, 0.75, 0.9):
        add("room tables", f"extra for free cancellation, {int(q * 100)}th percentile (%)",
            round(float(pairs.extra_pct.quantile(q)), 1), len(pairs))
    add("room tables", "extra for free cancellation, median (Rs per night)", int(round(pairs.extra_rs.median())), len(pairs))
    add("room tables", "pairs where it costs 2% or less (%)", round(100 * float((pairs.extra_pct <= 2).mean()), 1), len(pairs))
    add("room tables", "pairs where it is even cheaper (%)", round(100 * float((pairs.extra_pct < 0).mean()), 1), len(pairs))
    add("room tables", "pairs where it costs 15% or more (%)", round(100 * float((pairs.extra_pct >= 15).mean()), 1), len(pairs))
    for k, label in [("refundable", "only free-cancellation rates"), ("both", "both kinds of rate"),
                     ("non-refundable", "only non-refundable rates")]:
        add("room tables", f"hotels showing {label} (%)", round(100 * float((kinds == k).mean()), 1), len(kinds))
    dl = r[r.kind == "refundable"].deadline_days.dropna()
    for q in (0.25, 0.5, 0.75, 0.9):
        add("room tables", f"free cancellation ends this many days before check-in, {int(q * 100)}th percentile",
            float(dl.quantile(q)), len(dl))

    # ---- part 2: the top-5 answers ----
    c1 = make_c1(data.hotels)
    shown = []
    for rid, today, req in town_requests(data) + sentence_requests():
        for t in recommend(req, top_k=TOP, today=today, data=data, c1=c1)["results"]:
            for h in t["ranked_hotels"]:
                f = h["free_cancellation"]
                shown.append({"request": rid, "hotel_id": h["hotel_id"], "offers": f.get("offers"),
                              "extra_pct": f.get("extra_pct"), "extra_rs": f.get("extra_per_night_lkr"),
                              "basis": (f.get("basis") or "").split(",")[0], "pay": f["recommend_free_cancellation"],
                              "too_late": "probably ended already" in f["advice"], "points": f["points"]})
    s = pd.DataFrame(shown)
    s.to_csv(HERE / "cancellation_costs_top5.csv", index=False)
    n = len(s)
    for k in ("free cancellation only", "both", "non-refundable only", "unknown"):
        add("top-5 answers", f"hotels: {k} (%)", round(100 * float((s.offers == k).mean()), 1), n,
            "unknown = hotel not in the room tables (its town's or the country's typical extra is used)")
    priced = s[s.offers.isin(["both", "unknown"])]
    add("top-5 answers", "where it costs extra: median extra (Rs per night)", int(np.nanmedian(priced.extra_rs)), len(priced))
    add("top-5 answers", "where it costs extra: measured at the hotel itself (%)",
        round(100 * float((priced.basis == "measured at this hotel").mean()), 1), len(priced))
    add("top-5 answers", "advice: take free cancellation (%)", round(100 * float(s.pay.mean()), 1), n)
    add("top-5 answers", "free cancellation probably over for the tourist's dates (%)",
        round(100 * float(s.too_late.mean()), 1), n)
    out = pd.DataFrame(rows)
    out.to_csv(HERE / "cancellation_costs_summary.csv", index=False)
    pd.set_option("display.width", 220, "display.max_colwidth", 80)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
