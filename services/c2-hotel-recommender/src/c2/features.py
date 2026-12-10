"""
Gap 2 + Gap 5: is each hotel feature true, false or not sure - and is it true NOW?

Step 1. What the listing says (Booking.com facts and facility list).      -> yes / no / unknown
Step 2. What trusted reviews say (Component 1's verified facts: sentences from its trusted reviews)
                                                                          -> confirmed / contradicted / silent
        A sentence contradicts a feature only when a "missing / not working" phrase is tied to that feature in the
        same part of the sentence ("the pool was closed", "no lift", "WiFi did not work"); "the pool area was dirty"
        or "great pool, but the room was noisy" do not take the pool away. Checked on Component 1's real export
        (1 Dec 2026, 303 hotels): the loose rule used before turned "pool: yes" into "no" for 22 hotels, mostly
        wrongly (e.g. "The swimming pool shower was not working").
Step 3. Put them together:
        reviews contradict      -> "no"        ("listed, but reviews say the pool was closed for repairs")
        reviews confirm         -> "yes"       ("listed, and reviews agree")
        reviews silent          -> the listing ("yes: listed, not checked by reviews" / "no" / "not sure")

near_hospital is measured, not claimed: driving time to the nearest hospital with an emergency unit (hospitals.py),
or - without that file - the straight-line distance to the nearest OpenStreetMap hospital.
flat_ground (not on a steep hill) is measured too: the slope of the ground around the hotel (hills.py); trusted
reviews that say "steep hill" or "many steps" can still turn it into a no.
"""
import math
import re

from . import settings
from .hills import flat_ground
from .hospitals import clean_name

FEATURE_WORDS = ["quiet", "beach", "pool", "wifi", "breakfast", "parking", "view", "ac", "family_room", "spa",
                 "nature", "near_hospital", "low_steps", "wheelchair_access", "flat_ground"]
NICE_NAME = {"quiet": "quiet", "beach": "on or near the beach", "pool": "pool", "wifi": "WiFi",
             "breakfast": "breakfast", "parking": "parking", "view": "a view", "ac": "air conditioning",
             "family_room": "family rooms", "spa": "spa", "nature": "nature / garden",
             "near_hospital": "near a hospital", "low_steps": "few steps / lift",
             "wheelchair_access": "wheelchair access", "flat_ground": "not on a steep hill",
             # not from the listing or reviews: the SLTDA register (registration.py, added by the ranker)
             "registered": "registered with SLTDA (licence valid)"}


def _v(h, col):
    try:
        x = float(h.get(col))
        return None if math.isnan(x) else x
    except (TypeError, ValueError):
        return None


def _any(h, *cols):
    return any((_v(h, c) or 0) >= 1 for c in cols)


