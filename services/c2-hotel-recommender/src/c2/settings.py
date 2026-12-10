r"""
All settings for Component 2 in one place.

Paths and switches come from environment variables, so nothing personal is written in the code:
    C2_DATA_DIR      the hotel_preprocessing folder (with output_clean_weekly/ + models_weekly/, output_clean_v5/ +
                     models_v5_lgbm/, and/or output_clean/ + models/)
    C2_DATA_VERSION  weekly | november | september | auto (default: weekly when an export of the weekly model is
                     there, else november when its files are there, else september)
    C2_WEEKLY_EXPORT the weekly export to use (its day, e.g. 2026-12-08; default: the newest complete one)
    C2_CLEAN_DIR, C2_MODELS_DIR, C2_MODEL_PREFIX   only to point at other folders / file names than the version's
    C2_EXTRA_DIR     folder with sl_hospitals_osm.csv, sl_places_osm.csv, hotel_urls.csv (and sl_hospitals_levels.csv,
                     hotel_hospital_access.csv: hospitals with an emergency unit, by road; hotel_hills.csv: height
                     and steepness around each hotel)
    C2_SLTDA_MATCH   the SLTDA registration file (default: the newest hotel_sltda_match_<date>.csv in <clean>/ or in
                     the weekly cloud pipeline's data/sltda/match/; off = none)
    C2_WEEKLY_SLTDA_DIR  that cloud folder on this computer (default D:\Research\hotel-price-weekly\data\sltda\match)
    C2_DISASTER_RISK floods / landslides / storms by district and month (default: src/c2/reference/
                     disaster_risk_district_month.csv, made by experiments/build_disaster_risk.py; off = none)
    C2_ROOM_RATES    Booking.com room tables for the cost of free cancellation (default: the weekly pipeline's
                     data/cumulative/booking_room_rates.csv.gz, else <C2_DATA_DIR>/data/booking_room_rates.csv; off = none)
    C1_MODE       file | http | dummy   (default: file when Component 1's export is in the team repo, else dummy =
                  made-up review scores)
    C1_FILE       Component 1's export for C2 (default: services/c1-review-engine/data/c2_hotels.json, made by
                  python src/04_aggregation_alerts/05_export_c2_inputs.py in Component 1's folder)
    C1_URL        Component 1's service (when C1_MODE=http): C2 asks GET {C1_URL}/c2/hotels/{booking_hotel_id}
    C2_LIVE_REVIEWS  1 / 0: ask Component 1 to collect the reviews of recommended hotels it has not checked yet
                  (src/c2/live/reviews.py; default on when Component 1's live_update.py is there, C2 reads Component
                  1's own c2_hotels.json and the live search is on)
    C1_DIR        Component 1's folder (default: services/c1-review-engine of the team repo)
    C1_PYTHON     the Python that runs Component 1 (default: a .venv / venv in Component 1's folder, else the same
                  Python as C2; it needs Component 1's requirements and Playwright's Chromium)
"""
import os
import re
import sys
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parents[2]          # services/c2-hotel-recommender
REPO_DIR = SERVICE_DIR.parents[1]                          # J26-DS-345


def _pick(env_name, *candidates):
    """The environment variable if set, otherwise the first folder that exists."""
    value = os.getenv(env_name)
    if value:
        return Path(value)
    for c in candidates:
        if Path(c).exists():
            return Path(c)
    return Path(candidates[0])


def data_dir():
    return _pick("C2_DATA_DIR", REPO_DIR / "data" / "c2" / "hotel_preprocessing",
                 r"D:\Research\hotel_preprocessing\hotel_preprocessing")


def extra_dir():
    return _pick("C2_EXTRA_DIR", REPO_DIR / "data" / "c2", r"D:\Research")


