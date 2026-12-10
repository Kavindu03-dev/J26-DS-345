"""
The join: understood request -> hotels -> checks -> prices -> ranked list.

Input: the NLP output (Output 1 format), plus two optional keys:
    "not_needed": ["pool", "bar", "breakfast", "beachfront"]   things the tourist said they don't need
    "health_consent": true/false                               may health needs go to Component 3?

Order of the steps (research-gaps.md):
    Gap 1 must-haves -> hotels in the town -> Gap 2 feature check (listing + Component 1 reviews)
    -> Gap 5 hospital distance and access -> Gap 3 fair price for this tourist -> score -> Gap 4 where to book

Must-haves are never broken: a hotel that fails one is removed. A hotel where a must-have is only
"not sure" (no information) is shown only after all confirmed hotels, and marked.

Every hotel also says whether it is in the SLTDA register (registration.py). "registered" can be a must-have or a
wish: only a valid licence counts as yes; a hotel not confirmed is never removed, only shown after the confirmed ones.
A hotel that is not confirmed gets the cheapest registered hotel within settings.REGISTERED_NEARBY_KM that meets the
same must-haves ("registered_nearby"), so the tourist sees what choosing a registered hotel costs.
"""
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import numpy as np

from . import settings
from .c1_client import c1_quality, make_c1
from .data import get_data
from .features import NICE_NAME, check_features
from .hills import health_musts, hill_info
from .hospitals import hospital_info
from .geo import km
from .explain import few_reviews_caution, nice_date, review_count
from .pricing import (FEATURE_TO_FACILITY, NOT_THERE_MESSAGES, WHAT_IF_MESSAGES, PriceModel, booking_links,
                      cancellation_advice, date_features, has_facility, pick_stay, room_plan)

SITE_COLS = {"Booking.com": "price_incl_tax_lkr_night", "Trip.com": "wtb_tripcom", "Agoda": "wtb_agoda"}


def _num(x):
    try:
        x = float(x)
        return None if np.isnan(x) else x
    except (TypeError, ValueError):
        return None


def _rs(x):
    return f"Rs {int(round(x, -2)):,}"


# ---------------- step 1: hotels in or near the town ----------------
def find_hotels(data, town, top_k):
    """Hotels for this town and a note. Our data towns use their own hotels (data.in_town); other towns a radius."""
    hotels = data.hotels
    point = data.towns.point(town)
    in_data = data.towns.data_town(town)
    n_towns = len(data.towns.data_towns)
    if in_data:
        cand = hotels[data.in_town(in_data)].copy()
        note = None
    elif point:
        d = km(point[0], point[1], hotels.latitude.to_numpy(float), hotels.longitude.to_numpy(float))
        cand, note = hotels.iloc[0:0].copy(), None
        for radius in settings.SEARCH_RADIUS_KM:
            mask = d <= radius
            if mask.sum() >= top_k or radius == settings.SEARCH_RADIUS_KM[-1]:
                cand = hotels[mask].copy()
                note = (f"{town} is not one of our {n_towns} data towns. Showing hotels within {radius} km of {town}."
                        if mask.sum() else
                        f"{town} is not one of our {n_towns} data towns and we have no hotels within {radius} km of it.")
                if not mask.sum():
                    if data.centres is not None:
                        centres = data.centres.rename(columns={"centre_lat": "latitude", "centre_lng": "longitude"})
                    else:
                        centres = hotels.groupby("destination_cluster")[["latitude", "longitude"]].median()
                    dist = km(point[0], point[1], centres.latitude.to_numpy(float), centres.longitude.to_numpy(float))
                    i = int(np.argmin(dist))
                    note += f" The nearest town in our data is {centres.index[i]} ({dist[i]:.0f} km)."
                break
    else:
        return hotels.iloc[0:0].copy(), f"Town '{town}' not found."
    if point is not None and len(cand):
        cand["km_from_town"] = np.round(km(point[0], point[1], cand.latitude.to_numpy(float),
                                           cand.longitude.to_numpy(float)), 1)
    else:
        cand["km_from_town"] = cand.get("km_from_town_centre")
    return cand, note


# ---------------- step 2: prices for each hotel ----------------
def hotel_town(data, hid):
    """The hotel's own town (for its Good deal / Looks high limits)."""
    if hid in data.hotels.index:
        h = data.hotels.loc[hid]
        for col in ("destination_clean", "destination_cluster"):
            v = h.get(col)
            if isinstance(v, str) and v.strip():
                return v
    return None


