"""
What free cancellation really costs at each hotel, measured on Booking.com's room tables.

The room tables (booking_room_rates, made by the scraper's hotel_rooms.py) list every rate of every room for a stay.
For the same hotel + check-in + guests + room + meals, a hotel often offers a free-cancellation rate AND a
non-refundable rate. extra = cheapest free-cancellation price / cheapest non-refundable price - 1 (per night, taxes
included). Per hotel the median of its pairs is used; a hotel without pairs gets its town's median (5+ hotels with
pairs), else the whole country's.

November 2026 room tables (21-23 Nov, laptop, 21,741 rates) - experiments/cancellation_costs.py:
    728 pairs at 274 hotels: median +11.1% (about Rs 2,200 a night); 25% of pairs +5.3% or less, 10% +17.6% or more;
    17% cost 2% or less (11% even cheaper WITH free cancellation, e.g. a deal on that rate only).
    Most hotels (1,795 of 2,179) showed only free-cancellation rates on the dates read, 74 only non-refundable rates.
    Free cancellation ends a median 2 days before check-in (a quarter: until the day itself; 1 in 10: 14+ days).

Pages opened from the US (the weekly cloud run, from 30 Nov 2026) show the room price differently: the stay price
WITH the fees the page lists as "Included" (the service charge) and WITHOUT those it lists as "Excluded" (fees_note_raw,
e.g. "Included: 10 % Service charge | Excluded: 18 % VAT"). Their price incl. taxes = stay price x (1 + the excluded %),
the same basis as a Sri Lanka row (Jetwing Jaffna: 1.10 x 1.18 = 1.298 = its Sri Lanka tax share).
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
MIN_TOWN_HOTELS = 5
USUAL_LEFT_OUT = 1.18      # US-layout rate whose left-out fees are amounts ("US$ 26.78 VAT per stay"): VAT 18%
COUNTRY_DEFAULT = {"extra_pct": 11.1, "deadline_days": 2}      # Nov 2026, if no file can be read


def _money(text):
    m = re.search(r"([\d,]+)", text) if isinstance(text, str) else None
    return float(m.group(1).replace(",", "")) if m else np.nan


def excluded_fees_factor(note):
    """'Included: 10 % Service charge | Excluded: 18 % VAT, 4.59 % City tax' -> 1.2259; no "Excluded" part -> 1.0;
    a left-out fee given as an amount -> NaN."""
    total = 0.0
    for part in (note if isinstance(note, str) else "").split("|"):
        part = part.strip()
        if part.lower().startswith("excluded:"):
            for item in part.split(":", 1)[1].split(","):
                m = re.match(r"\s*(\d+(?:\.\d+)?)\s*%", item)
                if not m:
                    return np.nan
                total += float(m.group(1))
    return 1 + total / 100


def meal_kind(text):
    t = text.lower() if isinstance(text, str) else ""
    if "all-inclusive" in t or "all inclusive" in t:
        return "all inclusive"
    if "lunch" in t and "dinner" in t:
        return "full board"
    if "dinner" in t:
        return "half board"
    return "breakfast" if "breakfast" in t else "room only"


def deadline_date(policy):
    """'Free cancellation before 2:00 PM on December 20, 2026' -> 2026-12-20 (None if there is no date)."""
    m = re.search(r"before (?:[\d:]+ [AP]M on )?([A-Za-z]+) (\d{1,2}), (\d{4})", policy if isinstance(policy, str) else "")
    if not m or m.group(1).lower() not in MONTHS:
        return pd.NaT
    return pd.Timestamp(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))


def read_rates(path):
    """One row per priced rate: hotel, check-in, guests, room, meals, kind (refundable / non-refundable / other),
    price per night incl. taxes, days before check-in that free cancellation ends."""
    r = pd.read_csv(path, low_memory=False, dtype={"hotel_id_on_source": str, "room_id_raw": str})
    r = r[r.displayed_price_raw.notna() & (r.get("source_ota", "booking") == "booking")].copy()
    taxes = r.taxes_and_fees_raw.fillna("")
    r["total"] = r.displayed_price_raw.map(_money) + np.where(taxes.str.startswith("+"), taxes.map(_money), 0)
    if "price_per_night_raw" in r:                 # US layout: stay price x the fees it leaves out
        us = r.price_per_night_raw.notna() & (r.price_per_night_raw.astype(str).str.strip() != "")
        factor = r.get("fees_note_raw", pd.Series(index=r.index, dtype=object)).map(excluded_fees_factor)
        r.loc[us, "total"] = r.loc[us, "displayed_price_raw"].map(_money) * factor[us].fillna(USUAL_LEFT_OUT)
    r["per_night"] = r.total / pd.to_numeric(r.nights, errors="coerce")
    policy = r.cancellation_policy_raw.fillna("")
    r["kind"] = np.select([policy.str.startswith("Free cancellation"), policy.str.startswith("Non-refundable")],
                          ["refundable", "non-refundable"], "other")
    r["meal"] = r.meal_plan_raw.map(meal_kind)
    r["deadline_days"] = (pd.to_datetime(r.checkin_date, errors="coerce") - policy.map(deadline_date)).dt.days
    r.loc[policy.str.contains("anytime"), "deadline_days"] = 0
    return r[r.per_night.notna()]


def same_room_pairs(r):
    """Cheapest free-cancellation vs cheapest non-refundable price of the same room, meals, dates and guests."""
    key = ["hotel_id_on_source", "checkin_date", "num_adults", "num_children", "room_id_raw", "meal"]
    best = r[r.kind != "other"].groupby(key + ["kind"]).per_night.min().unstack("kind")
    if "refundable" not in best or "non-refundable" not in best:
        return pd.DataFrame(columns=key + ["refundable", "non-refundable", "extra_pct", "extra_rs"])
    best = best.dropna(subset=["refundable", "non-refundable"])
    best["extra_pct"] = 100 * (best["refundable"] / best["non-refundable"] - 1)
    best["extra_rs"] = best["refundable"] - best["non-refundable"]
    return best.reset_index()


class CancellationCosts:
    def __init__(self, path=None, town_of=None):
        """path: booking_room_rates(.csv / .csv.gz); town_of: {hotel id: town} for the town medians."""
        self.path = Path(path) if path else None
        self.hotel, self.town = {}, {}
        self.country = dict(COUNTRY_DEFAULT, pairs=0, hotels=0, source="fixed November 2026 numbers")
        if self.path is None or not self.path.exists():
            self.note = ("No room tables (booking_room_rates) found: the cost of free cancellation is the November 2026 "
                         f"country median ({COUNTRY_DEFAULT['extra_pct']}% more).")
            return
        try:
            r = read_rates(self.path)
            pairs = same_room_pairs(r)
            refundable = r[r.kind == "refundable"]
            per_hotel = pairs.groupby("hotel_id_on_source").agg(pairs=("extra_pct", "size"),
                                                               extra_pct=("extra_pct", "median"))
            deadline = refundable.groupby("hotel_id_on_source").deadline_days.median()
            kinds = r[r.kind != "other"].groupby("hotel_id_on_source").kind.agg(set)
            for hid, k in kinds.items():
                offers = "both" if len(k) == 2 else ("free cancellation only" if "refundable" in k
                                                     else "non-refundable only")
                row = per_hotel.loc[hid] if hid in per_hotel.index else None
                d = deadline.get(hid)
                self.hotel[hid] = {"offers": offers, "pairs": int(row["pairs"]) if row is not None else 0,
                                   "extra_pct": round(float(row["extra_pct"]), 1) if row is not None else None,
                                   "deadline_days": None if d is None or d != d else int(round(d))}
            if town_of is not None and len(per_hotel):
                towns = pd.Series({h: town_of.get(h) for h in per_hotel.index}).dropna()
                by_town = per_hotel.extra_pct.groupby(towns).agg(["size", "median"])
                for t, row in by_town[by_town["size"] >= MIN_TOWN_HOTELS].iterrows():
                    self.town[t] = {"extra_pct": round(float(row["median"]), 1), "hotels": int(row["size"])}
            if len(pairs):
                self.country = {"extra_pct": round(float(pairs.extra_pct.median()), 1),
                                "deadline_days": int(round(refundable.deadline_days.median())),
                                "pairs": len(pairs), "hotels": int(pairs.hotel_id_on_source.nunique()),
                                "source": self.path.name}
            self.note = (f"Free cancellation: {self.country['pairs']:,} same-room price pairs at "
                         f"{self.country['hotels']:,} hotels from {self.path.name} (median "
                         f"{self.country['extra_pct']}% more, usually free until {self.country['deadline_days']} "
                         "days before check-in).")
        except Exception as e:                        # a broken file must not stop the service
            self.hotel, self.town = {}, {}
            self.note = f"{self.path} could not be read ({type(e).__name__}: {str(e)[:100]}): country median used."

    def for_hotel(self, hotel_id, town=None):
        """{'offers', 'extra_pct', 'basis', 'deadline_days'} - the hotel's own numbers where it has them."""
        h = self.hotel.get(hotel_id, {})
        out = {"offers": h.get("offers", "unknown"), "deadline_days": h.get("deadline_days")}
        if h.get("extra_pct") is not None:
            out["extra_pct"] = h["extra_pct"]
            out["basis"] = f"measured at this hotel, {h['pairs']} same-room price pair{'' if h['pairs'] == 1 else 's'}"
        elif town in self.town:
            out["extra_pct"] = self.town[town]["extra_pct"]
            out["basis"] = f"typical for {town}, {self.town[town]['hotels']} hotels measured"
        else:
            out["extra_pct"] = self.country["extra_pct"]
            out["basis"] = "typical in Sri Lanka"
        if out["deadline_days"] is None:
            out["deadline_days"] = self.country["deadline_days"]
            out["deadline_basis"] = "typical"
        else:
            out["deadline_basis"] = "this hotel"
        return out