# ---------------- which data and price model ----------------
# weekly    = every price the daily cloud collection has saved, with THE WEEKLY MODEL (hotel-price-weekly:
#             models/current, kept every Sunday only when it was better than the one before). Made on this
#             computer by `python pipeline/c2_export.py` in D:\Research\hotel-price-weekly after git pull; each
#             export is a new dated folder: output_clean_weekly/<day>/ + models_weekly/<day>/ (C2 uses the newest
#             complete one). Hotels found by the live search are kept in output_clean_weekly/live/ for every week.
# november  = the nationwide collection (20-23 Nov 2026): 46 towns, 2,238 Booking.com hotels, LightGBM model
#             (preprocessing_v5_nationwide.ipynb + model_training_booking_v5_lightgbm.ipynb)
# september = the first collection (25-27 Sep 2026): 15 towns, Booking.com + Agoda + Trip.com, gradient boosting
DATA_VERSIONS = {
    "weekly": {"clean": "output_clean_weekly", "models": "models_weekly", "prefix": "booking_weekly",
               "prices_collected": "every day since 20 November 2026", "sites": ("booking",), "dated": True,
               "label": "Weekly data: every price collected so far, Booking.com only, the weekly LightGBM model"},
    "november": {"clean": "output_clean_v5", "models": "models_v5_lgbm", "prefix": "booking_v5_lgbm",
                 "prices_collected": "20-23 November 2026", "sites": ("booking",),
                 "label": "November 2026 data: 46 towns, Booking.com only, LightGBM price model"},
    "september": {"clean": "output_clean", "models": "models", "prefix": "booking",
                  "prices_collected": "25-27 September 2026", "sites": ("booking", "agoda", "tripcom"),
                  "label": "September 2026 data: 15 towns, Booking.com + Agoda + Trip.com, gradient boosting"},
}


EXPORT_NAME = re.compile(r"\d{4}-\d{2}-\d{2}(_\d+)?")        # output_clean_weekly/<day> or <day>_2, ...