def price_hotels(data, cand, rooms, check_in, nights, today, not_needed, checks):
    """For each hotel: the collected price, fair price, your-dates estimate and personal fair price."""
    model = PriceModel(data)
    plans = {}
    for hid in cand.index:
        when, rows = pick_stay(data.stay_index.get(hid), rooms, check_in, approx_from_main=data.is_live(hid))
        if not rows:
            continue
        main = rows[rooms[0]]
        rid = main["row_id"]
        your_dates = date_features(check_in, nights, today, getattr(data, "events", None)) if check_in else {}
        # the fair price at your dates: asked to the model that never saw this hotel (it made its fair price)
        model.ask((hid, "seen"), rid, unseen=True)
        model.ask((hid, "yours"), rid, your_dates, unseen=True)
        # what-if (same as the notebooks: the final model): each priced facility the hotel has, switched off
        model.ask((hid, "base"), rid, your_dates)
        mrow = data.model_rows.loc[rid] if model.ready else main
        has = {f: has_facility(mrow, f) for f in settings.PRICED_FACILITIES}
        for facility in settings.PRICED_FACILITIES:
            if has[facility]:
                model.ask((hid, "off", facility), rid, {**your_dates, **model.switches.get(facility, {})})
        # things the tourist doesn't need, and things reviews say are not there now
        wanted_off = {f: "not_needed" for f in not_needed}
        for feature, facility in FEATURE_TO_FACILITY.items():
            if checks[hid][feature]["status"] == "no" and checks[hid][feature]["listing"] == "yes":
                wanted_off.setdefault(facility, "not_there")
        plans[hid] = (when, rows, wanted_off, has)
    answers = model.answer() if model.ready else {}

    out = {}
    for hid, (when, rows, wanted_off, has) in plans.items():
        seen_m, yours_m = answers.get((hid, "seen")), answers.get((hid, "yours"))
        factor = (yours_m / seen_m) if (seen_m and yours_m and check_in) else 1.0
        fair = [_num(r.get("fair_price_lkr")) for r in rows.values()]
        fair_seen = sum(fair) if all(f is not None for f in fair) else None
        expected = fair_seen * factor if fair_seen else None              # for everyone, all rooms, your dates
        # where the money goes: each facility's share of the fair price (what-if)
        parts = facility_parts(answers, hid, has, wanted_off, expected, len(rows))
        messages, shares = [], []
        for p in parts:
            if p.get("taken_off"):
                template = (WHAT_IF_MESSAGES if p["status"] == "not_needed" else NOT_THERE_MESSAGES)[p["facility"]]
                messages.append(template.format(rs=p["lkr"], pct=p["pct"]))
                shares.append(p["pct"] / 100)
        cut = 1 - min(sum(shares), 0.9)

        # prices per site: the sum over all rooms, only if the site has every room
        offers = {}
        for site, col in SITE_COLS.items():
            vals = [_num(r.get(col)) for r in rows.values()]
            if all(v is not None for v in vals):
                offers[site] = round(sum(vals))
        main = rows[rooms[0]]
        best_site = main.get("wtb_site") if isinstance(main.get("wtb_site"), str) else "Booking.com"
        if best_site not in offers:
            best_site = "Booking.com"
        booking_seen = offers.get("Booking.com")
        vs_fair = 100 * (booking_seen / fair_seen - 1) if (fair_seen and booking_seen) else None
        your_fair_seen = fair_seen * cut if fair_seen else None
        vs_your_fair = 100 * (booking_seen / your_fair_seen - 1) if (your_fair_seen and booking_seen) else None
        # this town's limits (price_margins.csv): the dearest / cheapest 1 in 10 prices against the fair price
        limits = data.limits.for_town(hotel_town(data, hid))
        price_yours = offers[best_site] * factor
        # Christmas / New Year: compulsory charges the hotel adds (its fine print; festive.py) are part of the true
        # cost, so the label compares the price WITH them to the fair price
        fest = data.festive.for_stay(hid, check_in, nights, rooms, main.get("meal_plan")) \
            if (check_in and getattr(data, "festive", None) is not None and data.festive.loaded) else None
        added_night = (fest["added_lkr"] / max(int(nights or 1), 1)) if (fest and fest["added_lkr"]) else 0.0
        vs_true = vs_your_fair
        if added_night and your_fair_seen and booking_seen:
            vs_true = 100 * ((booking_seen * factor + added_night) / (your_fair_seen * factor) - 1)
        overpriced = vs_true is not None and vs_true > limits["looks_high_above_pct"]
        good_value = vs_true is not None and not overpriced and vs_true <= -limits["good_deal_below_pct"]
        out[hid] = {
            "seen_checkin": when,
            "rooms": [{"adults": a, "children": c} for a, c in rows],
            "offers_seen": offers,                                     # per night, all rooms, as collected
            "best_platform": best_site,
            "price_per_night_lkr": int(round(price_yours, -1)),        # best site, moved to your dates
            "date_factor": round(factor, 3),
            "expected_price_lkr": int(round(fair_seen * factor, -1)) if fair_seen else None,
            "your_expected_price_lkr": int(round(fair_seen * cut * factor, -1)) if fair_seen else None,
            "price_vs_fair_pct": round(vs_fair, 1) if vs_fair is not None else None,
            "price_vs_your_fair_pct": round(vs_your_fair, 1) if vs_your_fair is not None else None,
            # with the compulsory Christmas / New Year charges of your stay (None when there are none)
            "festive_charges": fest,
            "price_with_festive_per_night_lkr": int(round(price_yours + added_night, -1)) if added_night else None,
            "price_vs_your_fair_with_festive_pct": round(vs_true, 1) if (added_night and vs_true is not None) else None,
            "price_status": "Potentially Overpriced" if overpriced else "Within Expected Price Range",
            "good_value": good_value,
            "price_limits": limits,                                    # this town's Good deal / Looks high limits
            "what_if": messages,
            "breakdown": breakdown(parts, expected, cut, len(rows)) if (model.ready and expected) else None,
            "caution": few_reviews_caution(review_count(data.hotels.loc[hid])) if (expected and hid in data.hotels.index)
            else None,
            "explanation": explanation_ref(data, hid, main["row_id"], check_in, nights, rooms),
            "where_to_book_advice": main.get("wtb_advice") if isinstance(main.get("wtb_advice"), str) else
            "Book on Booking.com.",
            "where_to_book_notes": main.get("wtb_notes") if isinstance(main.get("wtb_notes"), str) else "",
            "meal_plan": main.get("meal_plan") if isinstance(main.get("meal_plan"), str) else None,
            "free_cancellation": _num(main.get("free_cancellation")),
        }
    return out


