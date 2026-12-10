"""
Loads the hotel data once and keeps it in memory.

Three data versions (settings.DATA_VERSIONS; C2_DATA_VERSION chooses, default = weekly when an export of the weekly
model is there, else november when its files are there):
    weekly     <clean> = output_clean_weekly/<day>, <models> = models_weekly/<day>, <prefix> = booking_weekly
               every price collected by the daily cloud runs + the weekly model (models/current of hotel-price-weekly,
               kept only when better), made by `python pipeline/c2_export.py` there; the newest complete export is used
               (model_table.csv.gz, event_calendar.csv, export_info.json; live hotels in output_clean_weekly/live/)
    november   <clean> = output_clean_v5, <models> = models_v5_lgbm, <prefix> = booking_v5_lgbm
               46 towns, 2,238 Booking.com hotels (Booking.com only), LightGBM price model
    september  <clean> = output_clean,    <models> = models,         <prefix> = booking
               15 towns, Booking.com + Agoda + Trip.com, gradient boosting price model

Files (made by the preprocessing, model and where-to-book notebooks), inside <C2_DATA_DIR>:
    <clean>/hotels_booking.csv              one row per Booking.com hotel (facts, rating, location)
    <clean>/hotel_words_facilities.csv      the full facility list per hotel (fac_* columns)
    <clean>/model_table.csv                 every collected price (one row per hotel + date + guests + site)
    <clean>/town_centres.csv                november: the centre of each of the 46 towns (the price model's towns)
    <clean>/where_to_book.csv               september: Booking.com vs Trip.com vs Agoda for each stay
    <clean>/hotel_matches.csv               the same hotel on Agoda / Trip.com
    <models>/<prefix>_predictions.csv       fair price for every Booking.com price (hotel not seen)
    <models>/<prefix>_best_model.joblib     the price model (optional: needs scikit-learn 1.5.2, and lightgbm 4.7.0
                                            for the november model)
    <models>/<prefix>_cv_models.joblib      the 3 cross-validation models (optional, for SHAP on training hotels;
                                            made by python -m src.c2.unseen_models)
    <C2_EXTRA_DIR>/sl_hospitals_osm.csv     hospitals from OpenStreetMap
    <C2_EXTRA_DIR>/sl_hospitals_levels.csv  the same hospitals with a level (emergency unit or not) and
    <C2_EXTRA_DIR>/hotel_hospital_access.csv  each hotel's nearest emergency unit by road (optional; hospitals.py)
    <C2_EXTRA_DIR>/hotel_hills.csv          height and steepness around each hotel (optional; hills.py)
    <C2_EXTRA_DIR>/sl_places_osm.csv        towns and villages from OpenStreetMap
    <C2_EXTRA_DIR>/hotel_urls.csv           the hotel's page on each site (Booking.com pages not in it are made
                                            from the hotel id: booking.com/hotel/lk/<id>.html)
    <clean>/hotel_sltda_match_<date>.csv    is each hotel in the SLTDA register? (notebooks/sltda_matching.ipynb;
                                            optional, see registration.py)
    booking_room_rates.csv(.gz)             Booking.com room tables: what free cancellation costs at each hotel
                                            (optional, see cancellation.py and settings.room_rates_file)
    src/c2/reference/disaster_risk_district_month.csv   floods / landslides / storms by district and month
                                            (DesInventar; see disaster_risk.py)
    <clean>/live/*.csv                      hotels and prices found by the LIVE Booking.com search, and every
                                            hotel's photos (added over time; see live/search.py). Photos saved
                                            for the other data version are used too.
"""
import json
import re
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings
from .cancellation import CancellationCosts
from .disaster_risk import DisasterRisk
from .events import EventCalendar
from .festive import FestiveCharges
from .geo import TownFinder, km, nearest_hospitals
from .hills import hill_measures
from .hospitals import hospital_access
from .margins import PriceLimits
from .registration import Registration

