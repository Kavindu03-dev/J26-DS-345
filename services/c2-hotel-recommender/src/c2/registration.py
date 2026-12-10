"""
Is the hotel registered with the Sri Lanka Tourism Development Authority (SLTDA)?

Booking.com never shows it (0 of 2,796 hotels show an SLTDA number), and SLTDA's own website shows the register
but no prices and no recommendations. This joins the two for every hotel Component 2 shows.

The file is hotel_sltda_match_<date>.csv, made by notebooks/sltda_matching.ipynb (hotel_preprocessing folder): every
Booking.com hotel matched by name, place and address against the SLTDA register (srilanka.travel, downloaded by
scraper/sltda_register/collect_sltda_register.py). Columns used: booking_hotel_id, sltda_status, sltda_name,
sltda_category, sltda_stars, sltda_grade, registration_number, licence_valid_till, km_apart, register_date.

The four answers (how they were checked: hand check of 250 hotels, 29 Nov 2026):
    valid        registered, licence valid      the match was right for 98% of "strong" matches
    not_renewed  registered, licence not renewed (SLTDA shows no licence tag)
    possible     a similar name nearby          right only about half the time -> "not confirmed"
    not_found    not in the register            about 6 in 100 are in it under another name -> never "illegal"
    not_checked  hotel not in the file (e.g. found by the live search after the check), or no file
    licence_unknown  registered, but today is after the licence date in our copy of the register (327 of the 351
                 valid licences end on 31 Dec 2026): we cannot see the renewal until the register is downloaded again

As a must-have or wish ("registered"): only "valid" counts as yes; everything else is "not sure" (never "no"),
so an unconfirmed hotel is never removed - it is shown after the confirmed ones, marked.
"""
from datetime import date
from pathlib import Path

import pandas as pd

from .explain import nice_date

LABEL = {"valid": "SLTDA registered", "not_renewed": "SLTDA licence not renewed",
         "possible": "SLTDA: not confirmed", "not_found": "Not found in SLTDA register",
         "not_checked": "SLTDA: not checked", "licence_unknown": "SLTDA registered, licence renewal not checked"}
FROM_FILE = {"registered - licence valid": "valid", "registered - licence not renewed": "not_renewed",
             "possible match - check": "possible", "not found in register": "not_found"}
MISSED_PER_100 = 6          # hand check 29 Nov 2026: about 6 in 100 "not found" hotels are registered under another name


def _text(x):
    if x is None or (isinstance(x, float) and x != x):
        return None
    s = str(x).strip()
    return s or None


def _title(name):
    """'GALLE FACE HOTEL' -> 'Galle Face Hotel' (the register writes names in capitals)."""
    name = _text(name)
    return " ".join(w if any(c.isdigit() for c in w) else w.capitalize() for w in name.split()) if name else None


def _day(today):
    if today is None:
        return date.today().isoformat()
    return today.isoformat() if hasattr(today, "isoformat") else str(today)[:10]


def _class(row):
    """'Guest Houses, grade A' / 'Star Class Hotels, 4 stars' / 'Bungalows'."""
    cat = _text(row.get("sltda_category"))
    stars, grade = _text(row.get("sltda_stars")), _text(row.get("sltda_grade"))
    extra = None
    if stars and stars not in ("0", "0.0"):
        n = stars[:-2] if stars.endswith(".0") else stars
        extra = f"{n} star{'' if n == '1' else 's'}"
    elif grade:
        extra = f"grade {grade}" if len(grade) <= 3 else grade.lower()
    return ", ".join(x for x in (cat, extra) if x) or None