# ---------------- step 3: score ----------------
def facility_parts(answers, hid, has, wanted_off, expected, n_rooms):
    """Pool, bar, breakfast, beachfront: Rs and % of the fair price, and what we do with each (same rules as
    personal_fair_price.ipynb). Amounts are shares of the fair price, so the parts add up to it."""
    base = answers.get((hid, "base"))
    parts = []
    for f in settings.PRICED_FACILITIES:
        part = {"facility": f, "has_it": bool(has.get(f)), "status": "absent", "taken_off": False}
        off = answers.get((hid, "off", f))
        if has.get(f) and off is not None and base:
            rs, pct = base - off, 100 * (base - off) / base               # one room, model price
            part["pct"] = round(pct, 1)
            if rs >= settings.WHAT_IF_MIN_RS and pct >= settings.WHAT_IF_MIN_PCT:
                part["lkr"] = int(round((expected if expected else rs * n_rooms) * pct / 100, -2))
                part["status"] = wanted_off.get(f, "kept")
                part["taken_off"] = f in wanted_off
            else:
                part["status"] = "too_small"
        elif has.get(f):
            part["status"] = "unknown"
        parts.append(part)
    return parts


STATUS_TEXT = {"absent": "the hotel doesn't have it",
               "too_small": "too small to be sure (under Rs 1,000 or 5%): not shown, it stays in everything else",
               "not_needed": "you don't need it: taken off your fair price",
               "not_there": "reviews say it is not there now: taken off your fair price",
               "kept": "you may use it: it stays in your fair price",
               "unknown": "the price model is not loaded"}


def breakdown(parts, expected, cut, n_rooms):
    """The fair price (all rooms, a night, your dates) split into the facilities and everything else."""
    fair = int(round(expected, -1))                          # same rounding as expected_price_lkr
    shown = [p for p in parts if "lkr" in p]
    rest = fair - sum(p["lkr"] for p in shown)
    return {
        "fair_price_lkr": fair,
        "your_fair_price_lkr": int(round(expected * cut, -1)),  # same as your_expected_price_lkr
        "parts": [dict(p, text=STATUS_TEXT[p["status"]],
                       pct_of_fair=round(100 * p["lkr"] / fair, 1) if "lkr" in p and fair else None) for p in parts],
        "everything_else_lkr": rest, "everything_else_pct": round(100 * rest / fair, 1) if fair else None,
        "per": "a night, " + ("all rooms, " if n_rooms > 1 else "") + "taxes included",
        "note": "About how much of the fair price is for each facility (the price model's what-if, rounded to Rs 100). "
                "Only these 4 facilities can be priced: for the other 10 we tested (spa, gym, air conditioning, "
                "airport shuttle, ...) the model can't tell their cost apart from the type of hotel.",
    }


def explanation_ref(data, hid, row_id, check_in, nights, rooms):
    """Where to get the SHAP explanation of this fair price (it takes 5-20 s, so it is made only on request)."""
    model, name, label = data.unseen_model(row_id) if data.model is not None else (None, None, "no price model")
    q = {"row_id": int(row_id)}
    if check_in:
        q.update({"check_in": check_in.isoformat(), "nights": nights or 2})
    return {"available": model is not None, "model": label if model is not None else None,
            "reason": None if model is not None else label,
            "for": "one room" + (f" (your stay is priced as {len(rooms)} rooms)" if len(rooms) > 1 else ""),
            "url": f"/hotels/{hid}/price-explanation?{urlencode(q)}"}


