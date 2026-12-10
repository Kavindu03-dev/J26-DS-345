"""
Gap 5 (health): the nearest hospital WITH AN EMERGENCY UNIT for every hotel, by ROAD (not a straight line).

1. Which hospitals have an emergency unit? In Sri Lanka "an A&E treatment unit is available in all government
   facilities, including and above the level of Base Hospitals" (WHO, Sri Lanka Health System Review); some Divisional
   Hospitals have small emergency rooms, primary care units and clinics have none. So for the 891 OpenStreetMap
   hospitals (sl_hospitals_osm.csv):
     emergency unit            the name says National / Teaching / General / Base Hospital, or the hospital is on the
                               official list of Base Hospitals and above (Ministry of Justice "Full Hospital List",
                               government hospitals by district, 2026), matched by town inside its district (official
                               ones that are not on the map are left out). Maternity, children's,
                               cancer, chest, eye, dental, mental and Ayurveda hospitals do not count.
     emergency unit (private)  large private chains with a 24-hour A&E (Asiri, Nawaloka, Durdans, Lanka Hospitals,
                               Hemas, Ninewells, Kings, Joseph Fraser, Suwasewana, Western, Delmon, Melsta)
     emergency (OSM tag)       a smaller hospital that OpenStreetMap marks emergency=yes (not counted as an emergency
                               unit: some Divisional Hospitals have only a small emergency room)
     small                     other hospitals (Divisional / District / Rural ...)
     not for emergencies       clinics, primary care units, Ayurveda, dental, eye, mental, cancer, maternity, military
2. Road distance and driving time from each hotel to its 3 nearest emergency-unit hospitals (straight line), and to its
   nearest hospital of any kind: the OSRM public router (router.project-osrm.org, table service, OpenStreetMap roads,
   car, NO traffic), 30 hotels per request, 1.2 s apart. The quickest of the 3 is kept.

    python experiments/build_hospital_access.py <moj_hospital_list.pdf> <hotels.csv> [extra folder]
    -> <extra folder>/sl_hospitals_levels.csv      every hospital with its level (also used for new hotels)
    -> <extra folder>/hotel_hospital_access.csv    one row per hotel
    (extra folder = C2_EXTRA_DIR, on the laptop D:\\Research; needs internet and pdftotext or pypdf)
"""
import json
import math
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROUTER = "https://router.project-osrm.org/table/v1/driving/"
PAUSE, BATCH, N_MAJOR, N_ANY = 1.2, 30, 3, 2
EMERGENCY = ("emergency unit", "emergency unit (private)")
HOSP = r"(?:hospital|hopital|hosptal|hospitel)"            # OpenStreetMap names have typos ("Bandarawela Base Hopital")
MAJOR = (rf"national {HOSP}|teaching|general {HOSP}|provincial general|district general|base {HOSP}|\bbh\b|\bdgh\b|"
         r"\bpgh\b|\bkarapiti")
PRIVATE_24H = (r"\basiri\b|nawaloka|navaloka|durdans|\blanka hospitals?\b|hemas|ninewells|kings hospital|"
               r"joseph fraser|suwasewana hospital|western hospital|delmon|melsta")   # large chains with a 24-hour A&E
NOT_FOR_EMERGENCY = (r"ayurved|aurved|siddha|unani|herbal|indigenous|dental|dentist|eye hospital|eye care|optic|"
                     r"mental|psychiat|rehabilitation|leprosy|chest|cancer|apeksha|laborator|\blab\b|pharmacy|"
                     r"veterinar|animal|primary medical|pmcu|dispensary|\bmoh\b|office|clinic|medical cent|"
                     r"health cent|nursing home|maternity|channel|play ground|ground|quarters|army|navy|air force|"
                     r"police|prison|first aid|infectious|women|diabet|specialist cent|ayulved|sidha|children|"
                     r"mahamodara|ridge?way|maternity")
WHY = {"emergency unit": "name: base hospital or above", "emergency unit (private)": "large private hospital",
       "emergency (OSM tag)": "OpenStreetMap emergency=yes", "small": "smaller hospital",
       "not for emergencies": "clinic / specialist / not a hospital"}


