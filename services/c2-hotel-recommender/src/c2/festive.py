"""
Christmas / New Year charges the Booking.com price leaves out (compulsory gala dinners, festive supplements).

Hotels write them in their own words in Booking.com's "The fine print", e.g. Radisson Blu Resort Galle: "Guests
staying over 24th December will be charged an additional mandatory Christmas Gala Dinner charge of USD 126 ... per
person (Children between age 6 to 11 will be charged USD 63 ...)". The cloud pipeline reads that text every day
(hotel-price-weekly, data/fine_print/) and pipeline/gala_charges.py turns it into gala_charges.csv: one row per
hotel, night (12-24 / 12-25 / 12-31) and meal plan, with the status, the amounts and the hotel's own words.

For a stay that covers one of those nights, C2:
  - adds every COMPULSORY charge (and "only extra guests" charges for the 3rd / 4th person in a room) to the true
    cost of the stay - it changes the price label ("good value" can become "overpriced") and the budget check;
  - shows "listed" charges (an amount, not said to be compulsory), "possible", "optional", "included" and
    "compulsory, amount not given" as sentences only (ask the hotel), never as a number in the price.
Amounts in US dollars are turned into rupees with settings.usd_lkr(). Children: the hotel's child price for a
child of settings.CHILD_AGE (or its % of the adult price); with no child price given, children are not counted
(said in the sentence).
"""
from datetime import timedelta

import pandas as pd

from . import settings

NIGHTS = {"12-24": "Christmas Eve (24 Dec)", "12-25": "Christmas Day (25 Dec)", "12-31": "New Year's Eve (31 Dec)"}
ADDED = ("compulsory", "only extra guests")
PLAN_OF_MEAL = {"none": "bb", "breakfast": "bb", "half_board": "hb", "full_board": "hb", "all_inclusive": "hb"}


def _num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _money(value, currency):
    if currency.startswith("USD"):
        return f"USD {value:,.2f}".replace(".00", "")
    return f"Rs {value:,.0f}"