def interest_value(interest, h, check, c1):
    if interest in ("beach", "surfing"):
        return settings.MATCH_VALUE[check["beach"]["status"]]
    if interest == "nightlife":
        near = (_num(h.get("km_from_town_centre")) or 99) <= 1.5
        return 1.0 if (near or (_num(h.get("has_bar")) or 0) == 1) else 0.0
    if interest == "food":
        if c1 and (c1.get("aspect_scores") or {}).get("food") is not None:
            return c1["aspect_scores"]["food"] / 5
        return 1.0 if (_num(h.get("has_restaurant")) or 0) == 1 else 0.5
    if interest in ("nature", "hiking", "tea_country"):
        return settings.MATCH_VALUE[check["nature"]["status"]]
    return None            # wildlife, culture, religious: places to visit (Component 3 plans those)


def score_hotel(h, check, price, c1, wishes, interests, far_town=False):
    parts = {}
    if wishes:
        w = {k: settings.IMPORTANCE_WEIGHT.get(v, 2) for k, v in wishes.items()}
        got = {}
        for k in w:
            status = check[k]["status"]
            if k == "breakfast" and price.get("meal_plan") == "breakfast":
                status = "yes"
            got[k] = settings.MATCH_VALUE[status]
        parts["wishes"] = sum(w[k] * got[k] for k in w) / sum(w.values())
    opinion = c1_quality(c1)                # Component 1: aspect scores from trusted reviews, 10-point scale
    rating = _num(h.get("page_rating"))
    parts["quality"] = (opinion / 10) if opinion is not None else (rating / 10 if rating is not None else 0.6)
    pct = price.get("price_vs_your_fair_with_festive_pct")
    pct = pct if pct is not None else price.get("price_vs_your_fair_pct")
    # 0.5 = fair price. The price model's typical error is about 26%, and a very big "saving" is more often a
    # smaller room or a data error, so the bonus stops at 30% below the fair price (0.75); 60% above -> 0
    parts["value"] = float(0.5 - np.clip(pct, -30, 60) / 120) if pct is not None else 0.5
    vals = [v for v in (interest_value(i, h, check, c1) for i in interests) if v is not None]
    if vals:
        parts["interests"] = sum(vals) / len(vals)
    if far_town:        # town not in our data: hotels closer to the town the tourist asked for are better
        parts["distance"] = float(np.clip(1 - (_num(h.get("km_from_town")) or 0) / settings.SEARCH_RADIUS_KM[-1],
                                          0, 1))
    weights = {k: settings.SCORE_WEIGHTS[k] for k in parts}
    total = sum(weights[k] * parts[k] for k in parts) / sum(weights.values())
    return round(total, 3), {k: round(v, 3) for k, v in parts.items()}


def quality_info(h, c1, c1_source):
    """What the "quality" part of the score is based on (for the answer and the hotel card)."""
    opinion, rating = c1_quality(c1), _num(h.get("page_rating"))
    dummy = "DUMMY" in str(c1_source)
    info = {"rating": opinion if opinion is not None else rating,
            "source": ("component_1_dummy" if dummy else "component_1") if opinion is not None
            else ("booking_com" if rating is not None else None),
            "booking_com_rating": rating,
            "trusted_reviews": (c1 or {}).get("trusted_reviews"),
            "suspicious_reviews_left_out": (c1 or {}).get("suspicious_reviews")}
    return info


def few_trusted_words(c1):
    """Why Component 1's opinion is not used: too few trusted reviews (" (Component 1 has only 4 trusted reviews for
    it)"). With none trusted, say what happened to the reviews (9 Dec 2026: "only 0 trusted reviews" read oddly)."""
    n, sus = int(_num(c1.get("trusted_reviews")) or 0), int(_num(c1.get("suspicious_reviews")) or 0)
    if n == 0 and sus == 1:
        return " (Component 1 left out its only review as suspicious)"
    if n == 0 and sus > 1:
        return f" (Component 1 left out all {sus} of its reviews as suspicious)"
    if n == 0:
        return " (Component 1 has no trusted reviews for it yet)"
    return f" (Component 1 has only {n} trusted review{'' if n == 1 else 's'} for it)"


def quality_sentence(h, c1, c1_source):
    q = quality_info(h, c1, c1_source)
    if q["source"] == "component_1_dummy":
        return f"Guests' opinion {q['rating']:.1f}/10 [DUMMY review score]."
    if q["source"] == "component_1":
        n, sus = q["trusted_reviews"], q["suspicious_reviews_left_out"]
        counts = (f" from {n:.0f} trusted reviews" + (f"; {sus:.0f} left out as suspicious" if sus else "")
                  if n is not None else "")
        return f"Guests' opinion {q['rating']:.1f}/10 (Component 1{counts})."
    why = ""
    if c1 and c1.get("trusted_reviews") is not None and "DUMMY" not in str(c1_source):
        why = few_trusted_words(c1)
    elif not c1 and "DUMMY" not in str(c1_source):
        why = " (no Component 1 reviews for this hotel yet)"
    if q["source"] == "booking_com":
        return f"Booking.com rating {q['rating']:.1f}/10{why}."
    return f"No guest rating yet{why}."