def listing_evidence(h):
    """What the Booking.com listing says about each feature: {feature: (yes/no/unknown, reason)}."""
    complete = (_v(h, "details_complete") or 0) == 1      # full facility list collected -> "not listed" means no
    absent = ("no", "not listed") if complete else ("unknown", "facility list not complete")
    out = {}

    def simple(feature, cols, label):
        out[feature] = ("yes", f"{label} listed") if _any(h, *cols) else absent

    simple("pool", ["has_pool", "n_pools"], "pool")
    simple("beach", ["is_beachfront", "has_private_beach", "fac_beachfront", "fac_private_beach_area"], "beachfront")
    simple("spa", ["has_spa", "fac_spa_and_wellness_center", "fac_spa_facilities"], "spa")
    simple("ac", ["rooms_air_conditioning", "fac_air_conditioning", "fac_room_air_conditioning"], "air conditioning")
    simple("family_room", ["has_family_rooms"], "family rooms")
    simple("view", ["rooms_sea_view", "fac_sea_view", "fac_room_sea_view", "fac_mountain_view",
                    "fac_room_mountain_view", "fac_room_lake_view", "fac_room_river_view", "fac_landmark_view",
                    "fac_room_landmark_view", "fac_view", "fac_room_view"], "rooms with a view")

    if _any(h, "fac_internet_no_internet_access_available"):
        out["wifi"] = ("no", "listing says no internet")
    else:
        simple("wifi", ["has_free_wifi", "fac_free_wifi"], "free WiFi")
    if _any(h, "fac_parking_no_parking_available"):
        out["parking"] = ("no", "listing says no parking")
    else:
        simple("parking", ["has_free_parking", "fac_free_parking", "fac_parking", "fac_private_parking"], "parking")

    bf = _v(h, "offers_breakfast_rate")
    out["breakfast"] = (("yes", "breakfast rates offered") if bf == 1 else
                        ("no", "no breakfast rate offered") if bf == 0 else ("unknown", "breakfast not known"))

    town_km = _v(h, "km_from_town_centre")
    if _any(h, "rooms_soundproofing", "fac_soundproof_rooms", "fac_soundproofing", "fac_room_soundproofing"):
        out["quiet"] = ("yes", "soundproof rooms listed")
    elif town_km is not None and town_km >= settings.QUIET_KM_FROM_CENTRE:
        out["quiet"] = ("yes", f"{town_km:.1f} km from the town centre")
    else:
        out["quiet"] = ("unknown", "no soundproofing listed, close to the town centre")

    if _any(h, "has_garden", "fac_garden", "fac_garden_view", "fac_room_garden_view", "fac_mountain_view",
            "fac_room_mountain_view"):
        out["nature"] = ("yes", "garden or mountain view listed")
    elif town_km is not None and town_km >= 3:
        out["nature"] = ("yes", f"outside the town ({town_km:.1f} km from the centre)")
    else:
        out["nature"] = ("unknown", "no garden listed")

    if _any(h, "fac_elevator", "fac_upper_floors_accessible_by_elevator",
            "fac_room_upper_floors_accessible_by_elevator", "fac_entire_unit_located_on_ground_floor",
            "fac_room_entire_unit_located_on_ground_floor"):
        out["low_steps"] = ("yes", "lift or ground-floor rooms listed")
    elif _any(h, "fac_upper_floors_accessible_by_stairs_only", "fac_room_upper_floors_accessible_by_stairs_only"):
        out["low_steps"] = ("no", "upper floors by stairs only")
    else:
        out["low_steps"] = ("unknown", "no lift or ground-floor information")

    if _any(h, "fac_wheelchair_accessible", "fac_entire_unit_wheelchair_accessible",
            "fac_room_entire_unit_wheelchair_accessible", "has_disabled_facilities",
            "fac_facilities_for_disabled_guests"):
        out["wheelchair_access"] = ("yes", "wheelchair access listed")
    else:
        out["wheelchair_access"] = absent if complete else ("unknown", "facility list not complete")

    out["near_hospital"] = near_hospital(h)
    out["flat_ground"] = flat_ground(h)
    return out


# ---- what trusted reviews say (Component 1) ----
# Words after / before "pool" that are about something else: "pool table" (snooker), "no pool towels",
# "natural pool" (a river pool), "plunge pool" / "hot tub pool" in a room - found in C1's 3 Dec 2026 export
_POOL = (r"(?<!natural )(?<!rock )(?<!plunge )(?<!tub )(?<!kids )(?<!car )\bpool\b"
         r"(?!\s*(?:table|towels?|furniture|chairs?|loungers?|beds?|lights?|shower|boy|attendant|cleaning|/\s*snooker"
         r"|in the river))")
FACT_TOPIC = {
    "pool": _POOL, "wifi": r"wi-?fi|internet", "view": r"\bview\b", "breakfast": r"breakfast",
    "ac": r"air ?con|\ba/c\b", "low_steps": r"\blift\b|elevator|stairs|\bsteps\b",
    "wheelchair_access": r"wheelchair|\bramp", "beach": r"\bbeach\b", "parking": r"parking", "spa": r"\bspa\b",
    "family_room": r"family room", "nature": r"garden|nature|birds",
    "quiet": r"nois|quiet|peaceful|\bloud\b|traffic", "flat_ground": r"steep|\bup ?hill|hillside|\bclimb",
}
_STATE = (r"(?:closed(?! (?:until|till|after|before|at|from|between|during|in the (?:morning|evening)|at night))"
          r"|not working|not work|n't work|did not work|does not work|broken|out of order|"
          r"under (?:repair|maintenance|renovation|construction)|unusable|not (?:open|available|usable)|drained|empty)")
