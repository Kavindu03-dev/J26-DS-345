"""
Reading single review fields from the text the review sites show (added 2026-12-01).

Booking.com shows a review's score as "Scored 10" / "Scored 8.0" and the reviewer as two lines
"Linda" / "United Kingdom". Google Maps shows a hotel review's score as "4/5". Before these helpers the
scrapers missed both, so every Booking.com review was saved with the fallback score 8.0, every Booking.com
reviewer with the country "Unknown", and almost every Google Maps review with 5.0.
Only the reading is fixed here: what Component 1 does with the values is unchanged.
"""

import random
import re

_BOOKING_SCORE = re.compile(r"(?<![\d.])(10(?:\.0+)?|[0-9](?:\.[0-9]+)?)(?![\d.])")
_OUT_OF_5 = re.compile(r"(?<![\d.])([0-5](?:[.,][0-9]+)?)\s*/\s*5(?![\d])")
_STARS = re.compile(r"(?<![\d.])([0-5](?:[.,][0-9]+)?)\s*(?:stars?|out of 5)", re.I)
_REVIEW_COUNT = re.compile(r"^\s*([0-9][0-9,]*)\s+reviews?\s*$", re.I)


def parse_booking_score(text):
    """Score of one Booking.com review on its 1-10 scale, or None if the text has no score.

    "Scored 10\\n10" -> 10.0, "Scored 8.0\\n8.0" -> 8.0, "7.5" -> 7.5, "" -> None.
    """
    if text is None:
        return None
    match = _BOOKING_SCORE.search(str(text))
    if not match:
        return None
    value = float(match.group(1))
    return value if 1.0 <= value <= 10.0 else None


def split_booking_avatar(text):
    """Split the reviewer box of a Booking.com review card.

    Returns (author_key, country, review_count):
    - author_key: the whole box text, trimmed - the same text the scraper used before as the reviewer's
      name, so review ids and anonymised author ids stay exactly as in the data already collected;
    - country: the last line ("United Kingdom"), or "Unknown";
    - review_count: a "12 reviews" line if Booking.com shows one, else None (Booking.com does not show it now).
    """
    raw = str(text or "").strip()
    if not raw:
        return "Guest", "Unknown", None
    lines = [line.strip() for line in raw.split("\n") if line.strip()]
    count = None
    rest = []
    for line in lines[1:]:
        m = _REVIEW_COUNT.match(line)
        if m:
            count = int(m.group(1).replace(",", ""))
        else:
            rest.append(line)
    country = rest[-1] if rest else "Unknown"
    return raw, country, count


def parse_google_score(aria_label="", score_text=""):
    """Score of one Google Maps review on its 1-5 scale, or None.

    Google shows places' reviews with star icons ("4 stars") and hotels' reviews as text ("4/5").
    """
    for text, pattern in ((score_text, _OUT_OF_5), (aria_label, _OUT_OF_5), (aria_label, _STARS)):
        match = pattern.search(str(text or ""))
        if match:
            value = float(match.group(1).replace(",", "."))
            if 1.0 <= value <= 5.0:
                return value
    return None


def clean_google_date(text):
    """Google Maps review date without the site note: "4 months ago on \nGoogle" -> "4 months ago"."""
    if text is None:
        return ""
    return re.sub(r"\s+on\s*(?:\S.*)?$", "", " ".join(str(text).split()), flags=re.I).strip()


# ---------- random sample of a hotel's Booking.com reviews (added 2026-12-01) ----------

def choose_random_pages(total_pages, pages_wanted, seed_text):
    """Which review pages to read for a random sample of a hotel's reviews.

    10 reviews per page, so 5 pages = 50 reviews. If the hotel has no more pages than that, all its pages are
    read (all its reviews). Otherwise `pages_wanted` different pages are picked at random. The pick depends only on
    the hotel (seed_text) and its number of pages, so the same sample can be drawn again.
    """
    total = max(1, int(total_pages or 1))
    want = max(1, int(pages_wanted or 1))
    if total <= want:
        return list(range(1, total + 1))
    rng = random.Random(f"{seed_text}|{total}")
    return sorted(rng.sample(range(1, total + 1), want))


def spare_pages(total_pages, chosen, n_spare, seed_text):
    """Up to `n_spare` more random pages, read only if the chosen pages give fewer reviews than wanted
    (some reviews have a score but no text, and are not saved)."""
    total = max(1, int(total_pages or 1))
    left = [p for p in range(1, total + 1) if p not in set(chosen)]
    if not left or n_spare <= 0:
        return []
    rng = random.Random(f"{seed_text}|{total}|spare")
    return rng.sample(left, min(n_spare, len(left)))


def visit_order(pages, total_pages):
    """Order to read the chosen pages with the fewest clicks.

    Booking.com shows buttons only for the first two pages, the last two and two either side of the current page,
    so the first half is read going forward from page 1 and the second half going backward from the last page.
    """
    half = max(1, int(total_pages or 1)) / 2.0
    first = sorted(p for p in pages if p <= half)
    second = sorted((p for p in pages if p > half), reverse=True)
    return first + second


def next_page_click(shown_pages, target):
    """The shown page button to click next on the way to `target` (the target itself when it is shown)."""
    shown = [int(n) for n in shown_pages or []]
    if not shown:
        return None
    return min(shown, key=lambda n: (abs(n - target), n))


def english_review_count(option_texts):
    """Counts from Booking.com's review-language box: ("All (1668)", "English (1359)", ...) -> (1668, 1359).

    None for a count that is not shown (e.g. no English option = no English reviews).
    """
    total = english = None
    for text in option_texts or []:
        m = re.match(r"\s*(.+?)\s*\(([\d,]+)\)\s*$", str(text))
        if not m:
            continue
        name, count = m.group(1).lower(), int(m.group(2).replace(",", ""))
        if name == "all":
            total = count
        elif name.startswith("english"):
            english = count
    return total, english


# Words Booking.com shows as a review's title when the guest wrote no title (the score band)
BOOKING_SCORE_WORDS = {
    "exceptional", "wonderful", "superb", "fabulous", "very good", "good", "pleasant", "fair", "okay", "ok",
    "passable", "decent", "review score", "disappointing", "poor", "very poor", "bad", "very bad",
}


def is_score_word_only(title, positive, negative):
    """True for a review with no written text: no liked / disliked text and only a score word as its title."""
    if (positive or "").strip() or (negative or "").strip():
        return False
    return (title or "").strip().strip(".!").lower() in BOOKING_SCORE_WORDS or not (title or "").strip()