# ---------------- step 4: explanation ----------------
def explain(h, check, price, must, must_status, wishes, c1, c1_source, budget_max, check_in):
    s = []
    if must:
        ok = []
        for m in must:
            if m == "budget":
                if price.get("price_with_festive_per_night_lkr"):
                    ok.append(f"under your {_rs(budget_max)} a night (about Rs "
                              f"{price['price_with_festive_per_night_lkr']:,} with the compulsory Christmas / New "
                              "Year charges)")
                else:
                    ok.append(f"under your {_rs(budget_max)} a night (about Rs {price['price_per_night_lkr']:,})")
            elif must_status[m] == "yes":
                ok.append(NICE_NAME[m] + (f" ({check[m]['why']})" if m == "near_hospital" else ""))
        unsure = [NICE_NAME[m] for m in must if must_status.get(m) == "not sure"]
        if ok:
            s.append("Has your must-haves: " + "; ".join(ok) + ".")
        if unsure:
            s.append("NOT CONFIRMED: " + ", ".join(unsure) + " (no information) - ask the hotel before booking.")
    good = [NICE_NAME[k] + (" (reviews agree)" if check[k]["reviews"] == "confirmed" else "")
            for k in wishes if check[k]["status"] == "yes"]
    bad = [f"{NICE_NAME[k]}: {check[k]['why']}" for k in wishes if check[k]["status"] == "no"]
    unsure = [NICE_NAME[k] for k in wishes if check[k]["status"] == "not sure"]
    if good:
        s.append("Has " + ", ".join(good) + ".")
    if bad:
        s.append("Missing " + "; ".join(bad) + ".")
    if unsure:
        s.append("Not sure about " + ", ".join(unsure) + ".")
    s.append(quality_sentence(h, c1, c1_source))
    if price.get("expected_price_lkr"):
        pct = price["price_vs_your_fair_pct"]
        for_you = " for you" if price["what_if"] else ""
        general = price["price_vs_fair_pct"]
        lim = price.get("price_limits") or {"looks_high_above_pct": settings.OVERPRICED_PCT,
                                            "good_deal_below_pct": settings.OVERPRICED_PCT, "place": None}
        high_note = (f" In {lim['place']}, the dearest 1 in 10 prices are {lim['looks_high_above_pct']:.0f}% or more "
                     "above the fair price." if lim["place"] else "")
        low_note = (f" In {lim['place']}, the cheapest 1 in 10 prices are {lim['good_deal_below_pct']:.0f}% or more "
                    "below the fair price." if lim["place"] else "")
        festive_pct = price.get("price_vs_your_fair_with_festive_pct")
        if festive_pct is not None and price["price_status"] == "Potentially Overpriced" and pct is not None and \
                pct <= lim["looks_high_above_pct"]:
            s.append(f"Overpriced once the compulsory Christmas / New Year charges are added: about {festive_pct:.0f}% "
                     f"above the fair price{for_you} (the room alone: {pct:+.0f}%; fair price about "
                     f"{_rs(price['your_expected_price_lkr'])} a night).{high_note}")
        elif price["price_status"] == "Potentially Overpriced" and general is not None and \
                general <= lim["looks_high_above_pct"]:
            s.append(f"Overpriced for you: the price is fair for most guests ({general:+.0f}%), but about "
                     f"{pct:.0f}% above the fair price for you once we remove what you don't need "
                     f"(about {_rs(price['your_expected_price_lkr'])} a night).{high_note}")
        elif price["price_status"] == "Potentially Overpriced":
            s.append(f"Potentially overpriced: about {pct:.0f}% above the fair price{for_you} "
                     f"(about {_rs(price['your_expected_price_lkr'])} a night).{high_note}")
        elif price.get("good_value") and festive_pct is not None:
            s.append(f"Good value even with the compulsory Christmas / New Year charges: about {-festive_pct:.0f}% "
                     f"below the fair price{for_you} (about {_rs(price['your_expected_price_lkr'])} a night).{low_note}")
        elif price.get("good_value"):
            s.append(f"Good value: about {-pct:.0f}% below the fair price{for_you} "
                     f"(about {_rs(price['your_expected_price_lkr'])} a night)" +
                     (" - unusually low, check the room type before booking." if pct <= -50 else ".") + low_note)
        else:
            s.append(f"Price is within the expected range (fair price about "
                     f"{_rs(price['your_expected_price_lkr'] or price['expected_price_lkr'])} a night).")
        if price.get("caution"):
            s.append(price["caution"])
    s.extend(price["what_if"])
    if check_in and price["seen_checkin"]:
        seen = date.fromisoformat(price["seen_checkin"])
        change = 100 * (price["date_factor"] - 1)
        if seen != check_in and abs(change) >= 5:
            s.append(f"Prices were collected for check-in {nice_date(seen)}; for your dates the price "
                     f"model expects about {abs(change):.0f}% {'more' if change > 0 else 'less'}.")
    s.append(price["where_to_book_advice"])
    return " ".join(s)


