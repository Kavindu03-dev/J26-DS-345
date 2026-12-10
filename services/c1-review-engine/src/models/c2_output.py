"""
Component 2 output helpers (added 2026-11-28, with the Component 1 owner's agreement).

These helpers only PASS ON Component 1's existing results in the form Component 2 (hotel ranking + fair price)
needs. They do not change how trust, suspicious reviews, aspect scores or time decay are calculated:
  - booking_hotel_id : the Booking.com hotel id = the last part of the hotel's Booking.com URL
                       ("https://www.booking.com/hotel/lk/orchard-house-galle.html" -> "orchard-house-galle"),
                       so Component 2 can join on the same id it uses.
  - trusted review   : a review that Component 1's trust engine did NOT flag as suspicious (is_suspicious = 0),
                       passed on with its trust score.
  - quality_rating   : Component 1's time_decay_rating (1-5). overall_trust_score (0-10) says how genuine the
                       reviews are, so Component 2 uses time_decay_rating for "how good is the hotel".
"""

import re
from typing import Any, Dict, Optional

C2_REVIEW_FIELDS = [
    "booking_hotel_id", "c1_hotel_id", "hotel_name", "review_id", "source_platform",
    "review_date", "review_date_text", "stay_date", "rating_score",
    "review_title", "positive_text", "negative_text", "review_text",
    "traveler_type", "room_type", "trust_score", "is_suspicious",
]

CONTRACT_FIELDS = ["aspect_scores", "overall_trust_score", "time_decay_rating", "verified_aspect_facts",
                   "last_updated"]

_BOOKING_URL = re.compile(r"booking\.com/hotel/[a-z]{2}/([^/?#]+?)(?:\.[a-z]{2}(?:-[a-z]{2})?)?\.html", re.IGNORECASE)


def booking_hotel_id_from_url(url: Any) -> Optional[str]:
    """'https://www.booking.com/hotel/lk/cinnamon-red-colombo.en-gb.html?aid=1' -> 'cinnamon-red-colombo'."""
    m = _BOOKING_URL.search(str(url or ""))
    return m.group(1) if m else None


def is_suspicious_flag(value: Any) -> Optional[bool]:
    """The is_suspicious value written by stage 04 (0 / 1). None if it is missing."""
    s = str(value if value is not None else "").strip().lower()
    if s in ("1", "1.0", "true", "yes"):
        return True
    if s in ("0", "0.0", "false", "no"):
        return False
    return None


def iso_review_date(raw: Any, trust_engine) -> str:
    """The review date as YYYY-MM-DD with Component 1's own date reader (TrustEngine.parse_review_date).
    Empty when the date cannot be read: that reader returns its reference date for unknown text, and passing
    that on would look like a real date. Relative dates ("3 months ago") are counted from the same reference date
    the trust engine uses."""
    text = str(raw or "").strip()
    if not text:
        return ""
    d = trust_engine.parse_review_date(text)
    if d == trust_engine.ref_date and trust_engine.ref_date.strftime("%Y") not in text:
        return ""
    return d.strftime("%Y-%m-%d")


def trusted_review_row(review: Dict[str, Any], booking_id: str, trust_engine) -> Dict[str, Any]:
    """One row of c2_trusted_reviews.csv.gz (Component 1's values, unchanged)."""
    return {
        "booking_hotel_id": booking_id,
        "c1_hotel_id": review.get("hotel_id", ""),
        "hotel_name": review.get("hotel_name", ""),
        "review_id": review.get("review_id", ""),
        "source_platform": review.get("source_platform", ""),
        "review_date": iso_review_date(review.get("review_date"), trust_engine),
        "review_date_text": review.get("review_date", ""),
        "stay_date": review.get("stay_date", ""),
        "rating_score": review.get("rating_score", ""),
        "review_title": review.get("review_title", ""),
        "positive_text": review.get("positive_text", ""),
        "negative_text": review.get("negative_text", ""),
        "review_text": review.get("review_text", ""),
        "traveler_type": review.get("traveler_type", ""),
        "room_type": review.get("room_type", ""),
        "trust_score": review.get("trust_score", ""),
        "is_suspicious": 0,
    }


def c2_hotel_record(booking_id: str, c1_id: str, meta: Dict[str, Any], profile: Dict[str, Any],
                    reviews_total: int, trusted_reviews: int, newest_trusted_review: str) -> Dict[str, Any]:
    """One hotel of c2_hotels.json: the contract fields from hotel_aspect_profiles.json (unchanged) plus the
    ids and counts Component 2 needs. No prices (Component 2 has its own)."""
    return {
        "hotel_id": booking_id,            # contract field, in Component 2's id (the Booking.com hotel id)
        "booking_hotel_id": booking_id,
        "c1_hotel_id": c1_id,
        "hotel_name": meta.get("hotel_name", ""),
        "city": meta.get("city", ""),
        "district": meta.get("district", ""),
        **{k: profile.get(k) for k in CONTRACT_FIELDS},
        "quality_rating": profile.get("time_decay_rating"),
        "quality_rating_scale": "1-5, = time_decay_rating (trust- and time-weighted guest rating)",
        "reviews_total": reviews_total,
        "trusted_reviews": trusted_reviews,
        "suspicious_reviews": reviews_total - trusted_reviews,
        "newest_trusted_review": newest_trusted_review or None,
    }
