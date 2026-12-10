"""
Language Validation & English Text Filter Module.
Filters out non-English reviews using langdetect with fast heuristic fallbacks.
"""

import re
import sys
from pathlib import Path

try:
    from langdetect import detect, DetectorFactory
    DetectorFactory.seed = 0
    LANGDETECT_AVAILABLE = True
except ImportError:
    LANGDETECT_AVAILABLE = False

COMMON_ENGLISH_WORDS = {
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i",
    "it", "for", "not", "on", "with", "he", "as", "you", "do", "at",
    "this", "but", "his", "by", "from", "they", "we", "say", "her", "she",
    "or", "an", "will", "my", "one", "all", "would", "there", "their", "what",
    "hotel", "room", "stay", "clean", "staff", "breakfast", "good", "great",
    "place", "view", "location", "nice", "service", "food", "pool", "bed"
}

# A review with at least this many words must have this share of common English words (added 2026-12-01).
LONG_REVIEW_WORDS = 15
LONG_REVIEW_MIN_ENGLISH_SHARE = 0.12


def is_english_heuristic(text: str) -> bool:
    """Fast lexical heuristic fallback to check if a review is in English.

    Fixed 2026-12-01: a long review (15+ words) now needs the same 12% share of common English words, counted
    over ALL its words (also accents, Cyrillic, Tamil ...). Before, any 3 common words ("in", "we", "hotel")
    were enough, and non-Latin words were not counted at all, so long German, Dutch or Russian reviews passed
    (565 of the 39,399 reviews in the 28 Nov data). Short reviews keep the old rule ("Very Good" stays English).
    """
    if not text:
        return False

    all_words = re.findall(r"[^\W\d_]{2,}", text.lower())
    if len(all_words) >= LONG_REVIEW_WORDS:
        english = sum(1 for w in all_words if w in COMMON_ENGLISH_WORDS)
        return english / len(all_words) >= LONG_REVIEW_MIN_ENGLISH_SHARE

    words = re.findall(r'\b[a-zA-Z]{2,}\b', text.lower())
    if not words:
        return False
    
    match_count = sum(1 for w in words if w in COMMON_ENGLISH_WORDS)
    ratio = match_count / len(words)
    return ratio >= 0.12 or match_count >= 3

def is_english(text: str) -> bool:
    """
    Validates if the review text is written in English.
    Uses langdetect where available, falling back to lexical heuristics.
    """
    if not text or len(text.strip()) < 5:
        return False
    
    clean = " ".join(text.split())
    
    if LANGDETECT_AVAILABLE:
        try:
            detected_lang = detect(clean)
            if detected_lang == "en":
                return True
        except Exception:
            pass
            
    return is_english_heuristic(clean)