# ---------------- floods / landslides / storms in the hotel's district (free-cancellation advice) ----------------
def _disaster_risk(data, h, town, check_in):
    """The hotel's district record for the check-in month, or None (no dates, district unknown, no table)."""
    risk = getattr(data, "disaster_risk", None)
    if risk is None or not risk.loaded or not check_in:
        return None
    district = risk.district_of(h.get("district"), h.get("town") or town)
    return risk.for_month(district, check_in.month)


# ---------------- SLTDA registration ----------------
def _verdict(price):
    """Overpriced or not (the price check's own two answers)."""
    return "potentially overpriced" if price["price_status"] == "Potentially Overpriced" else "not overpriced"


def registered_nearby(item, pool, top_k_ids, registration):
    """The cheapest hotel within REGISTERED_NEARBY_KM that is registered (valid licence) and meets every must-have
    (a "Potentially Overpriced" one only if there is no other); None if there is none.
    `pool` = the town's hotels that meet the must-haves (scored, priced).
    Why the cheapest (experiments/registration_check.py, November data, 763 hotels): the best-scored registered
    hotel cost a median 62% more a night, the cheapest 30% more, with a page rating only 0.3 points lower."""
    h = item["h"]
    lat, lon = _num(h.get("latitude")), _num(h.get("longitude"))
    if lat is None or lon is None:
        return None
    found = []
    for other in pool:
        if other is item or other["check"]["registered"]["status"] != "yes" or \
                not all(v == "yes" for v in other["must_status"].values()):
            continue
        olat, olon = _num(other["h"].get("latitude")), _num(other["h"].get("longitude"))
        if olat is None or olon is None:
            continue
        d = float(km(lat, lon, olat, olon))
        if d <= settings.REGISTERED_NEARBY_KM:
            found.append((other, d))
    if not found:
        return None
    fair = [f for f in found if f[0]["price"]["price_status"] != "Potentially Overpriced"] or found
    other, d = min(fair, key=lambda f: (f[0]["price"]["price_per_night_lkr"], f[1]))
    p, mine = other["price"], item["price"]["price_per_night_lkr"]
    diff = p["price_per_night_lkr"] - mine
    rank = top_k_ids.index(other["hotel_id"]) + 1 if other["hotel_id"] in top_k_ids else None
    sentence = (f"Registered option nearby: {other['h'].get('hotel_name')}" + (f" (number {rank} in this list)" if rank
                                                                                else "")
                + f", {d:.1f} km away, about {_rs(p['price_per_night_lkr'])} a night ("
                + (f"{_rs(abs(diff))} {'more' if diff > 0 else 'less'}" if abs(diff) >= 50 else "about the same")
                + f") - {_verdict(p)}.")
    return {"hotel_id": other["hotel_id"], "name": other["h"].get("hotel_name"), "km_away": round(d, 1),
            "rank_in_list": rank, "price_per_night_lkr": p["price_per_night_lkr"], "extra_per_night_lkr": diff,
            "price_status": p["price_status"], "good_value": p.get("good_value"),
            "price_vs_your_fair_pct": p.get("price_vs_your_fair_pct"),
            "registration_number": registration.for_hotel(other["hotel_id"])["registration_number"],
            "sentence": sentence}


def registration_sentences(data, reg, nearby):
    """What the explanation says about the SLTDA register (nothing if no registration file is loaded).
    No price warning: in the November data "Potentially Overpriced" is no more common at registered hotels than at
    the others (9.0% vs 10.1%), so being registered or not says nothing about the price verdict."""
    if not data.registration.loaded:
        return ""
    return " " + " ".join([reg["sentence"]] + ([nearby["sentence"]] if nearby else []))


# ---------------- live Booking.com search: needed? ----------------
def live_search_needed(data, town, cand, confirmed, top_k):
    """True when our CSV data cannot give top_k good hotels for this town (see live/search.py)."""
    if not settings.live_enabled():
        return False, ""
    if not len(cand):
        return True, f"We have no hotels near {town} in our data."
    if data.towns.data_town(town) is None:
        near = [c for c in confirmed if (_num(c["h"].get("km_from_town")) or 0) <= settings.LIVE_NEAR_KM]
        if len(near) < top_k:
            return True, (f"{town} is not one of our data towns and only {len(near)} hotel"
                          f"{'' if len(near) == 1 else 's'} in our data within {settings.LIVE_NEAR_KM} km meet "
                          "everything you asked for.")
    if len(confirmed) < top_k:
        return True, (f"Only {len(confirmed)} hotel{'' if len(confirmed) == 1 else 's'} in our data meet"
                      f"{'s' if len(confirmed) == 1 else ''} every must-have.")
    return False, ""


def found_live(data, hotel_id):
    when = data.live_found.get(hotel_id)
    return {"on": "Booking.com", "date": str(when)[:10]} if when else None