# Hotel columns the code uses. Missing ones are filled, so a smaller test file also works.
HOTEL_NUMBER_COLS = [
    "latitude", "longitude", "page_rating", "page_review_count", "subscore_staff", "subscore_facilities",
    "subscore_cleanliness", "subscore_comfort", "subscore_location", "subscore_free_wifi", "km_from_town_centre",
    "has_pool", "has_spa", "has_bar", "has_restaurant", "is_beachfront", "has_private_beach", "has_free_parking",
    "has_free_wifi", "has_family_rooms", "has_disabled_facilities", "has_garden", "rooms_sea_view",
    "rooms_air_conditioning", "rooms_soundproofing", "offers_breakfast_rate", "breakfast_rating_level",
    "details_complete", "n_pools",
]
FAC_COLS_USED = [   # facility-list columns used to check features (from hotel_words_facilities.csv)
    "fac_beachfront", "fac_private_beach_area", "fac_soundproof_rooms", "fac_soundproofing", "fac_room_soundproofing",
    "fac_free_wifi", "fac_internet_no_internet_access_available", "fac_free_parking", "fac_parking",
    "fac_private_parking", "fac_parking_no_parking_available", "fac_sea_view", "fac_room_sea_view",
    "fac_mountain_view", "fac_room_mountain_view", "fac_room_lake_view", "fac_room_river_view", "fac_landmark_view",
    "fac_room_landmark_view", "fac_view", "fac_room_view", "fac_air_conditioning", "fac_room_air_conditioning",
    "fac_spa_and_wellness_center", "fac_spa_facilities", "fac_garden", "fac_garden_view", "fac_room_garden_view",
    "fac_elevator", "fac_upper_floors_accessible_by_elevator", "fac_room_upper_floors_accessible_by_elevator",
    "fac_entire_unit_located_on_ground_floor", "fac_room_entire_unit_located_on_ground_floor",
    "fac_upper_floors_accessible_by_stairs_only", "fac_room_upper_floors_accessible_by_stairs_only",
    "fac_wheelchair_accessible", "fac_entire_unit_wheelchair_accessible",
    "fac_room_entire_unit_wheelchair_accessible", "fac_facilities_for_disabled_guests", "fac_toilet_with_grab_rails",
]
STAY_COLS = ["row_id", "booking_hotel_id", "hotel_name", "destination_clean", "checkin_date", "num_adults",
             "num_children", "price_incl_tax_lkr_night", "meal_plan", "free_cancellation", "room_tier_name"]


OTHER_COLS = ["source_ota", "hotel_id_on_source", "hotel_name", "destination_clean", "booking_hotel_id", "checkin_date",
              "num_adults", "num_children", "price_incl_tax_lkr_night", "meal_plan", "free_cancellation"]
LIVE_STAY_EXTRA = ["fair_price_lkr", "price_vs_fair_pct", "wtb_tripcom", "wtb_agoda", "wtb_notes", "wtb_advice",
                   "wtb_site", "scraped_at_utc"]


class DataMissing(RuntimeError):
    pass


def guests_text(adults, children):
    """Same wording as where_to_book.csv: '2 adults + 1 child'."""
    a, c = int(adults), int(children)
    text = f"{a} adult{'s' if a > 1 else ''}"
    return text + (f" + {c} child{'ren' if c > 1 else ''}" if c else "")


def _read(path, **kw):
    """A CSV file, or its .gz copy (the weekly exports keep model_table.csv as model_table.csv.gz); None if neither."""
    path = Path(path)
    if not path.exists():
        path = path.with_name(path.name + ".gz")
        if not path.exists():
            return None
    return pd.read_csv(path, encoding="utf-8-sig", low_memory=False, **kw)


