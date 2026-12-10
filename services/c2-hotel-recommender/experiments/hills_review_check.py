"""
Gap 5 proof: does the measured steepness (experiments/build_hills.py) match what guests say, and what changes for a
tourist with knee pain?

Part 1 - trusted reviews (Component 1's c2_trusted_reviews file, read only): which reviews say the hotel is on a steep
         hill / up a climb / has many steps (the HILL and STEPS word patterns below, hand-checked on samples). Mention
         rate by slope band; the same inside hilly towns; a shuffle test inside each town (is the link only "hilly
         towns have more hills", or does it also pick the steep hotels within a town?); and how well each measure
         (slope, relief, height, climb from the town centre) separates hotels with mentions from those without.
Part 2 - knee-pain requests (health "mobility", must-have "few steps / lift"): every data town x 3 dates, 2 adults; the
         top 5 without and with the hill check: % of hotels on a steep hillside and how often their guests mention
         steep hills or many steps.

    python experiments/hills_review_check.py <c2_trusted_reviews.csv.gz> <extra folder with hotel_hills.csv>
    -> experiments/hills_review_check.csv
"""
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("C2_LIVE", "0")
os.environ.setdefault("C1_MODE", "dummy")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

ATTRACTION = (r"(?:ella rock|adam'?s peak|sri pada|sigiriya|lion rock|pidurangala|little adam|ella gap|nine arch|"
              r"horton|world'?s end|lipton|temple|rock|mountain|peak|trail|hike|trek|waterfall|fort)")
HILL = re.compile(
    r"\bsteep(?!ly priced| price| prices)\b|\bup ?hill\b|\bup (?:a|the) (?:steep )?hill\b"
    r"|\bon (?:a|the|top of a|top of the) hill|\bhill ?top\b|\bhillside\b|\bhill side\b|\bon a slope\b"
    r"|\bclimb(?:ing)? (?:up )?(?:to|the) (?:hotel|property|room|villa|guest ?house|homestay|road|path|lane|hill|stairs"
    r"|steps)|\b(?:walk|hike|drive|road|lane|path|way) up (?:to|the|a)\b|\btuk.?tuk (?:up|to get up)\b"
    r"|not (?:suitable|ideal|recommended|good) for (?:elderly|older|old|seniors?|people with|anyone with|those with"
    r"|disabled|wheelchair)|\bknees?\b|out of breath|bad (?:knees|legs|back)\b", re.I)
STEPS = re.compile(
    r"\b(?:lots|lot|loads|plenty|hundreds|number|bunch|series|flights?|couple of flights) of (?:steep )?(?:steps|stairs)"
    r"|\bmany (?:steep )?(?:steps|stairs)\b|\bso many (?:steps|stairs)\b|\b\d{2,3} (?:steep )?(?:steps|stairs) "
    r"(?:up|down|to)\b|\b(?:steps|stairs) (?:down|up) to (?:the|our|your|reach)\b|\bsteep (?:steps|stairs|staircase)\b",
    re.I)
ONLY_ATTRACTION = re.compile(r"climb(?:ing|ed)? (?:up )?(?:the )?" + ATTRACTION, re.I)
ABOUT_HOTEL = re.compile(r"\bsteep\b.{0,40}(?:road|drive|walk|path|lane|hill|to the hotel)|"
                         r"\b(?:hotel|property|guest ?house|villa) is (?:on|up)", re.I)
HILLY_TOWNS = ["Ella", "Kandy", "Nuwara Eliya", "Haputale", "Hatton", "Bandarawela", "Kitulgala", "Matale",
               "Ratnapura", "Badulla", "Pinnawala"]


def mentions(reviews):
    """True for every review that says the hotel is on a steep hill / up a climb / has many steps."""
    t = (reviews.review_title + " " + reviews.review_text).str.replace(r"\s+", " ", regex=True)
    hill = t.str.contains(HILL)
    attraction_only = hill & t.str.contains(ONLY_ATTRACTION) & ~t.str.contains(ABOUT_HOTEL)
    return (hill & ~attraction_only) | t.str.contains(STEPS)


def auc(y, x, groups=None):
    """Chance that a hotel with mentions has a higher value than one without (inside the same town if groups)."""
    y, x = np.asarray(y, bool), np.asarray(x, float)
    keys = np.zeros(len(y)) if groups is None else np.asarray(groups)
    num = den = 0.0
    for k in np.unique(keys):
        m = keys == k
        pos, neg = x[m & y], x[m & ~y]
        if len(pos) and len(neg):
            num += (pos[:, None] > neg[None, :]).sum() + 0.5 * (pos[:, None] == neg[None, :]).sum()
            den += len(pos) * len(neg)
    return num / den if den else np.nan