def km(a, b, c, d):
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def km_matrix(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (np.sin((lat2[None, :] - lat1[:, None]) * p / 2) ** 2 +
         np.cos(lat1[:, None] * p) * np.cos(lat2[None, :] * p) * np.sin((lon2[None, :] - lon1[:, None]) * p / 2) ** 2)
    return 12742 * np.arcsin(np.sqrt(a))


def pdf_text(pdf):
    try:
        return subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        from pypdf import PdfReader                  # pip install pypdf (Windows has no pdftotext)
        return "\n".join(p.extract_text(extraction_mode="layout") for p in PdfReader(str(pdf)).pages)


def official_major(text):
    """Base Hospitals and above from the government part of the hospital list: district, name, town."""
    lines = text.split("\n")
    start = next(i for i, l in enumerate(lines) if re.match(r"^\s*1\s+AMPARA\s", l))
    out = []
    for l in lines[start:]:
        m = re.match(r"^\s*\d+\s+([A-Z][A-Z ]+?)\s{2,}(.+?)(?:\s{2,}[\d ]+)?\s*$", l)
        if not m:
            continue
        name = re.sub(r"\s+", " ", m.group(2)).strip()
        if not re.search(r"national hospital|teaching|provincial general|district general|base hospital", name, re.I):
            continue
        if re.search(r"ayurved|dental|eye|respiratory|rehabilitation|cancer|national institute|lady ridgway|sirimavo|"
                     r"idh|infectiou|angoda|mental|women|castle|soysa|children|maternity|sidha|siddha", name, re.I):
            continue
        town = re.split(r"\s*[-–]\s*", name)[-1]
        town = re.sub(r"\(.*|\d.*|teaching.*|general.*|hospital.*|line.*", "", town, flags=re.I).strip(" .,")
        out.append({"district": m.group(1).title(), "official_name": name, "town": town})
    return pd.DataFrame(out)


DISTRICT_FIX = {"Badualla": "Badulla", "Rathnapura": "Ratnapura", "Puttlam": "Puttalam", "Malativu": "Mullaitivu",
                "Monaragala": "Moneragala"}


BOXES = Path(__file__).resolve().parents[1] / "src" / "c2" / "reference" / "district_boxes.csv"


def district_boxes(path=BOXES):
    """district -> (min lat, max lat, min lon, max lon): the district's boundary box (DesInventar region map), widened
    by 0.02 degrees (about 2 km)."""
    b = pd.read_csv(path)
    return {r.district: (r.min_lat - .02, r.max_lat + .02, r.min_lon - .02, r.max_lon + .02) for r in b.itertuples()}


def hospital_levels(osm, places, official, boxes):
    h = osm.copy()
    name = h.name.fillna("").str.lower().str.replace(r"\s+", " ", regex=True)
    special = name.str.contains(NOT_FOR_EMERGENCY)
    h["level"] = "small"
    h.loc[special | (name == ""), "level"] = "not for emergencies"
    h.loc[name.str.contains(MAJOR) & ~special, "level"] = "emergency unit"
    h.loc[name.str.contains(PRIVATE_24H) & ~special, "level"] = "emergency unit (private)"
    h.loc[h.emergency.eq("yes") & h.level.eq("small"), "level"] = "emergency (OSM tag)"
    h["why"] = h.level.map(WHY)
    h["official_name"] = None
    missing = []
    for r in official.itertuples():
        district = DISTRICT_FIX.get(r.district, r.district)
        box = boxes.get(district)
        if box is None:
            continue                             # unknown district name: do not guess
        words = [w for w in re.sub(r"[^a-z ]", " ", r.town.lower()).split()
                 if len(w) >= 4 and w not in ("hospital", "base", "general", "district")]
        if not words:
            continue
        pattern = "|".join(w[:6] for w in words)          # "karapitiya" -> "karapi" (OSM: "Karapiti")
        inside = lambda df: df[df.latitude.between(box[0], box[1]) & df.longitude.between(box[2], box[3])]
        town_pts = inside(places[places.name.str.lower().str.contains(pattern, na=False) &
                                 places.place.isin(["city", "town", "suburb", "village"])])
        cand = inside(h[name.str.contains(pattern) & name.str.contains(HOSP) & h.level.ne("not for emergencies")])
        if len(town_pts) and len(cand):          # several matches: the one nearest the town
            tp = town_pts.iloc[0]
            cand = cand.assign(d=[km(tp.latitude, tp.longitude, a, b) for a, b in zip(cand.latitude, cand.longitude)])
        if len(cand):
            prefer = name[cand.index].str.contains(MAJOR).map({True: 0, False: 1})
            best = cand.assign(p=prefer).sort_values(["p"] + (["d"] if "d" in cand else [])).index[0]
            if h.at[best, "level"] != "emergency unit":
                h.at[best, "level"], h.at[best, "why"] = "emergency unit", f"official list: {r.official_name}"
            h.at[best, "official_name"] = r.official_name
        else:
            missing.append(r.official_name)      # not on OpenStreetMap: left out (a town point could be wrong)
    print(f"official Base-Hospital-and-above list: {len(official)}; no hospital with that town name on the map "
          f"(some are there under another name): {len(missing)}: {missing}")
    return h


def table(src, dst):
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in src + dst)
    q = (f"?sources={';'.join(map(str, range(len(src))))}"
         f"&destinations={';'.join(map(str, range(len(src), len(src) + len(dst))))}&annotations=duration,distance")
    for attempt in range(4):
        try:
            req = urllib.request.Request(ROUTER + coords + q, headers={"User-Agent": "SLIIT research IT23295674"})
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.loads(r.read())
            if j.get("code") == "Ok":
                return (np.array(j["durations"], dtype=float), np.array(j["distances"], dtype=float),
                        [s.get("distance") for s in j["sources"]])
            print("router said", j.get("code"), j.get("message"))
        except Exception as e:
            print("  retry", attempt + 1, type(e).__name__, str(e)[:100])
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("router failed")


