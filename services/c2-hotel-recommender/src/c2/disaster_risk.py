"""
How often floods, landslides and storms have hit a district in a month (DesInventar, the national disaster database).

reference/disaster_risk_district_month.csv is made by experiments/build_disaster_risk.py: for each of the 25 districts
and 12 months, in how many of the years 2000-2025 that district-month was disrupted (1,000+ people affected, anyone
killed or missing, or 50+ houses damaged by floods, landslides or storms). "high" = 1 year in 4 or more.

Used by the free-cancellation advice (pricing.cancellation_advice) instead of the rough rainy months: the reason to
keep a booking flexible is then a fact about the hotel's own district ("floods, landslides or storms hit Kandy district
in November in 9 of the 26 years 2000-2025"). Back-test (built on 2000-2019, checked on 2020-2025): flagged
district-months were disrupted 40.8% of the time, the others 15.2%; the old rainy months 37.6% vs 12.4%.
"""
from pathlib import Path

import pandas as pd

DEFAULT = Path(__file__).with_name("reference") / "disaster_risk_district_month.csv"
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


class DisasterRisk:
    def __init__(self, path=DEFAULT, town_district=None):
        """town_district: {town: district} for hotels whose district is unknown (e.g. found by the live search)."""
        self.path = Path(path) if path else None
        self.rows, self.period = {}, None
        self.town_district = dict(town_district or {})
        if self.path is None or not self.path.exists():
            self.note = "No flood / landslide records: the free-cancellation advice uses the rough rainy months."
            return
        try:
            t = pd.read_csv(self.path)
            for r in t.to_dict("records"):
                self.rows[(str(r["district"]), int(r["month"]))] = r
            self.period = str(t.period.iloc[0]) if "period" in t and len(t) else None
            self.note = (f"Floods, landslides and storms by district and month from {self.path.name} "
                         f"({self.period}, {int(t.high.sum())} of {len(t)} district-months hit in 1 year in 4 or more).")
        except Exception as e:                       # a broken file must not stop the service
            self.rows = {}
            self.note = f"{self.path} could not be read ({type(e).__name__}): rough rainy months used."

    @property
    def loaded(self):
        return bool(self.rows)

    def district_of(self, district=None, town=None):
        if isinstance(district, str) and district.strip():
            return district.strip()
        return self.town_district.get(town)

    def for_month(self, district, month):
        """{'district', 'month', 'years', 'years_hit', 'share', 'high', 'sentence'} or None (district not known)."""
        r = self.rows.get((district, int(month))) if district and month else None
        if r is None:
            return None
        first, last = (self.period or "-").split("-")[0], (self.period or "-").split("-")[-1]
        name = MONTH_NAMES[int(month) - 1]
        sentence = (f"floods, landslides or storms hit {district} district in {name} in {int(r['years_hit'])} of the "
                    f"{int(r['years'])} years {first}-{last}")
        return {"district": district, "month": int(month), "years": int(r["years"]), "years_hit": int(r["years_hit"]),
                "share": float(r["share"]), "high": bool(r["high"]), "sentence": sentence}