def main():
    from src.c2 import settings
    from src.c2.c1_client import make_c1
    from src.c2.data import HotelData
    from src.c2.ranker import recommend
    from registration_check import DATES, TODAY, TOP, request

    reviews_file, extra = Path(sys.argv[1]), Path(sys.argv[2])
    rows = []

    def add(part, measure, value, n, note=""):
        rows.append({"part": part, "measure": measure, "value": value, "n": n, "note": note})

    data = HotelData(extra_dir=extra)
    hills = pd.read_csv(extra / settings.HILLS_FILE)
    R = pd.read_csv(reviews_file, dtype=str, keep_default_na=False)
    R["m"] = mentions(R)
    per = R.groupby("booking_hotel_id").agg(n=("m", "size"), m=("m", "sum")).reset_index()
    town = data.hotels.set_index("booking_hotel_id")["town"] if "town" in data.hotels else None
    per = per.merge(hills, on="booking_hotel_id")
    per["town"] = per.booking_hotel_id.map(town) if town is not None else "?"
    per = per[per.town.notna()].reset_index(drop=True)          # hotels in this C2 data (their town is known)
    add("reviews", "hotels with trusted reviews and a height measurement", len(per), int(per.n.sum()), "reviews")
    add("reviews", "reviews that mention a steep hill, a climb or many steps", int(per.m.sum()), int(per.n.sum()))

    def bands(df, part, edges):
        df = df.assign(band=pd.cut(df.slope_pct, edges, right=False))
        for band, g in df.groupby("band", observed=True):
            add(part, f"slope {band.left:g}-{band.right:g}%: reviews mentioning hills / steps (per 100)",
                round(100 * g.m.sum() / g.n.sum(), 2), int(g.n.sum()),
                f"{len(g)} hotels, {100 * (g.m > 0).mean():.0f}% with at least one mention")

    bands(per, "slope bands, all towns", [0, 5, 10, 15, 25, 101])
    bands(per[per.town.isin(HILLY_TOWNS)], "slope bands, hilly towns only", [0, 10, 15, 25, 101])

    steep = per.slope_pct >= settings.STEEP_MIN_SLOPE_PCT

    def ratio(s):
        return (per.m[s].sum() / per.n[s].sum()) / (per.m[~s].sum() / per.n[~s].sum())

    obs = ratio(steep)
    rng, hits, N = np.random.default_rng(0), 0, 5000
    idx = per.groupby("town").indices
    for _ in range(N):
        perm = per.slope_pct.to_numpy().copy()
        for i in idx.values():
            perm[i] = rng.permutation(perm[i])
        hits += ratio(pd.Series(perm >= settings.STEEP_MIN_SLOPE_PCT, index=per.index)) >= obs
    add("shuffle test", f"steep (>= {settings.STEEP_MIN_SLOPE_PCT:g}%) vs not: mention rate ratio", round(obs, 2),
        len(per), f"slopes shuffled inside each town {N} times: p = {(hits + 1) / (N + 1):.4f}")

    q = per[per.n >= 10].copy()
    q["y"] = (q.m >= 1) & (q.m / q.n >= 0.02)
    q["abs_climb"] = q.climb_from_centre_m.abs().where(q.centre_km <= 3)
    for col in ["slope_pct", "relief_m", "altitude_m", "abs_climb"]:
        ok = q[col].notna()
        add("which measure", f"{col}: AUC all hotels / inside the same town",
            f"{auc(q.y[ok], q[col][ok]):.3f} / {auc(q.y[ok], q[col][ok], q.town[ok]):.3f}", int(ok.sum()),
            "hotels with 10+ reviews; mention = at least 2% of its reviews")

    # Part 2: knee-pain requests
    c1 = make_c1(data.hotels)
    slope = hills.set_index("booking_hotel_id").slope_pct
    rate = per.set_index("booking_hotel_id")
    shown, unconfirmed = {"without": [], "with": []}, {"without": 0, "with": 0}
    for t in data.towns.data_towns:
        for d in DATES:
            req = request(t, d, must=["low_steps"])
            req["health"] = ["mobility"]
            for name, on in (("without", False), ("with", True)):
                data.hills_loaded = on
                for res in recommend(req, top_k=TOP, today=TODAY, data=data, c1=c1)["results"]:
                    for h in res["ranked_hotels"]:
                        shown[name].append(h["hotel_id"])
                        unconfirmed[name] += not h["musts_confirmed"]
    data.hills_loaded = True
    for name, ids in shown.items():
        s = slope.reindex(ids).dropna()
        r = rate.reindex(ids).dropna(subset=["n"])
        add("knee-pain top 5", f"{name} the hill check: hotels on a steep hillside (%)",
            round(100 * float((s >= settings.STEEP_MIN_SLOPE_PCT).mean()), 1), len(s))
        add("knee-pain top 5", f"{name} the hill check: median slope (%)", round(float(s.median()), 1), len(s))
        add("knee-pain top 5", f"{name} the hill check: their reviews mentioning hills / steps (per 100)",
            round(100 * r.m.sum() / r.n.sum(), 2), int(r.n.sum()), f"{len(r)} shown hotels with reviews")
        add("knee-pain top 5", f"{name} the hill check: hotels shown / marked NOT CONFIRMED",
            f"{len(ids)} / {unconfirmed[name]}", len(ids))
    out = pd.DataFrame(rows)
    out.to_csv(HERE / "hills_review_check.csv", index=False)
    pd.set_option("display.width", 220, "display.max_colwidth", 95)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