def road_access(hospitals, hotels):
    h = hospitals[hospitals.level != "not for emergencies"].dropna(subset=["latitude", "longitude"]).reset_index(drop=True)
    major = h[h.level.isin(EMERGENCY)].reset_index(drop=True)
    hotels = hotels.dropna(subset=["latitude", "longitude"]).drop_duplicates("booking_hotel_id").reset_index(drop=True)
    d_major = km_matrix(hotels.latitude.values, hotels.longitude.values, major.latitude.values, major.longitude.values)
    d_any = km_matrix(hotels.latitude.values, hotels.longitude.values, h.latitude.values, h.longitude.values)
    near_major = np.argsort(d_major, axis=1)[:, :N_MAJOR]
    near_any = np.argsort(d_any, axis=1)[:, :N_ANY]
    order = np.argsort(near_major[:, 0], kind="stable")      # hotels near the same hospital go together
    rows = []
    for start in range(0, len(order), BATCH):
        idx = order[start:start + BATCH]
        dests = list(dict.fromkeys([("major", j) for i in idx for j in near_major[i]] +
                                   [("any", j) for i in idx for j in near_any[i]]))
        pts = [(major.latitude[j], major.longitude[j]) if k == "major" else (h.latitude[j], h.longitude[j])
               for k, j in dests]
        dur, dist, snap = table([(hotels.latitude[i], hotels.longitude[i]) for i in idx], pts)
        pos = {d: n for n, d in enumerate(dests)}
        for a, i in enumerate(idx):
            best = None
            for j in near_major[i]:
                n = pos[("major", j)]
                if not np.isnan(dur[a, n]) and (best is None or dur[a, n] < best[1]):
                    best = (j, dur[a, n], dist[a, n])
            j0 = near_any[i][0]
            n0 = pos[("any", j0)]
            row = {"booking_hotel_id": hotels.booking_hotel_id[i], "hotel_snap_m": snap[a],
                   "nearest_any_name": h.name[j0], "nearest_any_level": h.level[j0],
                   "nearest_any_km_straight": round(float(d_any[i, j0]), 2),
                   "nearest_any_km_road": None if np.isnan(dist[a, n0]) else round(dist[a, n0] / 1000, 2),
                   "nearest_any_min_drive": None if np.isnan(dur[a, n0]) else round(dur[a, n0] / 60, 1)}
            if best is not None:
                j, s, m = best
                row.update({"er_name": major.name[j] if isinstance(major.name[j], str) else major.official_name[j],
                            "er_level": major.level[j], "er_why": major.why[j],
                            "er_latitude": major.latitude[j], "er_longitude": major.longitude[j],
                            "er_km_straight": round(float(d_major[i, j]), 2), "er_km_road": round(m / 1000, 2),
                            "er_min_drive": round(s / 60, 1)})
            rows.append(row)
        print(f"  {min(start + BATCH, len(order))}/{len(order)} hotels", flush=True)
        time.sleep(PAUSE)
    return pd.DataFrame(rows)


def main():
    pdf, hotels_csv = Path(sys.argv[1]), Path(sys.argv[2])
    extra = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(r"D:\Research")
    osm = pd.read_csv(extra / "sl_hospitals_osm.csv")
    places = pd.read_csv(extra / "sl_places_osm.csv")
    hotels = pd.read_csv(hotels_csv)
    levels = hospital_levels(osm, places, official_major(pdf_text(pdf)), district_boxes())
    levels.to_csv(extra / "sl_hospitals_levels.csv", index=False)
    print(levels.level.value_counts().to_string())
    access = road_access(levels, hotels)
    access.to_csv(extra / "hotel_hospital_access.csv", index=False)
    print("saved", extra / "hotel_hospital_access.csv", len(access))


if __name__ == "__main__":
    main()