# the feature, then (optionally) "was / is / has been", then the state: "the pool was closed", "pool under repair",
# "WiFi not working" - but not "the pool shower was not working" or "the pool lights were broken"
_THEN = r"\s+(?:area\s+|connection\s+|signal\s+)?(?:(?:was|is|has been|had been|seems|seemed)\s+)?" + _STATE
# "missing / not working" tied to the feature (same part of the sentence)
MISSING = {
    "pool": r"\bno (?:swimming )?" + _POOL + "|" + _POOL + _THEN,
    "wifi": r"\bno (?:wi-?fi|internet)\b(?!\s*(?:code|password|details))|(?:wi-?fi|internet)\b" + _THEN
            + r"|(?:wi-?fi|internet)\s+(?:was\s+|is\s+)?(?:very slow|too slow|very weak|kept dropping|not available)",
    "ac": r"\bno (?:air ?con\w*|a/?c)\b|(?:air ?con\w*|\ba/?c)\b" + _THEN
          + r"|(?:air ?con\w*|\ba/?c)\s+(?:was\s+|is\s+)?(?:very\s+|too\s+|a bit\s+)?(?:weak|not cooling)",
    "low_steps": r"\bno (?:lift|elevator)\b|(?:\blift|elevator)\b" + _THEN
                 + r"|(?:many|lots of|lot of|flights of) (?:steep )?(?:stairs|steps)|stairs only"
                   r"|had to (?:use|climb|take) the stairs",
    "wheelchair_access": r"not (?:wheelchair )?accessible|no ramp|not suitable for (?:a )?wheelchair",
    "beach": r"\bno beach\b|beach (?:access )?(?:was |is )?(?:closed|not accessible|blocked)",
    "parking": r"\bno (?:car )?parking\b|parking (?:was |is )?(?:not available|full)|"
               r"(?:does not|doesn't) have[^,]{0,40}parking",
    "breakfast": r"\bno breakfast\b|breakfast (?:was |is )?(?:not (?:included|available|served)|closed)",
    "view": r"\bno views?\b|view (?:was |is )?(?:blocked|obstructed)",
    "spa": r"\bno spa\b|\bspa\b" + _THEN,
    "family_room": r"\bno family rooms?\b",
    "nature": r"\bno garden\b",
    "quiet": r"\bnois[ey]\b|\bnoise\b|\bloud\b|not (?:very )?quiet",
    # a climb to the hotel, not "climbing Lion Rock"
    "flat_ground": r"steep|\bup ?hill|hillside|climb(?:ing)? (?:up )?(?:to|the) (?:hotel|property|room|stairs|steps|"
                   r"road|path|hill)",
}
_PARTS = re.compile(r"[.;!?]|\bbut\b|\bhowever\b|\balthough\b|\bthough\b|\bwhile\b|\bexcept\b", re.I)
GOOD = re.compile(r"clean|great|good|fast|strong|lovely|beautiful|amazing|excellent|well kept|worked well|quiet|"
                  r"peaceful|fresh|easy access|ground floor", re.I)
# Quiet said the other way round: "far from noise", "away from the loud main street", "no traffic noise" (3 Dec 2026)
QUIET_OK = re.compile(r"(?:away|far|free|escape[ds]?|removed|shielded) from|\bno (?:\w+ )?noise|without (?:\w+ ){0,6}"
                      r"(?:noise|loud)|noise[- ]free|not (?:too |very |at all )?(?:noisy|loud)"
                      r"|noise (?:is|was)(?:n't| not) (?:an? |at all )?(?:issue|problem)", re.I)