class FestiveCharges:
    def __init__(self, path=None, usd_lkr=None):
        self.path, self.usd_lkr = path, usd_lkr or settings.usd_lkr()
        self.by_hotel, self.note = {}, None
        if path is None:
            self.note = "No gala_charges.csv: Christmas / New Year charges from the hotels' fine print are not checked."
            return
        try:
            t = pd.read_csv(path, dtype={"hotel_id": str, "night": str, "plan": str})
        except (OSError, ValueError):
            self.note = f"gala_charges.csv could not be read ({path}): Christmas / New Year charges are not checked."
            return
        for hid, g in t.groupby("hotel_id"):
            self.by_hotel[hid] = g.to_dict("records")
        compulsory = t[t.status == "compulsory"].hotel_id.nunique()
        self.note = (f"Christmas / New Year charges from {len(self.by_hotel)} hotels' fine print ({compulsory} with a "
                     f"compulsory amount; {path}); US dollars at Rs {self.usd_lkr:,.0f}.")

    @property
    def loaded(self):
        return bool(self.by_hotel)

    def _row(self, rows, night, meal_plan):
        rows = [r for r in rows if r["night"] == night]
        if not rows:
            return None
        plan = PLAN_OF_MEAL.get(meal_plan or "", "bb")
        return next((r for r in rows if r["plan"] == plan), None) or \
            next((r for r in rows if r["plan"] == "any"), None) or rows[0]

    def for_stay(self, hotel_id, check_in, nights, rooms, meal_plan=None):
        """The charges of a stay: {"items": [...], "added_lkr": Rs added to the stay, "sentences": [...]}, or None
        when the stay covers none of the nights or the hotel wrote nothing about them."""
        rows = self.by_hotel.get(hotel_id)
        if not rows or check_in is None:
            return None
        stay = [(check_in + timedelta(days=i)) for i in range(max(int(nights or 1), 1))]
        items = []
        for d in stay:
            r = self._row(rows, f"{d.month:02d}-{d.day:02d}", meal_plan)
            if r is not None:
                items.append(self._item(r, d, rooms))
        if not items:
            return None
        added = sum(i["added_lkr"] or 0 for i in items)
        return {"items": items, "added_lkr": int(round(added, -1)), "usd_lkr": self.usd_lkr,
                "sentences": [i["sentence"] for i in items]}

    def _item(self, r, day, rooms):
        status, cur = r["status"], str(r.get("currency") or "")
        adult, child, pct = _num(r.get("adult")), _num(r.get("child")), _num(r.get("child_pct"))
        lo, hi = _num(r.get("child_age_from")), _num(r.get("child_age_to"))
        kid_ok = lo is None or hi is None or lo <= settings.CHILD_AGE <= hi
        child_price = child if child is not None else (adult * pct / 100 if (adult is not None and pct is not None) else None)
        if not kid_ok:
            child_price = 0.0                       # e.g. "children 0-5 free": the band does not hold our child's age
        night_name = NIGHTS[r["night"]]
        item = {"night": day.isoformat(), "event": night_name, "status": status, "plan": r.get("plan"),
                "currency": cur.rstrip("?"), "currency_assumed": cur.endswith("?"), "adult": adult, "child": child_price, "per": r.get("per") or "person",
                "added_lkr": None, "amount_lkr": None, "notes": r.get("notes") if isinstance(r.get("notes"), str) else "",
                "hotel_says": r.get("evidence") if isinstance(r.get("evidence"), str) else ""}
        if adult is not None:
            adults = sum(a for a, _ in rooms)
            children = sum(c for _, c in rooms)
            if r.get("per") == "room":
                amount = adult * len(rooms)
            elif status == "only extra guests":
                extra_adults = sum(max(0, a - 2) for a, _ in rooms)
                extra_kids = sum(min(c, max(0, a + c - 2)) for a, c in rooms)
                amount = extra_adults * adult + extra_kids * (child_price if child_price is not None else adult)
            else:
                amount = adults * adult + (children * child_price if child_price is not None else 0)
            rate = self.usd_lkr if cur.startswith("USD") else 1.0
            item["amount_lkr"] = int(round(amount * rate, -1))
            if status in ADDED:
                item["added_lkr"] = item["amount_lkr"]
        item["sentence"] = self._sentence(item, rooms)
        return item

    def _sentence(self, i, rooms):
        cur = i["currency"] or "USD"
        who = []
        if i["adult"] is not None:
            who.append(f"{_money(i['adult'], cur)} per {'room' if i['per'] == 'room' else 'adult'}")
        children = sum(c for _, c in rooms)
        if children and i["adult"] is not None:
            who.append(f"{_money(i['child'], cur)} per child" if i["child"] is not None
                       else "no price given for children (ask the hotel)")
        price = ", ".join(who)
        rs = f"about Rs {i['amount_lkr']:,} for your group" if i["amount_lkr"] else ""
        if i.get("currency_assumed"):
            rs += " (the hotel gives no currency: read as US dollars)"
        st = i["status"]
        if st == "compulsory":
            s = f"{i['event']}: the hotel adds a compulsory charge (gala dinner / festive supplement) - {price}: {rs}, " \
                "not in the Booking.com price. It is added to this stay's cost here."
        elif st == "only extra guests":
            s = f"{i['event']}: a compulsory dinner charge for the 3rd and 4th person in a room - {price}" + \
                (f": {rs}, added to this stay's cost here." if i["amount_lkr"] else ": none for your group.")
        elif st == "listed":
            s = f"{i['event']}: the hotel lists a gala dinner at {price} ({rs}) but does not say it is compulsory - " \
                "ask the hotel before you book."
        elif st == "compulsory, no amount":
            s = f"{i['event']}: the hotel says an extra charge (gala dinner / festive supplement) applies but gives no " \
                "amount - ask the hotel; it is not in the Booking.com price."
        elif st == "possible":
            s = f"{i['event']}: the hotel says festive supplements may apply - ask the hotel."
        elif st == "optional":
            s = f"{i['event']}: an optional gala dinner ({price}) - book it only if you want it."
        elif st == "included":
            s = f"{i['event']}: the hotel's gala dinner is included in the room rate."
        else:
            s = f"{i['event']}: the hotel holds a gala / celebration that night and says nothing about a charge - ask " \
                "the hotel."
        if i["notes"]:
            s += f" (Note: {i['notes']}.)"
        return s
