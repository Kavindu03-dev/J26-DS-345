"""
The event of a stay (Christmas, New Year's Eve, Vesak ...) the way THE WEEKLY MODEL learned it.

The weekly model (hotel-price-weekly) has two event inputs, both from the scraper's own event calendar
(scraper/config/event_calendar.py, every year's dates, Poya days from the official list):
    event_name     the event a 2-night stay starting on the check-in day shares a night with, or "none"
    is_event_date  1 when event_name is not "none"
pipeline/c2_export.py saves that calendar day by day as event_calendar.csv in each weekly export, so C2 gives the
model exactly the names it learned (for the prices collected and for the tourist's own dates).

The November and September models have no event_name; their is_event_date rule stays settings.EVENT_WINDOWS (any
night of the stay in an event window). Without event_calendar.csv nothing here is used.
"""
from datetime import date

import pandas as pd


class EventCalendar:
    def __init__(self, path=None):
        self.path, self.days, self.note = path, {}, None
        if path is None:
            return
        try:
            t = pd.read_csv(path, dtype=str).fillna("none")
            self.days = dict(zip(t["date"], t["event_name"]))
            first, last = min(self.days), max(self.days)
            self.note = f"Event calendar of the weekly model: {first} to {last} ({path})."
        except (OSError, KeyError, ValueError):
            self.days = {}

    @property
    def loaded(self):
        return bool(self.days)

    def name(self, check_in: date) -> str:
        """The event of a stay starting on check_in ('none' if none, or if the day is not in the calendar)."""
        return self.days.get(check_in.isoformat(), "none")

    def columns(self, check_in: date) -> dict:
        """The weekly model's two event inputs for a stay starting on check_in."""
        name = self.name(check_in)
        return {"event_name": name, "is_event_date": int(name != "none")}