# "on or near the beach" is confirmed only by where the beach is, not by any nice word next to "beach"
# ("a day on the beach", "Great stay at X Beach Resort" are not about the hotel's place) (3 Dec 2026)
BEACH_NEAR = re.compile(
    r"(?:near|close to|next to|opposite|across (?:the road )?from|in front of|front of|steps? (?:from|to|away from)"
    r"|walk(?:ing)? (?:distance )?(?:from|to)|min(?:ute)?s?(?: walk)? (?:from|to|away from)|access to|view of"
    r"|overlook\w*|facing|(?:right|directly|located|situated|is|was) on) (?:the )?(?:\w+ ){0,2}beach"
    r"|beach ?front|beach access|beach (?:is|was) (?:right |just |only )?(?:in front|across|nearby|close|next|steps"
    r"|a (?:short|few|two|2|5|minute))", re.I)


def review_evidence(c1):
    """{feature: (confirmed/contradicted, reason)} from Component 1's facts and aspect scores."""
    out = {}
    if not c1:
        return out
    for fact in c1.get("verified_aspect_facts") or []:
        for part in _PARTS.split(fact):
            for feature, topic in FACT_TOPIC.items():
                if not re.search(topic, part, re.I):
                    continue
                if feature == "quiet" and QUIET_OK.search(part):
                    if feature not in out:
                        out[feature] = ("confirmed", fact)
                elif re.search(MISSING[feature], part, re.I):
                    out[feature] = ("contradicted", fact)
                elif feature not in out and (BEACH_NEAR.search(part) if feature == "beach" else GOOD.search(part)):
                    out[feature] = ("confirmed", fact)
    # (Component 1's "wifi" aspect score is not used: in its 1 Dec 2026 export it follows the hotel's overall rating
    # (r = 0.88), not Booking.com's WiFi score (r = 0.17), so it says little about the WiFi itself.)
    return out


def near_hospital(h):
    """(status, why). With hospitals.py's data: a hospital WITH AN EMERGENCY UNIT within NEAR_HOSPITAL_MINUTES by
    car (OSRM, no traffic). Without it: the old rule, any hospital within NEAR_HOSPITAL_KM in a straight line."""
    minutes = _v(h, "er_min_drive")
    if minutes is not None:
        name = clean_name(h.get("er_name")) or "a hospital"
        road = _v(h, "er_km_road")
        how = (f", {road:.1f} km by road" if road is not None and h.get("er_how") == "road"
               else ", estimated from the straight line")
        text = f"about {minutes:.0f} min by car to {name} (emergency unit{how}; no traffic)"
        if minutes <= settings.NEAR_HOSPITAL_MINUTES:
            return ("yes", text)
        return ("no", "nearest hospital with an emergency unit: " + text)
    hosp_km = _v(h, "nearest_hospital_km")
    if hosp_km is None:
        return ("unknown", "hospital distance not known")
    if hosp_km <= settings.NEAR_HOSPITAL_KM:
        return ("yes", f"{hosp_km:.1f} km to {h.get('nearest_hospital')}")
    return ("no", f"nearest hospital {hosp_km:.1f} km away")


def check_features(h, c1):
    """Final answer for every feature: {feature: {"status": yes/no/not sure, "listing": .., "reviews": .., "why": ..}}."""
    listing, reviews = listing_evidence(h), review_evidence(c1)
    result = {}
    for f in FEATURE_WORDS:
        l_status, l_reason = listing.get(f, ("unknown", ""))
        r_status, r_reason = reviews.get(f, (None, None))
        if f == "near_hospital":                       # measured, reviews do not change it
            status = {"yes": "yes", "no": "no"}.get(l_status, "not sure")
            why = l_reason
        elif r_status == "contradicted":
            status = "no"
            said = "measured as gentle ground" if f == "flat_ground" else "listed"
            why = (f"{said}, but reviews say: {r_reason}" if l_status == "yes" else f"reviews say: {r_reason}")
        elif r_status == "confirmed":
            status = "yes"
            why = f"{l_reason}, and reviews agree" if l_status == "yes" else f"reviews say: {r_reason}"
        else:
            status = {"yes": "yes", "no": "no"}.get(l_status, "not sure")
            why = l_reason + (", not checked by reviews" if l_status == "yes" and f != "flat_ground" else "")
        result[f] = {"status": status, "listing": l_status, "reviews": r_status or "no review information",
                     "why": why}
    return result