class Registration:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.rows, self.register_date, self.counts = {}, None, {}
        if self.path is None or not self.path.exists():
            self.note = (f"No SLTDA registration file found{f' ({self.path})' if self.path else ''}: hotels show "
                         "'SLTDA: not checked'.")
            return
        try:
            m = pd.read_csv(self.path, dtype={"booking_hotel_id": str, "registration_number": str})
            for r in m.to_dict("records"):
                hid = _text(r.get("booking_hotel_id"))
                if hid:
                    self.rows[hid] = r
            dates = m["register_date"].dropna() if "register_date" in m else []
            self.register_date = str(dates.iloc[0])[:10] if len(dates) else None
            self.counts = {FROM_FILE.get(s, "not_found"): int(n)
                           for s, n in m["sltda_status"].value_counts().items()}
            ends = pd.Series([_text(r.get("licence_valid_till")) for r in self.rows.values()
                              if FROM_FILE.get(_text(r.get("sltda_status"))) == "valid"], dtype=object).dropna()
            first_end = str(ends.min())[:10] if len(ends) else None
            self.note = (f"SLTDA registration for {len(self.rows):,} hotels from {self.path.name}"
                         + (f" (register downloaded {nice_date(self.register_date)})" if self.register_date else "")
                         + f": {self.counts.get('valid', 0):,} registered with a valid licence, "
                         f"{self.counts.get('not_renewed', 0):,} with a licence not renewed, "
                         f"{self.counts.get('possible', 0):,} not confirmed, {self.counts.get('not_found', 0):,} "
                         "not found."
                         + (f" Licences in it start to end on {nice_date(first_end)}: download the register again "
                            "after that." if first_end else ""))
        except Exception as e:                    # a broken file must not stop the service
            self.rows = {}
            self.note = f"{self.path} could not be read ({type(e).__name__}: {str(e)[:100]}): SLTDA not checked."

    @property
    def loaded(self):
        return bool(self.rows)

    def for_hotel(self, hotel_id, today=None):
        """{'status', 'label', 'official_name', 'class', 'registration_number', 'licence_valid_till',
        'km_apart', 'register_date', 'sentence'} for one hotel. today: the day of the search (default: today)."""
        r = self.rows.get(hotel_id)
        status = FROM_FILE.get(_text(r.get("sltda_status")), "not_found") if r is not None else "not_checked"
        out = {"status": status, "label": LABEL[status], "official_name": None, "class": None,
               "registration_number": None, "licence_valid_till": None, "km_apart": None,
               "register_date": self.register_date}
        if r is not None and status != "not_found":
            km = r.get("km_apart")
            out.update({"official_name": _title(r.get("sltda_name")), "class": _class(r),
                        "registration_number": _text(r.get("registration_number")),
                        "licence_valid_till": (_text(r.get("licence_valid_till")) or "")[:10] or None,
                        "km_apart": round(float(km), 1) if km is not None and km == km else None})
        if status == "valid" and out["licence_valid_till"] and _day(today) > out["licence_valid_till"]:
            out["status"], out["label"] = "licence_unknown", LABEL["licence_unknown"]
        out["sentence"] = self.sentence(out)
        return out

    @staticmethod
    def sentence(reg):
        name, cls = reg["official_name"], reg["class"]
        named = f"as {name}" + (f" ({cls})" if cls else "") if name else ""
        till = nice_date(reg["licence_valid_till"]) if reg["licence_valid_till"] else None
        number = f", registration no. {reg['registration_number']}" if reg["registration_number"] else ""
        if reg["status"] == "valid":
            return (f"Registered with the Sri Lanka Tourism Development Authority (SLTDA) {named}"
                    + (f", licence valid until {till}" if till else "") + f"{number}.")
        if reg["status"] == "licence_unknown":
            when = f" is from {nice_date(reg['register_date'])}" if reg["register_date"] else " is older than that"
            return (f"Registered with SLTDA {named}{number}. Its licence ran until {till}, and our copy of the "
                    f"register{when}, so we cannot see yet if it was renewed. Ask the hotel for its current licence.")
        if reg["status"] == "not_renewed":
            return (f"In the SLTDA register {named}{number}, but its licence was not renewed"
                    + (f" (last valid until {till})" if till else "") + ". Ask the hotel about its licence.")
        if reg["status"] == "possible":
            where = f", {reg['km_apart']} km away" if reg["km_apart"] is not None else ""
            return (f"A place with a similar name is in the SLTDA register ({name}{where}), but we could not "
                    "confirm it is this hotel. Ask the hotel for its SLTDA registration number before you book.")
        if reg["status"] == "not_found":
            return (f"Not found in the SLTDA register. Our check misses about {MISSED_PER_100} in 100 registered "
                    "hotels, so this does not mean it is illegal - ask the hotel for its SLTDA registration number "
                    "before you book.")
        return "Not checked against the SLTDA register yet."

    def check(self, hotel_id, today=None):
        """The same shape as features.check_features(): yes only for a valid licence, otherwise not sure."""
        reg = self.for_hotel(hotel_id, today)
        return {"status": "yes" if reg["status"] == "valid" else "not sure", "listing": reg["status"],
                "reviews": "no review information", "why": reg["sentence"]}
