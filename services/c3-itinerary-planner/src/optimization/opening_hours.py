"""Conservative parser for the simple weekly OSM opening_hours subset used by C3."""

from dataclasses import dataclass
from datetime import date
import math
from numbers import Real
import re


DAY_ORDER = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
DAY_INDEX = {day: index for index, day in enumerate(DAY_ORDER)}
DAY_TOKEN = r"Mo|Tu|We|Th|Fr|Sa|Su"
TIME_TOKEN = r"(?:[01]?\d|2[0-3]):[0-5]\d|24:00"
INTERVAL_RE = re.compile(rf"^({TIME_TOKEN})-({TIME_TOKEN})$")


@dataclass(frozen=True)
class OpeningHours:
    status: str
    interval: tuple[int, int] | None
    raw: str | None
    reason: str | None = None


def _unknown(raw, reason):
    return OpeningHours("unknown", None, raw, reason)


def _parse_clock(value: str, *, end: bool = False) -> int | None:
    hour, minute = (int(part) for part in value.split(":"))
    if minute >= 60 or hour > 24 or (hour == 24 and (minute != 0 or not end)):
        return None
    return hour * 60 + minute


def _parse_days(spec: str) -> set[int] | None:
    days: set[int] = set()
    for part in (item.strip() for item in spec.split(",")):
        match = re.fullmatch(rf"({DAY_TOKEN})(?:-({DAY_TOKEN}))?", part)
        if not match:
            return None
        start = DAY_INDEX[match.group(1)]
        if match.group(2) is None:
            days.add(start)
            continue
        finish = DAY_INDEX[match.group(2)]
        current = start
        while True:
            days.add(current)
            if current == finish:
                break
            current = (current + 1) % 7
    return days


def parse_opening_hours(value, visit_date: date | None) -> OpeningHours:
    """Return known-open/closed only for a single, clock-based interval.

    Sunrise/sunset, public-holiday rules, overnight intervals, multiple daily
    intervals, malformed data, and absent dates for weekday rules remain unknown.
    """
    if value is None or (isinstance(value, Real) and math.isnan(float(value))):
        return _unknown(None, "opening_hours is absent")
    raw = str(value).strip()
    if not raw:
        return _unknown(None, "opening_hours is absent")
    if raw == "24/7":
        return OpeningHours("known_open", (0, 1440), raw)
    if re.search(r"sunrise|sunset|PH|SH", raw, flags=re.IGNORECASE):
        return _unknown(raw, "sunrise/sunset and holiday rules are not evaluated")

    clauses = [clause.strip() for clause in raw.split(";") if clause.strip()]
    rules = []
    has_day_scope = False
    for clause in clauses:
        day_match = re.match(rf"^((?:{DAY_TOKEN})(?:\s*,\s*(?:{DAY_TOKEN}))*(?:\s*-\s*(?:{DAY_TOKEN}))?(?:\s*,\s*(?:{DAY_TOKEN})(?:\s*-\s*(?:{DAY_TOKEN}))?)*)\s+(.+)$", clause)
        if day_match:
            day_spec, body = day_match.groups()
            selected_days = _parse_days(re.sub(r"\s+", "", day_spec))
            if selected_days is None:
                return _unknown(raw, "weekday rule is malformed")
            has_day_scope = True
        else:
            selected_days, body = set(range(7)), clause
        body = body.strip()
        if body.lower() in {"off", "closed"}:
            rules.append((selected_days, "closed", None))
            continue
        interval_match = INTERVAL_RE.fullmatch(body)
        if not interval_match:
            return _unknown(raw, "opening_hours syntax is outside the supported clock-time subset")
        start = _parse_clock(interval_match.group(1))
        end = _parse_clock(interval_match.group(2), end=True)
        if start is None or end is None or end <= start:
            return _unknown(raw, "invalid or overnight opening interval is unsupported")
        rules.append((selected_days, "open", (start, end)))

    if not rules:
        return _unknown(raw, "opening_hours contains no supported rules")
    if visit_date is None and has_day_scope:
        return _unknown(raw, "trip date is required to evaluate weekday opening hours")
    weekday = visit_date.weekday() if visit_date else None  # Python: Monday is zero.
    applicable = [rule for rule in rules if weekday is None or weekday in rule[0]]
    if not applicable:
        return OpeningHours("known_closed", None, raw, "no opening rule applies on this weekday")
    if len(applicable) != 1:
        return _unknown(raw, "multiple or overlapping daily rules are unsupported")
    _, kind, interval = applicable[0]
    if kind == "closed":
        return OpeningHours("known_closed", None, raw, "closed on this weekday")
    return OpeningHours("known_open", interval, raw)