def weekly_exports(base=None):
    """The complete exports of the weekly model, oldest first: [(name, clean folder, models folder, export_info)].
    Complete = export_info.json says so (pipeline/c2_export.py writes it last) and the price file is there."""
    import json
    base = Path(base or data_dir())
    w = DATA_VERSIONS["weekly"]
    root = base / w["clean"]
    out = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and EXPORT_NAME.fullmatch(p.name)):
        models = base / w["models"] / d.name
        try:
            info = json.loads((d / "export_info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if info.get("complete") and (models / f"{w['prefix']}_predictions.csv").exists():
            out.append((d.name, d, models, info))
    return sorted(out, key=lambda e: (e[0][:10], int(e[0][11:] or 1)))


def data_version(base=None):
    """weekly, november or september. C2_DATA_VERSION decides; 'auto' (default) = weekly if an export of the weekly
    model is there, else november if its files are there, else september."""
    v = os.getenv("C2_DATA_VERSION", "auto").strip().lower()
    if v in DATA_VERSIONS:
        return v
    base = Path(base or data_dir())
    if weekly_exports(base):
        return "weekly"
    n = DATA_VERSIONS["november"]
    if (base / n["clean"] / "model_table.csv").exists() and (base / n["models"] / f"{n['prefix']}_predictions.csv").exists():
        return "november"
    return "september"


def layout(base=None, version=None):
    """Folders and file-name start for the chosen data version: {'version', 'clean', 'models', 'prefix', 'live', ...}.
    weekly: the newest complete export (C2_WEEKLY_EXPORT=<day> picks an older one); its export_info.json gives the
    label and the dates the prices were collected."""
    base = Path(base or data_dir())
    v = version if version in DATA_VERSIONS else data_version(base)
    out = dict(DATA_VERSIONS[v], version=v)
    if out.get("dated"):
        root = base / out["clean"]
        exports = weekly_exports(base)
        wanted = os.getenv("C2_WEEKLY_EXPORT", "").strip()
        if wanted:
            exports = [e for e in exports if e[0] == wanted]
        out["live"] = root / "live"                 # the live search's hotels, kept for every export
        if exports:
            name, clean, models, info = exports[-1]
            out.update(clean=clean, models=models, export=name, export_info=info,
                       prices_collected=info.get("prices_collected") or out["prices_collected"],
                       label=(f"Weekly data: {info.get('prices', 0):,} Booking.com prices of {info.get('hotels', 0):,} "
                              f"hotels collected {info.get('prices_collected', '')}; the weekly LightGBM model, learned "
                              f"up to {info.get('model_learned_up_to', '?')}"))
        else:                                       # nothing exported yet: data.py says so (DataMissing)
            out.update(clean=root / (wanted or "no-export-yet"), models=base / out["models"] / (wanted or "no-export-yet"),
                       export=None, export_info={})
    else:
        out["clean"] = base / out["clean"]
        out["models"] = base / out["models"]
    out["clean"] = Path(os.getenv("C2_CLEAN_DIR") or out["clean"])
    out["models"] = Path(os.getenv("C2_MODELS_DIR") or out["models"])
    out.setdefault("live", out["clean"] / "live")
    out["prefix"] = os.getenv("C2_MODEL_PREFIX") or out["prefix"]
    return out


WEEKLY_PIPELINE_MARGINS = r"D:\Research\hotel-price-weekly\models\current\price_margins.csv"   # after git pull


def price_margins_file(models_dir=None):
    r"""Good deal / Looks high limits per town. C2_PRICE_MARGINS, else <the price model's folder>/price_margins.csv,
    else the weekly cloud pipeline's file (updated every Sunday; git pull in D:\Research\hotel-price-weekly).
    C2_PRICE_MARGINS=off -> no file: the fixed OVERPRICED_PCT rule (the tests use this)."""
    if os.getenv("C2_PRICE_MARGINS", "").strip().lower() in ("off", "none", "0"):
        return None
    own = [Path(models_dir) / "price_margins.csv"] if models_dir else []
    return _pick("C2_PRICE_MARGINS", *own, WEEKLY_PIPELINE_MARGINS)


WEEKLY_PIPELINE_SLTDA = r"D:\Research\hotel-price-weekly\data\sltda\match"      # after git pull
WEEKLY_PIPELINE_ROOM_RATES = r"D:\Research\hotel-price-weekly\data\cumulative\booking_room_rates.csv.gz"


def disaster_risk_file():
    """DesInventar floods / landslides / storms by district and month. C2_DISASTER_RISK=off -> none (rough rainy months;
    the tests use this)."""
    value = os.getenv("C2_DISASTER_RISK", "").strip()
    if value.lower() in ("off", "none", "0"):
        return None
    return Path(value) if value else Path(__file__).with_name("reference") / "disaster_risk_district_month.csv"


def room_rates_file(data_dir=None):
    r"""Booking.com room tables (every rate of every room: price, meals, cancellation) for the cost of free
    cancellation. C2_ROOM_RATES, else the weekly cloud pipeline's cumulative file (git pull in
    D:\Research\hotel-price-weekly), else <data_dir>/data/booking_room_rates.csv (the November laptop run).
    C2_ROOM_RATES=off -> none: the November 2026 country median is used (the tests use this)."""
    value = os.getenv("C2_ROOM_RATES", "").strip()
    if value.lower() in ("off", "none", "0"):
        return None
    if value:
        return Path(value)
    for c in [WEEKLY_PIPELINE_ROOM_RATES] + ([Path(data_dir) / "data" / "booking_room_rates.csv"] if data_dir else []):
        if Path(c).is_file():
            return Path(c)
    return None


def sltda_match_file(clean_dir=None):
    r"""The SLTDA registration check: C2_SLTDA_MATCH, else the newest hotel_sltda_match_<date>.csv(.gz) (by the date
    in its name) in the data version's clean folder (notebooks/sltda_matching.ipynb on the laptop) or in the weekly
    cloud pipeline's data/sltda/match/ (downloaded every month; git pull in D:\Research\hotel-price-weekly).
    On the same date the cloud file wins (it covers every hotel collected so far).
    C2_SLTDA_MATCH=off -> no file: every hotel shows "SLTDA: not checked" (the old tests use this)."""
    value = os.getenv("C2_SLTDA_MATCH", "").strip()
    if value.lower() in ("off", "none", "0"):
        return None
    if value:
        return Path(value)
    folders = ([Path(clean_dir)] if clean_dir else []) + [Path(os.getenv("C2_WEEKLY_SLTDA_DIR", WEEKLY_PIPELINE_SLTDA))]
    found = []
    for rank, folder in enumerate(folders):
        for f in (folder.glob("hotel_sltda_match_*.csv*") if folder.is_dir() else []):
            day = re.search(r"\d{4}-\d{2}-\d{2}", f.name)
            if day:
                found.append((day.group(0), rank, f.name, f))
    return max(found)[3] if found else None


WEEKLY_PIPELINE_GALA = r"D:\Research\hotel-price-weekly\work\gala_charges.csv"  # python pipeline/gala_charges.py
# US dollars -> rupees for the hotels' Christmas / New Year charges (festive.py). Central Bank of Sri Lanka, early
# December 2026: buying Rs 328.6, selling Rs 337.5 a dollar. C2_USD_LKR=<rate> to use another.
USD_LKR = 333.0
CHILD_AGE = 8          # a child's age when the hotel's charge depends on it (the request gives no ages; the price
                       # collection searches families with children of 8 and 10)


def usd_lkr():
    try:
        return float(os.getenv("C2_USD_LKR") or USD_LKR)
    except ValueError:
        return USD_LKR


def gala_charges_file(clean_dir=None):
    r"""The hotels' Christmas / New Year charges (gala_charges.csv, made by pipeline/gala_charges.py in
    D:\Research\hotel-price-weekly from the fine print the cloud reads every day). C2_GALA_CHARGES, else the newer of
    <the weekly export's clean folder>/gala_charges.csv (made by c2_export.py) and the weekly repo's
    work/gala_charges.csv (python pipeline/gala_charges.py, to refresh it between exports).
    C2_GALA_CHARGES=off -> none (the tests use this)."""
    value = os.getenv("C2_GALA_CHARGES", "").strip()
    if value.lower() in ("off", "none", "0"):
        return None
    if value:
        return Path(value)
    found = [Path(c) for c in ([Path(clean_dir) / "gala_charges.csv"] if clean_dir else []) + [WEEKLY_PIPELINE_GALA]
             if Path(c).is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


C1_EXPORT = REPO_DIR / "services" / "c1-review-engine" / "data" / "c2_hotels.json"   # Component 1's export for C2


def c1_mode():
    """C1_MODE if set; otherwise "file" when Component 1's export is there, else "dummy"."""
    mode = os.getenv("C1_MODE", "").strip().lower()
    if mode:
        return mode
    return "file" if C1_EXPORT.is_file() else "dummy"


def c1_file():
    return os.getenv("C1_FILE", "") or (str(C1_EXPORT) if C1_EXPORT.is_file() else "")


def c1_url():
    return os.getenv("C1_URL", "http://localhost:8001")


def live_enabled():
    """Live Booking.com search allowed? (C2_LIVE=0 switches it off, e.g. with no internet)"""
    return os.getenv("C2_LIVE", "1").strip() not in ("0", "false", "no", "off")


def live_headless():
    """C2_LIVE_SHOW_BROWSER=1 opens a visible browser window, to watch the live search."""
    return os.getenv("C2_LIVE_SHOW_BROWSER", "0").strip() in ("0", "false", "no", "off", "")


def c1_dir():
    return Path(os.getenv("C1_DIR") or C1_EXPORT.parent.parent)


def c1_python():
    """C1_PYTHON, else a virtual environment in Component 1's folder, else the Python running C2."""
    if os.getenv("C1_PYTHON"):
        return os.getenv("C1_PYTHON")
    for venv in (".venv", "venv"):
        for exe in (Path("Scripts") / "python.exe", Path("bin") / "python"):
            if (c1_dir() / venv / exe).is_file():
                return str(c1_dir() / venv / exe)
    return sys.executable


def live_reviews_enabled():
    """Ask Component 1 for the reviews of recommended hotels it has not checked yet? (src/c2/live/reviews.py)
    C2_LIVE_REVIEWS=0 off, =1 on; by default on only when it can work: Component 1's live_update.py is there, C2 reads
    Component 1's own c2_hotels.json (that is the file the live update changes) and the live search is on."""
    value = os.getenv("C2_LIVE_REVIEWS", "").strip().lower()
    if value in ("0", "false", "no", "off"):
        return False
    if value in ("1", "true", "yes", "on"):
        return True
    own_file = (c1_dir() / "data" / "c2_hotels.json")
    try:
        same = bool(c1_file()) and Path(c1_file()).resolve() == own_file.resolve()
    except OSError:
        same = False
    return live_enabled() and c1_mode() == "file" and same and (c1_dir() / "live_update.py").is_file()


# ---------------- rules and weights (change here, not in the code) ----------------
NEAR_HOSPITAL_KM = 5.0          # OLD rule (no hospital_access file): any hospital within this distance, straight line
NEAR_HOSPITAL_MINUTES = 20      # "near a hospital" = a hospital WITH AN EMERGENCY UNIT within this many minutes by car
                                # (OSRM driving time, no traffic - real trips are often longer; src/c2/hospitals.py)
HOSPITAL_LEVELS_FILE = "sl_hospitals_levels.csv"      # in C2_EXTRA_DIR (experiments/build_hospital_access.py)
HOSPITAL_ACCESS_FILE = "hotel_hospital_access.csv"    # in C2_EXTRA_DIR: hotel -> emergency hospital by road
HILLS_FILE = "hotel_hills.csv"     # in C2_EXTRA_DIR (experiments/build_hills.py): height and steepness at each hotel
FLAT_MAX_SLOPE_PCT = 10            # "not on a steep hill" = the ground within 100 m slopes less than this
STEEP_MIN_SLOPE_PCT = 15           # from this slope on, "on a steep hillside" (between the two: not sure)
EST_MINUTES_PER_STRAIGHT_KM = 1.8   # hotels not in the access file: minutes ~ straight km x this (measured median)
QUIET_KM_FROM_CENTRE = 2.0      # a hotel this far from the town centre counts as quiet (if no soundproofing listed)
OVERPRICED_PCT = 30             # ONLY when there is no price_margins.csv: more than 30% above the fair price ->
                                # "Potentially Overpriced", 30% or more below -> "Good value". With the file, each
                                # town has its own limits (src/c2/margins.py; the cheapest / dearest 1 in 10 prices)
WHAT_IF_MIN_RS, WHAT_IF_MIN_PCT = 1000, 5   # show "Rs X is for the pool" only above both (as in what_if_explanations.ipynb)
# The only facilities whose share of the price is shown. personal_fair_price.ipynb (section 4) tested all 14:
# only these 4 add money at >= 8 in 10 hotels AND are big enough to show for >= 1 in 10 prices.
PRICED_FACILITIES = ("pool", "bar", "breakfast", "beachfront")
FEW_REVIEWS = 5                 # fewer Booking.com reviews than this -> "this fair price is less certain"
SHAP_BACKGROUND = 20            # SHAP starts from 20 typical prices (one from the middle of each 5% price slice)
SHAP_CACHE_SIZE = 300           # explanations kept in memory (each takes about 5-20 seconds to make)
SEARCH_RADIUS_KM = (10, 25)     # towns that are not one of our data towns: hotels within 10 km, else 25 km
REGISTERED_NEARBY_KM = 3.0      # a hotel not confirmed in the SLTDA register: show the best registered hotel within
                                # 3 km that meets the same must-haves (src/c2/registration.py)
TOWN_MEMBER_KM = 10             # November data: a hotel Booking.com showed for a town counts as "in" that town only
                                # if it is within 10 km of the town centre (Booking adds far hotels for small towns)

IMPORTANCE_WEIGHT = {"high": 3, "medium": 2, "low": 1}
# Component 1 -> the "quality" part of the score (c1_client.c1_quality). C1's six aspect scores (0-5, from its trusted
# reviews) are put on the Booking.com 10-point scale: rating = 2.118 x mean aspect score - 0.818, fitted on the 1,425
# C2 hotels with a Booking.com rating and at least 10 trusted reviews in C1's 3 Dec 2026 export (random sample of 50
# English reviews per hotel; r = 0.93, typical gap 0.18 points). (1 Dec fit on the 28 Nov export: 2.463 x - 2.529.)
# NOT C1's overall_trust_score (how genuine the reviews are, not how good the hotel is; r = -0.22). C1's
# time_decay_rating works since the real review scores are read (r = 0.86; was -0.16 when every score was 8.0) but
# follows the Booking.com rating less closely than the aspect scores.
C1_QUALITY_SCALE = (2.118, -0.818)
C1_QUALITY_MIN_TRUSTED = 10     # fewer trusted reviews than this -> the Booking.com rating is used instead

SCORE_WEIGHTS = {               # how the final score is made (each part is 0..1)
    "wishes": 0.40,             # how many of the tourist's wishes the hotel really has
    "quality": 0.30,            # guests' opinion: Component 1's aspect scores from trusted reviews, on the Booking.com
                                # 10-point scale (or the Booking.com rating if C1 has no data for the hotel)
    "value": 0.20,              # price compared with the fair price for this tourist
    "interests": 0.10,          # beach / nightlife / food / nature near the hotel
    "distance": 0.20,           # only for towns outside our data: closer to the asked town is better
}
MATCH_VALUE = {"yes": 1.0, "not sure": 0.5, "no": 0.0}

# Festival dates that raise prices (from the scraped event dates; Poya festivals move every year)
EVENT_WINDOWS = [               # (month, first day, last day)
    (12, 23, 26),               # Christmas
    (12, 30, 31), (1, 1, 1),    # New Year's Eve
    (4, 12, 15),                # Sinhala & Tamil New Year
    (5, 19, 21),                # Vesak 2027
    (6, 17, 19),                # Poson 2027
    (8, 6, 16),                 # Kandy Esala Perahera 2027
]

# Free-cancellation advice: the weather reason counts when CANCEL_SHARE x the chance that floods / landslides /
# storms hit the hotel's district in that month (DesInventar, src/c2/disaster_risk.py) is more than what free
# cancellation costs at the hotel (cancellation.py). 0.5 = "about half of the stays hit by such an event are cancelled"
# - an assumption; experiments/cancellation_simulation.py shows the money lost for 25-100%.
CANCEL_SHARE = 0.5

# Rough rainy months per area (the free-cancellation advice's fallback when a district has no flood records)
RAINY_MONTHS = {
    "west_south": {5, 6, 7, 8, 9, 10, 11},
    "hills": {5, 6, 7, 10, 11, 12},
    "east": {11, 12, 1},
    "north_dry_zone": {10, 11, 12},
    "south_dry_zone": {10, 11, 12},
}
TOWN_AREA = {
    "Colombo": "west_south", "Negombo": "west_south", "Bentota": "west_south", "Galle": "west_south",
    "Unawatuna": "west_south", "Mirissa": "west_south", "Hikkaduwa": "west_south", "Weligama": "west_south",
    "Tangalle": "west_south", "Kalutara": "west_south", "Ahangama": "west_south", "Matara": "west_south",
    "Kandy": "hills", "Nuwara Eliya": "hills", "Ella": "hills", "Haputale": "hills", "Bandarawela": "hills",
    "Hatton": "hills", "Kitulgala": "hills",
    "Trincomalee": "east", "Arugam Bay": "east", "Pasikudah": "east", "Batticaloa": "east", "Nilaveli": "east",
    "Jaffna": "north_dry_zone", "Anuradhapura": "north_dry_zone", "Sigiriya": "north_dry_zone",
    "Dambulla": "north_dry_zone", "Polonnaruwa": "north_dry_zone", "Habarana": "north_dry_zone",
    # the other towns of the November data
    "Mount Lavinia": "west_south", "Katunayake": "west_south", "Wadduwa": "west_south", "Beruwala": "west_south",
    "Koggala": "west_south", "Ratnapura": "west_south", "Pinnawala": "west_south",
    "Matale": "hills", "Badulla": "hills", "Pasikuda": "east",
    "Tissamaharama": "south_dry_zone", "Hambantota": "south_dry_zone",
    "Kurunegala": "north_dry_zone", "Chilaw": "north_dry_zone", "Kalpitiya": "north_dry_zone",
    "Mannar": "north_dry_zone", "Vavuniya": "north_dry_zone",
}

# Live Booking.com search (src/c2/live/search.py)
LIVE_MAX_NEW_HOTELS = 4         # hotel pages read per live search (each takes about 5-10 seconds)
LIVE_NEAR_KM = 10               # for a town outside our data: hotels further than this do not count as "in the town"
LIVE_TIMEOUT_MS = 30000         # per page
LIVE_MAX_SECONDS = 120          # the whole live search; hotels not reached by then are skipped
PHOTOS_PER_HOTEL = 8

# Reviews of recommended hotels that Component 1 has not checked yet (src/c2/live/reviews.py)
LIVE_REVIEWS_PER_REQUEST = 3    # at most this many hotels of one answer are sent to Component 1
LIVE_REVIEWS_PER_HOUR = 20      # at most this many hotels an hour (Booking.com must not be asked too often)
LIVE_REVIEWS_RETRY_DAYS = 7     # a hotel whose reviews could not be collected is tried again after this many days
LIVE_REVIEWS_TIMEOUT_S = 2700   # one hotel (Component 1's two steps); a job still running then is stopped
LIVE_REVIEWS_BLOCK_PAUSE_MIN = 60   # Booking.com showed its bot page (CAPTCHA / 403): nothing is asked for this long

PRICES_COLLECTED = DATA_VERSIONS["september"]["prices_collected"]   # the old default; use prices_collected()


def prices_collected(version=None):
    return layout(version=version or data_version())["prices_collected"]