def live_sentence(data, hotel_id, price, check_in):
    when = data.live_found.get(hotel_id)
    if not when:
        return ""
    exact = check_in and price.get("seen_checkin") == check_in.isoformat()
    return (f" Found live on Booking.com on {nice_date(str(when)[:10])} and saved to our data" +
            ("; the price is for your exact dates." if exact else "."))


def ask_c1_for_reviews(data, results, c1):
    """Recommended hotels without a Component 1 record: Component 1 collects and checks their reviews in the
    background, for the next request (src/c2/live/reviews.py). The answer says so for each of these hotels
    ("review_collection" + one sentence). Also adds the export's new hotels to Component 1's hotel list, once.
    Only when C2 reads Component 1's own export file (the file the live update changes)."""
    if getattr(c1, "by_id", None) is None or getattr(data, "live_dir", None) is None:
        return
    from .live.reviews import HOTEL_COLUMNS, answer_for, get_collector
    collector = get_collector(data.live_dir)
    if collector is None:
        return
    if getattr(data, "clean_dir", None) is not None:
        collector.sync_hotels(Path(data.clean_dir) / "hotels_booking.csv")
    missing = [h for r in results for h in r["ranked_hotels"] if h.get("c1") is None]
    asked, ask = set(), []
    for h in sorted(missing, key=lambda x: x["rank"]):          # the best-ranked hotels first (all towns)
        hid = h["hotel_id"]
        if hid in asked or hid not in data.hotels.index:
            continue
        asked.add(hid)
        row = data.hotels.loc[hid]
        ask.append((hid, {c: ("" if row[c] != row[c] else row[c]) for c in HOTEL_COLUMNS if c in row.index}))
    states = collector.ask(ask)
    for h in missing:
        answer = answer_for(states.get(h["hotel_id"]))
        h["review_collection"] = answer
        if answer:
            h["explanation"] = h["explanation"] + " " + answer["sentence"]


