"""
Gap 5 (health): how far is the nearest hospital WITH AN EMERGENCY UNIT, by road?

Two files in C2_EXTRA_DIR (made by experiments/build_hospital_access.py):
    sl_hospitals_levels.csv      the OpenStreetMap hospitals with a level: "emergency unit" (Base Hospital and above,
                                 or a large private hospital with a 24-hour A&E), "small", "not for emergencies"
    hotel_hospital_access.csv    for every hotel: that hospital, its road distance and driving time (OSRM, no traffic)

A hotel that is not in the access file (e.g. found later by the live search) gets the nearest emergency-unit hospital
by straight line, and an estimated driving time (straight km x the median minutes per straight km of the measured
hotels, about 1.8). Without these files the old rule stays: nearest hospital of any kind, straight line.

What the measurement showed (2,745 hotels, 30 Nov 2026): for 65% of the hotels the old rule called "near a hospital"
(any hospital within 5 km in a straight line) that nearest hospital has no emergency unit; the median drive to an
emergency unit is about 10 minutes, but in Ahangama 92% and in Nilaveli 80% of hotels are more than 20 minutes away.
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings
from .geo import km

EMERGENCY = ("emergency unit", "emergency unit (private)")
COLUMNS = ["er_name", "er_level", "er_km_road", "er_min_drive", "er_km_straight", "er_how", "er_latitude",
           "er_longitude"]


def _read(path):
    return pd.read_csv(path) if path is not None and Path(path).is_file() else None


def hospital_access(hotels, extra_dir):
    """(DataFrame with COLUMNS for every hotel - same index as hotels, a note). NaN where nothing is known."""
    extra = Path(extra_dir)
    levels = _read(extra / settings.HOSPITAL_LEVELS_FILE)
    access = _read(extra / settings.HOSPITAL_ACCESS_FILE)
    out = pd.DataFrame(np.nan, index=hotels.index, columns=COLUMNS).astype(object)
    if levels is None and access is None:
        return out, (f"No {settings.HOSPITAL_ACCESS_FILE}: 'near a hospital' = any hospital within "
                     f"{settings.NEAR_HOSPITAL_KM:g} km in a straight line (old rule).")
    per_km = settings.EST_MINUTES_PER_STRAIGHT_KM
    measured = 0
    if access is not None:
        a = access.dropna(subset=["er_min_drive"]).drop_duplicates("booking_hotel_id").set_index("booking_hotel_id")
        far = a[a.er_km_straight > 1]
        if len(far):
            per_km = float((far.er_min_drive / far.er_km_straight).median())
        ids = hotels["booking_hotel_id"] if "booking_hotel_id" in hotels else pd.Series(hotels.index, index=hotels.index)
        hit = ids.isin(a.index)
        for c in ["er_name", "er_level", "er_km_road", "er_min_drive", "er_km_straight", "er_latitude", "er_longitude"]:
            out.loc[hit, c] = ids[hit].map(a[c]).to_numpy()
        out.loc[hit, "er_how"] = "road"
        measured = int(hit.sum())
    if levels is not None:                       # hotels not measured: straight line to the nearest emergency unit
        er = levels[levels.level.isin(EMERGENCY)].dropna(subset=["latitude", "longitude"])
        names = er["name"].fillna(er.get("official_name", "Hospital")).fillna("Hospital").to_numpy()
        lat, lon = er.latitude.to_numpy(float), er.longitude.to_numpy(float)
        todo = out.index[out.er_how.isna()]
        for i in todo:
            hlat, hlon = hotels.at[i, "latitude"], hotels.at[i, "longitude"]
            if hlat != hlat or hlon != hlon or not len(lat):
                continue
            d = km(hlat, hlon, lat, lon)
            j = int(np.argmin(d))
            out.loc[i, ["er_name", "er_level", "er_km_straight", "er_latitude", "er_longitude", "er_how"]] = [
                names[j], er.level.iloc[j], round(float(d[j]), 2), lat[j], lon[j], "estimated"]
            out.loc[i, "er_min_drive"] = round(float(d[j]) * per_km, 1)
    for c in ["er_km_road", "er_min_drive", "er_km_straight", "er_latitude", "er_longitude"]:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    est = int((out.er_how == "estimated").sum())
    note = (f"Hospitals with an emergency unit: driving time by road for {measured:,} hotels "
            f"({settings.HOSPITAL_ACCESS_FILE}, OSRM, no traffic)" + (f", estimated from the straight line for {est:,}"
                                                                      if est else "") +
            f"; 'near a hospital' = within {settings.NEAR_HOSPITAL_MINUTES:g} minutes by car.")
    return out, note


def clean_name(name):
    """Map names keep the typos people typed ("Bandarawela Base Hopital"); show them spelled right."""
    if not isinstance(name, str):
        return name
    return re.sub(r"\b(hopital|hosptal|hospitel|hospitl)\b", "Hospital", name, flags=re.I)


def _num(x):
    try:
        x = float(x)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def hospital_info(h):
    """What an answer says about hospitals for one hotel: the nearest hospital WITH AN EMERGENCY UNIT (minutes by
    car, km by road) when known, else the old nearest hospital of any kind (straight line). "name" and "km" stay
    for older readers of the answer."""
    minutes = _num(h.get("er_min_drive"))
    if minutes is None:
        return {"name": h.get("nearest_hospital"), "km": _num(h.get("nearest_hospital_km")), "minutes_by_car": None,
                "emergency_unit": None, "how": "straight line to the nearest hospital of any kind"}
    road = h.get("er_how") == "road"
    km_ = _num(h.get("er_km_road")) if road else _num(h.get("er_km_straight"))
    km_ = None if km_ is None else round(km_, 1)
    any_km = _num(h.get("nearest_hospital_km"))
    return {"name": clean_name(h.get("er_name")), "km": km_, "minutes_by_car": minutes, "emergency_unit": True,
            "level": h.get("er_level"),
            "how": "by road, no traffic (OSRM)" if road else "estimated from the straight line",
            "latitude": _num(h.get("er_latitude")), "longitude": _num(h.get("er_longitude")),
            "nearest_any_hospital": {"name": h.get("nearest_hospital"),
                                     "km_straight": None if any_km is None else round(any_km, 1)}}
