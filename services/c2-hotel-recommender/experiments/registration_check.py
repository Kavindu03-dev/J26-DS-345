"""
Before / after: what the SLTDA register check changes in the top-5 answers.

Before = the system without the register file (the tourist cannot see whether a hotel is registered).
After  = with hotel_sltda_match_<date>.csv (src/c2/registration.py): a registration line on every hotel, the
         "registered" must-have, and a registered hotel nearby for every hotel that is not confirmed.

Requests: every data town x 3 dates x {no budget, budget = the town's median price} for 2 adults, 2 nights, plus
the 46 test requests (experiments/test_requests.jsonl, JSON; their ids keep the old "sentence:" label).
The same requests are run three times: no register file, with the file, and with the file + "registered" must.

    python experiments/registration_check.py                 (needs the real data; see README.md)
    -> experiments/registration_check_results.csv            one row per hotel shown (run, request, rank)
       experiments/registration_check_summary.csv            the numbers below

Honest limits: "confirmed" = the register match was strong (98% right in the hand check of 29 Nov 2026); about
6 in 100 "not found" hotels are registered under another name, so the not-confirmed share is a little too high.
Component 1 scores are DUMMY until Component 1 is ready; they change the order, not the register answers.
"""
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("C2_LIVE", "0")                     # never call Booking.com from an experiment
os.environ.setdefault("C1_MODE", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.c2 import settings                                  # noqa: E402
from src.c2.c1_client import make_c1                        # noqa: E402
from src.c2.data import HotelData                           # noqa: E402
from src.c2.ranker import recommend                         # noqa: E402

HERE = Path(__file__).resolve().parent
TOP = 5
TODAY = "2026-11-30"
DATES = ["2026-12-20", "2027-01-20", "2027-03-10"]          # Christmas week, January, March


def request(town, check_in, budget=None, must=()):
    must = list(must)
    if budget:
        must.insert(0, "budget")
    return {"trip": {"stay_in": [town], "want_to_visit": [], "check_in": check_in, "check_out": None, "nights": 2,
                     "dates_fixed": True, "adults": 2, "children": 0, "travel_style": None, "budget_total_lkr": None},
            "hotel": {"budget_max_lkr": budget, "must": must, "wishes": {}}, "health": [], "interests": [],
            "not_needed": []}


def town_requests(data):
    out = []
    s = data.stays
    two = s[s.num_adults == 2]
    for town in data.towns.data_towns:
        ids = set(data.hotels.index[data.in_town(town)])
        p = two.loc[two.booking_hotel_id.isin(ids), "price_incl_tax_lkr_night"]
        median = float(np.round(p.median(), -2)) if len(p) else None      # the town's typical price for 2 adults
        for d in DATES:
            out.append((f"town:{town}:{d}:any", TODAY, request(town, d)))
            if median:
                out.append((f"town:{town}:{d}:median", TODAY, request(town, d, budget=median)))
    return out


def sentence_requests():
    """The 46 test requests (experiments/test_requests.jsonl) that name a town."""
    out = []
    path = HERE / "test_requests.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r["request"]["trip"].get("stay_in"):
                    out.append((f"sentence:{r['id']}", r.get("today", TODAY), r["request"]))
    return out


def with_registered_must(req):
    r = json.loads(json.dumps(req))
    if "registered" not in r["hotel"]["must"]:
        r["hotel"]["must"].append("registered")
    r["hotel"]["wishes"].pop("registered", None)
    return r


def rows_for(run, rid, result, data):
    reg, rating = data.registration, data.hotels["page_rating"]
    rows = []
    for t in result["results"]:
        for h in t["ranked_hotels"]:
            p, near = h["price"], h.get("registered_nearby")
            rows.append({"run": run, "request": rid, "town": t["town"], "rank": h["rank"], "hotel_id": h["hotel_id"],
                         "status": reg.for_hotel(h["hotel_id"])["status"],     # the truth, also for "before"
                         "shown_status": (h.get("registration") or {}).get("status"),
                         "line_in_explanation": "SLTDA" in h["explanation"],
                         "rating": rating.get(h["hotel_id"]), "price": p["price_per_night_lkr"], "overpriced": p["price_status"] == "Potentially Overpriced",
                         "far_below_fair": bool(p.get("good_value")), "vs_fair_pct": p.get("price_vs_your_fair_pct"),
                         "musts_confirmed": h["musts_confirmed"],
                         "nearby_id": near["hotel_id"] if near else None,
                         "nearby_km": near["km_away"] if near else None,
                         "nearby_extra": near["extra_per_night_lkr"] if near else None,
                         "nearby_price": near["price_per_night_lkr"] if near else None,
                         "nearby_rating": rating.get(near["hotel_id"]) if near else None,
                         "nearby_overpriced": (near["price_status"] == "Potentially Overpriced") if near else None})
    return rows


def pct(x):
    return round(100 * float(np.mean(x)), 1) if len(x) else None


def summary(df):
    s = []

    def add(what, value, n, note=""):
        s.append({"measure": what, "value": value, "hotels_or_requests": n, "note": note})

    before, after, must = (df[df.run == r] for r in ("before", "after", "after_registered_must"))
    a5 = after[after["rank"] <= TOP]
    nc = a5.status != "valid"
    add("top-5 hotels not confirmed in the SLTDA register (%)", pct(nc), len(a5),
        "before: the tourist cannot see this at all")
    add("top-5 hotels the tourist is told the register answer for - before (%)",
        pct(before["rank"].le(TOP) & before.line_in_explanation), int(before["rank"].le(TOP).sum()))
    add("top-5 hotels the tourist is told the register answer for - after (%)", pct(a5.line_in_explanation), len(a5))
    for st in ("valid", "not_renewed", "possible", "not_found", "not_checked"):
        add(f"top-5 hotels: {st} (%)", pct(a5.status == st), len(a5))
    add("requests whose top 5 has at least one not-confirmed hotel (%)",
        pct(a5.groupby("request").status.apply(lambda x: (x != "valid").any())), a5.request.nunique())
    ok = a5[~a5.overpriced]
    add("not-overpriced top-5 picks that are not confirmed (%)", pct(ok.status != "valid"), len(ok))
    over = a5[a5.overpriced]
    add("overpriced top-5 picks that are not confirmed (%)", pct(over.status != "valid"), len(over))
    cheap = a5[a5.far_below_fair]
    add("top-5 picks far below the fair price that are not confirmed (%)", pct(cheap.status != "valid"), len(cheap))
    top1 = a5[a5["rank"] == 1]
    add("number-1 hotel not confirmed (%)", pct(top1.status != "valid"), len(top1))

    # the registered option nearby
    un = a5[a5.status != "valid"]
    got = un[un.nearby_id.notna()]
    add("not-confirmed top-5 hotels that get a registered option within 3 km (%)", pct(un.nearby_id.notna()), len(un))
    if len(got):
        extra = got.nearby_extra.astype(float)
        add("registered option nearby: median extra per night (Rs)", round(float(extra.median())), len(got))
        add("registered option nearby: median extra per night (%)",
            round(float((100 * extra / got.price).median()), 1), len(got))
        add("registered option nearby: cheaper or about the same (%)", pct(extra <= 50), len(got))
        add("registered option nearby: not overpriced (%)", pct(~got.nearby_overpriced.astype(bool)), len(got))
        add("registered option nearby: median distance (km)", round(float(got.nearby_km.median()), 1), len(got))
        diff = got.nearby_rating - got.rating
        add("registered option nearby: median page rating difference (points out of 10)",
            round(float(diff.median()), 1), int(diff.notna().sum()))

    # the "registered" must-have
    m5 = must[must["rank"] <= TOP]
    add("with the 'registered' must: top-5 hotels confirmed registered (%)", pct(m5.status == "valid"), len(m5),
        f"without it: {pct(a5.status == 'valid')}%")
    full = m5.groupby("request").status.apply(lambda x: (x == "valid").sum() >= min(TOP, len(x)))
    add("with the 'registered' must: requests where every top-5 hotel is registered (%)", pct(full), len(full))
    add("with the 'registered' must: hotels removed", 0, len(m5),
        "never removed: not-confirmed hotels come after the registered ones, marked NOT CONFIRMED")
    both = pd.merge(a5.groupby("request").price.mean(), m5.groupby("request").price.mean(), on="request",
                    suffixes=("_plain", "_registered"))
    if len(both):
        add("with the 'registered' must: change in the average top-5 price (median %)",
            round(float((100 * (both.price_registered / both.price_plain - 1)).median()), 1), len(both))
        r_over = pct(m5.overpriced)
        add("with the 'registered' must: top-5 picks overpriced (%)", r_over, len(m5),
            f"without it: {pct(a5.overpriced)}%")
    return pd.DataFrame(s)


def main():
    clean = settings.layout(Path(settings.data_dir()))["clean"]
    match = settings.sltda_match_file(clean)
    if match is None or not Path(match).exists():
        sys.exit("No hotel_sltda_match_<date>.csv found (put it in output_clean_v5 or set C2_SLTDA_MATCH)")
    before = HotelData(registration_file=Path("__no_register_file__"))
    after = HotelData(model_from=before, registration_file=match)        # the same price model, loaded once
    print(after.registration.note)
    c1 = make_c1(after.hotels)
    requests = town_requests(after) + sentence_requests()
    print(f"{len(requests)} requests")
    rows, t0 = [], time.time()
    for rid, today, req in requests:
        rows += rows_for("before", rid, recommend(req, top_k=TOP, today=today, data=before, c1=c1), after)
        rows += rows_for("after", rid, recommend(req, top_k=TOP, today=today, data=after, c1=c1), after)
        rows += rows_for("after_registered_must", rid,
                         recommend(with_registered_must(req), top_k=TOP, today=today, data=after, c1=c1),
                         after)
    df = pd.DataFrame(rows)
    df.to_csv(HERE / "registration_check_results.csv", index=False)
    s = summary(df)
    s.to_csv(HERE / "registration_check_summary.csv", index=False)
    pd.set_option("display.width", 200, "display.max_colwidth", 90)
    print(s.to_string(index=False))
    print(f"\n{time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