# ---------------- the whole pipeline ----------------
def recommend(request, top_k=5, today=None, data=None, c1=None):
    """request = the NLP output (Output 1 format). Returns the ranked hotels for every stay_in town."""
    data = data or get_data()
    c1 = c1 or make_c1(data.hotels)
    today = date.fromisoformat(today) if isinstance(today, str) else (today or date.today())
    trip, hotel = request.get("trip", {}), request.get("hotel", {})
    check_in = date.fromisoformat(trip["check_in"]) if trip.get("check_in") else None
    nights = trip.get("nights")
    must = [m for m in hotel.get("must", []) if m == "budget" or m in NICE_NAME]
    hill_must = "flat_ground" not in must
    must = health_musts(request.get("health"), must, getattr(data, "hills_loaded", False))   # Gap 5: steep hills
    hill_must = hill_must and "flat_ground" in must
    wishes = {k: v for k, v in (hotel.get("wishes") or {}).items() if k in NICE_NAME and k not in must}
    not_needed = [f for f in request.get("not_needed", []) if f in WHAT_IF_MESSAGES]
    for f in not_needed:                                    # "don't need breakfast" wins over a breakfast wish
        wishes.pop({"beachfront": "beach"}.get(f, f), None)
    interests = request.get("interests", [])
    budget_max = hotel.get("budget_max_lkr")
    rooms, room_notes = room_plan(trip.get("adults"), trip.get("children"))
    adults = trip.get("adults") or 2
    children = trip.get("children") or 0

    towns = trip.get("stay_in") or []
    results = []
    for town in towns:
        notes = list(room_notes)
        if hill_must:
            notes.append("Because of walking difficulty, age or a wheelchair, hotels on a steep hillside are left out "
                         f"(ground slope {settings.STEEP_MIN_SLOPE_PCT:g}% or more around the hotel).")
        cand, note = find_hotels(data, town, top_k)
        if note:
            notes.append(note)
        if not check_in:
            notes.append("No dates given: typical prices are shown.")
        c1_cache = {hid: c1.get(hid) for hid in cand.index}
        checks = {hid: check_features(cand.loc[hid], c1_cache[hid]) for hid in cand.index}
        for hid in cand.index:                      # the SLTDA register: yes only with a valid licence
            checks[hid]["registered"] = data.registration.check(hid, today)
        prices = price_hotels(data, cand, rooms, check_in, nights, today, not_needed, checks)

        removed = {"no reliable price for your group": int(len(cand) - len(prices))}
        confirmed, unsure = [], []
        for hid, price in prices.items():
            h, check = cand.loc[hid], checks[hid]
            must_status = {}
            for m in must:
                if m == "budget":                   # with the compulsory Christmas / New Year charges, if any
                    night = price.get("price_with_festive_per_night_lkr") or price["price_per_night_lkr"]
                    must_status[m] = "yes" if (budget_max and night <= budget_max) else "no"
                else:
                    must_status[m] = check[m]["status"]
            failed = [m for m in must if must_status[m] == "no"]
            if failed:
                for m in failed:
                    removed[f"must-have '{m}' not met"] = removed.get(f"must-have '{m}' not met", 0) + 1
                continue
            score, parts = score_hotel(h, check, price, c1_cache[hid], wishes, interests,
                                       far_town=data.towns.data_town(town) is None)
            item = {"hotel_id": hid, "h": h, "check": check, "price": price, "score": score, "parts": parts,
                    "must_status": must_status, "c1": c1_cache[hid]}
            (unsure if any(v == "not sure" for v in must_status.values()) else confirmed).append(item)
        confirmed.sort(key=lambda x: -x["score"])
        unsure.sort(key=lambda x: -x["score"])
        # a live search cannot find registered hotels (new hotels are not in the SLTDA check), so hotels that miss
        # only the "registered" must-have count as found here
        only_register = [it for it in unsure if all(v != "not sure" or m == "registered"
                                                    for m, v in it["must_status"].items())]
        live_needed, live_why = live_search_needed(data, town, cand, confirmed + only_register, top_k)
        if "registered" in must:
            notes.append(f"Registered with SLTDA (licence valid) and meeting your other must-haves: {len(confirmed)} "
                         f"hotel{'' if len(confirmed) == 1 else 's'} here.")
        chosen = confirmed[:top_k]
        if len(chosen) < top_k and unsure:
            chosen += unsure[:top_k - len(chosen)]
            notes.append("Some must-haves could not be confirmed for the last hotels in the list (marked "
                         "NOT CONFIRMED).")

        ranked = []
        chosen_ids = [it["hotel_id"] for it in chosen]
        for rank, it in enumerate(chosen, 1):
            h, price, check = it["h"], it["price"], it["check"]
            reg = data.registration.for_hotel(it["hotel_id"], today)
            nearby = registered_nearby(it, confirmed + unsure, chosen_ids, data.registration) \
                if (data.registration.loaded and reg["status"] != "valid") else None
            total = price["price_per_night_lkr"] * nights if nights else None
            if total is not None and price.get("festive_charges"):
                total += price["festive_charges"]["added_lkr"]           # compulsory gala dinners etc.
            budget_total = trip.get("budget_total_lkr")
            links = booking_links(data, it["hotel_id"], check_in, nights, adults, children, len(rooms))
            ranked.append({
                "hotel_id": it["hotel_id"], "name": h.get("hotel_name"), "rank": rank, "score": it["score"],
                "score_parts": it["parts"], "town": h.get("destination_cluster"),
                "latitude": _num(h.get("latitude")), "longitude": _num(h.get("longitude")),
                "km_from_town": _num(h.get("km_from_town")),
                "musts_confirmed": all(v == "yes" for v in it["must_status"].values()),
                "must_check": it["must_status"],
                "feature_checks": {k: v for k, v in check.items() if k in must or k in wishes},
                "nearest_hospital": hospital_info(h),           # emergency unit, by road (hospitals.py)
                "hills": hill_info(h),                          # height and steepness (hills.py)
                "price": price, "nights": nights, "total_hotel_cost_lkr": total,
                "budget_left_lkr": (budget_total - total) if (budget_total and total) else None,
                "booking_url": links.get(price["best_platform"]) or next(iter(links.values()), None),
                "links": links,
                "free_cancellation": cancellation_advice(          # Gap 6: the extra in rupees, from room tables
                    check_in, today, trip.get("dates_fixed"), town, price["free_cancellation"],
                    price["price_per_night_lkr"], data.cancel_costs.for_hotel(it["hotel_id"], h.get("town") or town),
                    _disaster_risk(data, h, town, check_in)),
                "c1": it["c1"],
                "quality": quality_info(h, it["c1"], c1.source),   # what the "quality" part of the score is based on
                "found_live": found_live(data, it["hotel_id"]),
                "photos": data.photos.get(it["hotel_id"], [])[:settings.PHOTOS_PER_HOTEL],
                "registration": reg,                    # the SLTDA register (registration.py)
                "registered_nearby": nearby,            # only for a hotel that is not confirmed in it
                "explanation": explain(h, check, price, must, it["must_status"], wishes, it["c1"], c1.source,
                                       budget_max, check_in) + registration_sentences(data, reg, nearby)
                + "".join(" " + t for t in ((price.get("festive_charges") or {}).get("sentences") or []))
                + live_sentence(data, it["hotel_id"], price, check_in),
            })
        results.append({"town": town, "hotels_considered": int(len(cand)), "removed": removed,
                        "with_price": len(prices), "meet_all_musts": len(confirmed),
                        "musts_not_sure": len(unsure),
                        "live_search": {"needed": live_needed, "reason": live_why},
                        "ranked_hotels": ranked, "notes": notes})
    ask_c1_for_reviews(data, results, c1)
    return {"results": results, "c1_source": c1.source, "data_notes": data.notes,
            "price_model_used": data.model is not None,
            "prices_collected": getattr(data, "prices_collected", settings.PRICES_COLLECTED),
            "data_version": getattr(data, "version", None)}