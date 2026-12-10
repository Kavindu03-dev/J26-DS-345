"""
Gap 5 (health): is the hotel on a steep hill? For knee pain, elderly guests and wheelchairs.

One file in C2_EXTRA_DIR, made by experiments/build_hills.py from the free Copernicus height map (30 m):
    hotel_hills.csv    altitude_m, slope_pct (how steep the ground is within 100 m of the hotel), relief_m

"flat_ground" (not on a steep hill) is measured, like near_hospital:
    slope under FLAT_MAX_SLOPE_PCT (10%)       -> yes        gentle ground around the hotel
    FLAT_MAX_SLOPE_PCT .. STEEP_MIN_SLOPE_PCT  -> not sure   some slope
    STEEP_MIN_SLOPE_PCT (15%) and more         -> no         on a steep hillside
Trusted reviews (Component 1) that say "steep hill" / "many steps" can still turn a yes into a no.

Why these numbers (experiments/hills_review_check.py, 301 hotels with 10,587 trusted reviews): guests mention a
steep hill, a climb or many steps in 0.5% of the reviews of hotels under 5% slope, 2.4% at 10-15% and 5.4-6.3% at 15%
and more. Inside the hilly towns too: 2.7% under 10% slope, 4.6-6.6% at 15% and more; shuffling the slopes inside each
town gives a gap this big only 2 times in 100 (p = 0.02).

For a tourist with "mobility", "elderly" or "wheelchair" in health, flat_ground becomes a must-have (only when the
file is there; without it nothing changes). Height above sea level is shown as information only: every hotel is
below about 2,100 m, and the American Heart Association calls places under 2,000 m low altitude.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings

COLUMNS = ["altitude_m", "slope_pct", "relief_m"]
HILL_HEALTH = {"mobility", "elderly", "wheelchair"}


def hill_measures(hotels, extra_dir):
    """(DataFrame with COLUMNS - same index as hotels, NaN where not measured; a note; True if the file was read)."""
    out = pd.DataFrame(np.nan, index=hotels.index, columns=COLUMNS)
    path = Path(extra_dir) / settings.HILLS_FILE
    if not path.is_file():
        return out, f"No {settings.HILLS_FILE}: hills are not checked.", False
    hills = pd.read_csv(path).drop_duplicates("booking_hotel_id").set_index("booking_hotel_id")
    ids = hotels["booking_hotel_id"] if "booking_hotel_id" in hotels else pd.Series(hotels.index, index=hotels.index)
    hit = ids.isin(hills.index)
    for c in COLUMNS:
        if c in hills:
            out.loc[hit, c] = pd.to_numeric(ids[hit].map(hills[c]), errors="coerce").to_numpy()
    note = (f"Hills: height and steepness for {int(hit.sum()):,} hotels ({settings.HILLS_FILE}, Copernicus 30 m "
            f"height map); 'not on a steep hill' = ground slope under {settings.FLAT_MAX_SLOPE_PCT:g}% "
            f"(steep from {settings.STEEP_MIN_SLOPE_PCT:g}%).")
    return out, note, True


def _num(x):
    try:
        x = float(x)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def steepness(slope):
    if slope is None:
        return None
    if slope < settings.FLAT_MAX_SLOPE_PCT:
        return "gentle"
    if slope < settings.STEEP_MIN_SLOPE_PCT:
        return "some slope"
    return "steep"


def flat_ground(h):
    """(status, why) for the feature 'not on a steep hill'."""
    slope = _num(h.get("slope_pct"))
    if slope is None:
        return ("unknown", "the ground around this hotel was not measured")
    alt = _num(h.get("altitude_m"))
    up = f", {alt:,.0f} m above sea level" if alt is not None and alt >= 100 else ""
    kind = steepness(slope)
    if kind == "gentle":
        return ("yes", f"gentle ground around the hotel (slope about {slope:.0f}%{up})")
    if kind == "some slope":
        return ("unknown", f"some slope around the hotel (about {slope:.0f}%{up})")
    return ("no", f"on a steep hillside (the ground slopes about {slope:.0f}%{up}); expect steps or a steep road")


def hill_info(h):
    """What an answer says about the ground around one hotel."""
    slope, alt = _num(h.get("slope_pct")), _num(h.get("altitude_m"))
    return {"altitude_m": None if alt is None else round(alt), "slope_pct": None if slope is None else round(slope, 1),
            "steepness": steepness(slope)}


def health_musts(health, must, hills_loaded):
    """flat_ground joins the must-haves for mobility / elderly / wheelchair (only when the hills file was read)."""
    if hills_loaded and HILL_HEALTH & set(health or []) and "flat_ground" not in must:
        return list(must) + ["flat_ground"]
    return list(must)