class HotelData:
    def __init__(self, data_dir=None, extra_dir=None, load_model=True, model_from=None, version=None,
                 margins_file=None, registration_file=None, room_rates_file=None, disaster_risk_file=None):
        self.data_dir = Path(data_dir or settings.data_dir())
        self.extra_dir = Path(extra_dir or settings.extra_dir())
        self.notes = []
        lay = settings.layout(self.data_dir, version or (model_from.version if model_from is not None else None))
        self.version, self.prefix = lay["version"], lay["prefix"]
        self.version_label, self.prices_collected = lay["label"], lay["prices_collected"]
        self.export, self.export_info = lay.get("export"), lay.get("export_info") or {}
        clean, models = lay["clean"], lay["models"]
        self.clean_dir, self.models_dir = clean, models
        if self.version == "weekly":
            self.notes.append(lay["label"] + ".")
        # Good deal / Looks high limits per town (price_margins.csv; without it the fixed 30% rule)
        self.limits = PriceLimits(margins_file or settings.price_margins_file(models))
        self.notes.append(self.limits.note)
        # SLTDA registration of every hotel (hotel_sltda_match_<date>.csv; without it "SLTDA: not checked")
        self.registration = Registration(registration_file or settings.sltda_match_file(clean))
        self.notes.append(self.registration.note)
        self.live_dir = lay["live"]
        live = lambda name, **kw: _read(self.live_dir / name, **kw)

        hotels = _read(clean / "hotels_booking.csv")
        stays = _read(clean / "model_table.csv")
        if hotels is None or stays is None:
            raise DataMissing(f"Hotel data not found in {clean}. Set C2_DATA_DIR to the hotel_preprocessing folder "
                              "(the one with output_clean_weekly/ + models_weekly/, output_clean_v5/ + models_v5_lgbm/, "
                              "or output_clean/ + models/), or C2_DATA_VERSION=weekly / november / september. "
                              "weekly needs an export first: python pipeline/c2_export.py in hotel-price-weekly.")
        # Christmas / New Year charges the price leaves out (the hotels' fine print; festive.py)
        self.festive = FestiveCharges(settings.gala_charges_file(clean))
        self.notes.append(self.festive.note)
        # the event of each date, as the weekly model learned it (weekly exports only; see events.py)
        calendar = clean / "event_calendar.csv"
        self.events = EventCalendar(calendar) if calendar.exists() else None
        # the towns of the price model and their centres (november; september uses the middle of each town's hotels)
        self.centres = _read(clean / "town_centres.csv")
        if self.centres is not None:
            self.centres = self.centres.dropna(subset=["centre_lat", "centre_lng"]).set_index("town")
        hotels_live = live("hotels_booking_live.csv")
        self.live_found = {}                     # booking_hotel_id -> when the live search found it
        if hotels_live is not None and len(hotels_live):
            hotels_live = hotels_live[~hotels_live.booking_hotel_id.isin(hotels.booking_hotel_id)]
            self.live_found = dict(zip(hotels_live.booking_hotel_id, hotels_live.get("scraped_at_utc", "")))
            hotels = pd.concat([hotels, hotels_live], ignore_index=True)

        # ---- hotels: facts + facility list + nearest hospital ----
        for c in HOTEL_NUMBER_COLS:
            if c not in hotels:
                hotels[c] = np.nan
        words = _read(clean / "hotel_words_facilities.csv")
        words_live = live("hotel_words_facilities_live.csv")
        if words is not None and words_live is not None and len(words_live):
            words_live = words_live[~words_live.booking_hotel_id.isin(words.booking_hotel_id)]
            words = pd.concat([words, words_live[[c for c in words.columns if c in words_live]]], ignore_index=True)
        if words is not None:                    # 0 / 1 facts: float32 is exact and needs half the memory
            nums = [c for c in words.columns if c != "booking_hotel_id" and pd.api.types.is_numeric_dtype(words[c])]
            words[nums] = words[nums].astype("float32")
        self.words = words
        if words is not None:
            keep = ["booking_hotel_id"] + [c for c in FAC_COLS_USED if c in words]
            hotels = hotels.merge(words[keep], on="booking_hotel_id", how="left")
        missing = [c for c in FAC_COLS_USED if c not in hotels]
        if missing:                              # all at once (one by one makes pandas slow)
            hotels = pd.concat([hotels, pd.DataFrame(0, index=hotels.index, columns=missing)], axis=1)
        hotels[FAC_COLS_USED] = hotels[FAC_COLS_USED].fillna(0)
        hotels = hotels.drop_duplicates("booking_hotel_id").set_index("booking_hotel_id", drop=False)

        self.hospitals = _read(self.extra_dir / "sl_hospitals_osm.csv")
        if self.hospitals is None:
            self.notes.append("sl_hospitals_osm.csv not found: hospital distances are unknown.")
        hotels = hotels.join(nearest_hospitals(hotels, self.hospitals))
        er, er_note = hospital_access(hotels, self.extra_dir)          # emergency unit, by road (hospitals.py)
        hotels = hotels.join(er)
        self.notes.append(er_note)
        hills, hills_note, self.hills_loaded = hill_measures(hotels, self.extra_dir)     # steep hills (hills.py)
        hotels = hotels.join(hills)
        self.notes.append(hills_note)
        self.hotels = hotels
        # what free cancellation costs at each hotel (Booking.com room tables; without them the country median)
        town_col = "town" if "town" in hotels else "destination_cluster"
        self.cancel_costs = CancellationCosts(room_rates_file or settings.room_rates_file(self.data_dir),
                                              hotels[town_col].to_dict())
        self.notes.append(self.cancel_costs.note)
        # floods / landslides / storms by district and month (DesInventar); a town's district = most of its hotels'
        town_district = {}
        if "district" in hotels:
            d = hotels[[town_col, "district"]].dropna()
            town_district = d.groupby(town_col).district.agg(lambda x: x.value_counts().index[0]).to_dict()
        self.disaster_risk = DisasterRisk(disaster_risk_file or settings.disaster_risk_file(), town_district)
        self.notes.append(self.disaster_risk.note)

        places = _read(self.extra_dir / "sl_places_osm.csv")
        self.towns = TownFinder(places, hotels, self.centres)
        if places is None:
            self.notes.append(f"sl_places_osm.csv not found: only our {len(self.towns.data_towns)} data towns can be "
                              "searched.")
        self._members = {}                       # town -> hotels in it (in_town)
        self._district_province = {}             # november: district -> province (for live hotels)
        if {"district", "province"} <= set(hotels.columns):
            dp = hotels.dropna(subset=["district", "province"])
            self._district_province = dp.groupby("district").province.agg(lambda s: s.mode().iat[0]).to_dict()

        # ---- stays: one Booking.com price per hotel + date + guests, with its fair price and where to book ----
        b = stays[(stays.source_ota == "booking")]
        if "is_extra_date" in b:
            b = b[b.is_extra_date == 0]
        b = b[b.booking_hotel_id.notna()]
        if "is_sold_out" in b:
            b = b[b.is_sold_out.fillna(0) == 0]
        b = b.sort_values("price_incl_tax_lkr_night").drop_duplicates(
            ["booking_hotel_id", "checkin_date", "num_adults", "num_children"])
        self.model_rows = b.set_index("row_id", drop=False)      # every column: what the price model needs
        self.others = stays[stays.source_ota.isin(["agoda", "tripcom"])][[c for c in OTHER_COLS if c in stays]].copy()
        s = b[[c for c in STAY_COLS if c in b]].copy()
        for c in STAY_COLS:
            if c not in s:
                s[c] = np.nan
        s["guests"] = [guests_text(a, c) for a, c in zip(s.num_adults, s.num_children)]

        pred = _read(models / f"{self.prefix}_predictions.csv")
        self.typical_rows = None                 # the starting point of the SHAP explanation (see explain.py)
        if pred is not None:
            s = s.merge(pred[["row_id", "fair_price_lkr", "price_vs_fair_pct"]], on="row_id", how="left")
            from .explain import typical_price_rows
            priced = stays[stays.source_ota == "booking"]
            if "is_extra_date" in priced:
                priced = priced[priced.is_extra_date == 0]
            self.typical_rows = typical_price_rows(priced.merge(pred[["row_id", "fair_price_lkr"]], on="row_id"),
                                                   settings.SHAP_BACKGROUND)
        else:
            s["fair_price_lkr"] = np.nan
            s["price_vs_fair_pct"] = np.nan
            self.notes.append(f"{self.prefix}_predictions.csv not found: no fair prices.")

        wtb = _read(clean / "where_to_book.csv")
        if wtb is not None:
            wtb = wtb.rename(columns={"hotel": "hotel_name", "town": "destination_clean", "check-in": "checkin_date",
                                      "Booking.com": "wtb_booking", "Trip.com": "wtb_tripcom",
                                      "Agoda (from)": "wtb_agoda", "notes": "wtb_notes", "advice": "wtb_advice",
                                      "recommended site": "wtb_site"})
            wtb = wtb.drop_duplicates(["hotel_name", "destination_clean", "checkin_date", "guests"])
            s = s.merge(wtb[["hotel_name", "destination_clean", "checkin_date", "guests", "wtb_tripcom", "wtb_agoda",
                             "wtb_notes", "wtb_advice", "wtb_site"]],
                        on=["hotel_name", "destination_clean", "checkin_date", "guests"], how="left")
        else:
            for c in ["wtb_tripcom", "wtb_agoda", "wtb_notes", "wtb_advice", "wtb_site"]:
                s[c] = np.nan
            if "agoda" in lay["sites"] or "tripcom" in lay["sites"]:
                self.notes.append("where_to_book.csv not found: only Booking.com prices are shown.")
            else:
                self.notes.append(f"The {lay['prices_collected']} prices are from Booking.com only, so Agoda and "
                                  "Trip.com prices are not compared.")
        prices_live = live("prices_live.csv")
        self.live_rows = None
        if prices_live is not None and len(prices_live):
            prices_live = prices_live[prices_live.is_sold_out.fillna(0) == 0]
            # a hotel found live earlier and collected by the daily runs since then: its collected prices are used
            prices_live = prices_live[~prices_live.booking_hotel_id.isin(set(b.booking_hotel_id))]
            self.live_rows = prices_live
            sl = prices_live[[c for c in STAY_COLS + LIVE_STAY_EXTRA if c in prices_live]].copy()
            sl["guests"] = [guests_text(a, c) for a, c in zip(sl.num_adults, sl.num_children)]
            s = pd.concat([s, sl], ignore_index=True)
        s["checkin"] = pd.to_datetime(s.checkin_date)
        self.stays = s
        self.stay_index = {k: g for k, g in s.groupby("booking_hotel_id")}

        # ---- links to the hotel on each site ----
        self.urls = {}
        urls = _read(self.extra_dir / "hotel_urls.csv", dtype={"hotel_id_on_source": str})
        urls_live = live("hotel_urls_live.csv", dtype={"hotel_id_on_source": str})
        if urls is not None and urls_live is not None:
            urls = pd.concat([urls, urls_live], ignore_index=True)
        if urls is not None:
            self.urls = {(o, i): u for o, i, u in zip(urls.source_ota, urls.hotel_id_on_source, urls.url)}
        # a Booking.com hotel id is the last part of its page address (booking.com/hotel/lk/<id>.html)
        for hid in hotels.index:
            if isinstance(hid, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", hid):
                self.urls.setdefault(("booking", hid), f"https://www.booking.com/hotel/lk/{hid}.html")
        self.same_hotel = {}                    # booking_hotel_id -> {"tripcom": id, "agoda": id}
        matches = _read(clean / "hotel_matches.csv", dtype={"hotel_id_on_source": str})
        matches_live = live("hotel_matches_live.csv", dtype={"hotel_id_on_source": str})
        if matches is not None and matches_live is not None:
            matches = pd.concat([matches, matches_live], ignore_index=True)
        if matches is not None and len(matches) and {"status", "score"} <= set(matches.columns):
            m = matches[matches.status == "matched"].sort_values("score", ascending=False)
            for bid, ota, hid in zip(m.booking_hotel_id, m.source_ota, m.hotel_id_on_source):
                self.same_hotel.setdefault(bid, {}).setdefault(ota, hid)

        # ---- photos (filled by the live search and the photo step; the other data version's photos too) ----
        self.photos = {}
        other_live = [settings.layout(self.data_dir, v)["live"] for v in settings.DATA_VERSIONS if v != self.version]
        for d in other_live + [self.live_dir]:       # this version's photos last, so they win
            photos = _read(d / "hotel_photos.csv", dtype={"booking_hotel_id": str})
            if photos is None:
                continue
            for hid, g in photos.sort_values(["booking_hotel_id", "position"]).groupby("booking_hotel_id"):
                self.photos[hid] = g[["photo_url", "thumb_url"]].to_dict("records")

        # ---- the price model (optional) ----
        self.model, self.features, self.model_info = None, None, {}
        self.cv, self.cv_note = None, None        # the cross-validation models (optional)
        if model_from is not None and model_from.model is not None:
            self.model, self.features = model_from.model, model_from.features
            self.model_info = getattr(model_from, "model_info", {})
            self.cv, self.cv_note = model_from.cv, model_from.cv_note
            self._add_word_columns()
        elif load_model:
            self._load_model(models)
            self._load_cv_models(models)
        if self.typical_rows is not None and self.words is not None:
            self.typical_rows = self.typical_rows.merge(self.words, on="booking_hotel_id", how="left",
                                                        suffixes=("", "_w"))
        if self.live_rows is not None:          # live prices already carry every model column
            live_rows = self.live_rows.set_index("row_id", drop=False)
            self.model_rows = pd.concat([self.model_rows, live_rows[[c for c in self.model_rows.columns
                                                                     if c in live_rows]]])

    def _add_word_columns(self):
        if self.words is not None:
            extra = [c for c in self.features if c in self.words.columns and c not in self.model_rows.columns]
            rows = self.model_rows.merge(self.words[["booking_hotel_id"] + extra], on="booking_hotel_id", how="left")
            self.model_rows = rows.set_index("row_id", drop=False)

    # ---- which model never saw this price's hotel (its fair price came from that model) ----
    def unseen_model(self, row_id):
        """(model, short name, label) for the model that made this row's fair price; (None, None, reason) if none."""
        if self.model is None:
            return None, None, "The price model is not loaded."
        if row_id not in self.model_rows.index:
            return None, None, "Unknown price (row_id)."
        r = self.model_rows.loc[row_id]
        if isinstance(r, pd.DataFrame):
            r = r.iloc[0]
        if self.is_live(r.get("booking_hotel_id")):
            return self.model, "final", "the price model (this hotel was found live, so the model never saw it)"
        split = r.get("split")
        if split == "test":
            return self.model, "final", "the final price model (a test hotel: the model never saw it)"
        if split == "train":
            if self.cv is None:
                return None, None, ("This hotel was used to train the price model, and the 3 cross-validation models "
                                    "that never saw it are not built yet (run: python -m src.c2.unseen_models).")
            k = self.cv["hotel_fold"].get(r.get("hotel_group_id"))
            if k is not None:
                return (self.cv["models"][k], f"cv{k + 1}",
                        f"cross-validation model {k + 1} of {len(self.cv['models'])} (it never saw this hotel)")
        return None, None, "We don't know which model made this fair price."

    def _load_cv_models(self, models):
        path = models / f"{self.prefix}_cv_models.joblib"
        if self.model is None:
            return
        if not path.exists():
            self.cv_note = (f"{path.name} not found: SHAP works only for test hotels and live hotels "
                            "(run: python -m src.c2.unseen_models).")
            return
        try:
            import joblib
            bundle = joblib.load(path)
            if list(bundle["features"]) != list(self.features):
                raise ValueError("made for a different price model")
            self.cv = bundle
        except Exception as e:
            self.cv_note = f"Cross-validation models could not be loaded ({type(e).__name__}: {str(e)[:120]})."

    # ---- small helpers for the live search ----
    def is_live(self, hotel_id):
        return hotel_id in self.live_found

    def town_centre(self, cluster):
        if self.centres is not None and cluster in self.centres.index:
            c = self.centres.loc[cluster]
            return float(c.centre_lat), float(c.centre_lng)
        g = self.hotels[self.hotels.destination_cluster == cluster]
        if len(g):
            return float(g.latitude.median()), float(g.longitude.median())
        p = self.towns.point(cluster)
        return (p[0], p[1]) if p else None

    def in_town(self, town):
        """Which hotels are in this data town (True / False per hotel, same order as self.hotels).
        september: the town Booking.com listed the hotel under.
        november: the hotel's own town (nearest town centre), or a town Booking.com listed it under if it is within
        TOWN_MEMBER_KM of that town's centre (for small towns Booking.com also shows hotels 15-50 km away)."""
        if town in self._members:
            return self._members[town]
        h = self.hotels
        if self.centres is None or "town" not in h:
            mask = (h.destination_cluster == town).to_numpy()
        else:
            searched = h["searched_towns"] if "searched_towns" in h else h.destination_cluster
            listed = searched.fillna("").astype(str).map(lambda t: town in [x.strip() for x in t.split(";")]).to_numpy()
            mask = (h["town"] == town).to_numpy()
            if town in self.centres.index:
                c = self.centres.loc[town]
                d = km(float(c.centre_lat), float(c.centre_lng), h.latitude.to_numpy(float), h.longitude.to_numpy(float))
                mask = mask | (listed & (d <= settings.TOWN_MEMBER_KM))
            else:
                mask = mask | listed
        self._members[town] = mask
        return mask

    def nearest_town(self, lat, lon):
        """november: (town, km) of the nearest of the price model's town centres; (None, nan) without centres."""
        if self.centres is None or not len(self.centres) or lat != lat or lon != lon or lat is None:
            return None, np.nan
        d = km(float(lat), float(lon), self.centres.centre_lat.to_numpy(float), self.centres.centre_lng.to_numpy(float))
        i = int(np.argmin(d))
        return self.centres.index[i], float(d[i])

    def place_columns(self, lat, lon, address_region, searched_town):
        """november: the place columns of a live hotel, with the preprocessing_v5 rules (step 4b): own town =
        nearest town centre, district from the hotel page, province from the district (else from the town)."""
        if self.centres is None:
            return {}
        town, d = self.nearest_town(lat, lon)
        district = None
        if isinstance(address_region, str) and address_region.strip():
            district = re.sub(r"\s*District$", "", address_region.strip())
        province = self._district_province.get(district)
        if province is None and town is not None:
            province = self.centres.province.get(town)
        return {"town": town, "km_from_town_centre": round(d, 2) if town is not None else np.nan,
                "kind_of_place": self.centres.kind_of_place.get(town) if town is not None else None,
                "district": district, "province": province, "searched_towns": searched_town}

    def known_chains(self):
        if "chain_group" in self.model_rows:
            return set(self.model_rows.chain_group.dropna().unique()) - {"independent", "other chain", "unknown"}
        return set()

    def _load_model(self, models):
        path = models / f"{self.prefix}_best_model.joblib"
        info_path = models / f"{self.prefix}_best_model_info.json"
        self.model_info = {}
        if not path.exists() or not info_path.exists():
            self.notes.append("Price model not found: fair prices for your dates and the what-if amounts are not shown.")
            return
        needs = "scikit-learn 1.5.2"
        try:
            import joblib
            info = json.loads(info_path.read_text(encoding="utf-8"))
            needs = f"scikit-learn {info.get('scikit_learn_version', '1.5.2')}" + (
                f" and lightgbm {info['lightgbm_version']}" if info.get("lightgbm_version") else "")
            self.model = joblib.load(path)
            self.features = info["features"]
            self.model_info = {k: info.get(k) for k in ("model", "settings", "test_result", "saved")}
            self._add_word_columns()
            missing = [c for c in self.features if c not in self.model_rows.columns]
            if missing:
                raise ValueError(f"{len(missing)} model columns missing, e.g. {missing[:3]}")
        except Exception as e:     # wrong scikit-learn / lightgbm version, missing file ...
            self.model, self.features = None, None
            self.notes.append(f"Price model could not be loaded ({type(e).__name__}: {str(e)[:120]}). "
                              f"It needs {needs} (pip install -r requirements.txt). Fair prices from "
                              f"{self.prefix}_predictions.csv are used instead.")


_lock = threading.Lock()
_data = {"obj": None}


def get_data():
    """The data, loaded on first use (about 10 seconds), then kept in memory."""
    with _lock:
        if _data["obj"] is None:
            _data["obj"] = HotelData()
        return _data["obj"]


def reload_data():
    """Read the files again (after the live search added hotels), keeping the loaded price model."""
    with _lock:
        old = _data["obj"]
        _data["obj"] = HotelData(old.data_dir, old.extra_dir, model_from=old) if old else HotelData()
        return _data["obj"]


def set_data(obj):
    """For tests: use a different data object."""
    with _lock:
        _data["obj"] = obj