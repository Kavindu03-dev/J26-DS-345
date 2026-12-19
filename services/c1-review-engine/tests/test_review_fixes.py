"""
Tests for the review-reading fixes of 1 Dec 2026 (Component 1's concept unchanged):
- Booking.com review score and reviewer country are read from the card text (before: always 8.0 / "Unknown");
- Google Maps hotel review score "4/5" is read (before: almost always 5.0);
- the English check catches long non-English reviews;
- each review site's own score scale is used (before: 5 or less was taken as "out of 5", also for Booking.com);
- the export step uses the scores re-read by `--refresh-scores`.
The scraper has its own `src` package, so its files are loaded by path or run in a separate Python.
"""

import csv
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRAPER = ROOT / "scraper"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models.trust_engine import TrustEngine, review_score_on_10  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fields = _load("c1_review_fields", SCRAPER / "src" / "processing" / "review_fields.py")
language = _load("c1_language_filter", SCRAPER / "src" / "processing" / "language_filter.py")


# ---------- Booking.com card fields (texts as the page shows them, 1 Dec 2026) ----------

@pytest.mark.parametrize("text, expected", [
    ("Scored 10\n10", 10.0),
    ("Scored 8.0\n8.0", 8.0),
    ("Scored 5.0\n5.0", 5.0),
    ("Scored 2.0", 2.0),
    ("7.5", 7.5),
    ("", None),
    ("N/A", None),
    ("Scored 0", None),
    ("Scored 100", None),
    (None, None),
])
def test_booking_score(text, expected):
    assert fields.parse_booking_score(text) == expected


def test_booking_avatar_keeps_old_name_key_and_reads_country():
    key, country, count = fields.split_booking_avatar("Linda\nUnited Kingdom")
    # the whole box text stays the name key, exactly what the old reader used -> same review ids as before
    assert key == "Linda\nUnited Kingdom"
    assert country == "United Kingdom"
    assert count is None
    assert fields.split_booking_avatar("  Omer\nIsrael \n") == ("Omer\nIsrael", "Israel", None)
    assert fields.split_booking_avatar("Linda") == ("Linda", "Unknown", None)
    assert fields.split_booking_avatar("") == ("Guest", "Unknown", None)
    assert fields.split_booking_avatar("Sam\n3 reviews\nIndia") == ("Sam\n3 reviews\nIndia", "India", 3)


def test_booking_reader_code_is_fixed():
    code = (SCRAPER / "src" / "extractors" / "booking_extractor.py").read_text(encoding="utf-8")
    assert "split('\\\\n')" not in code          # the old split looked for a backslash
    assert "avatarText" in code and "scoreText" in code
    assert "compound_key = (hotel_id, anonymize_author(author_name), rev_date, title)" in code


# ---------- Google Maps ----------

@pytest.mark.parametrize("aria, text, expected", [
    ("", "5/5", 5.0),
    ("", "4/5", 4.0),
    ("", " 2 / 5 ", 2.0),
    ("4 stars", "", 4.0),
    ("1 star", "", 1.0),
    ("Rated 3.0 out of 5", "", 3.0),
    ("Photo of Hester Dykman", "", None),
    ("", "", None),
])
def test_google_score(aria, text, expected):
    assert fields.parse_google_score(aria, text) == expected


@pytest.mark.parametrize("text, expected", [
    ("4 months ago on \nGoogle", "4 months ago"),
    ("a week ago on \nTripadvisor", "a week ago"),
    ("2 months ago", "2 months ago"),
    ("", ""),
    (None, ""),
])
def test_google_date(text, expected):
    assert fields.clean_google_date(text) == expected


def test_google_reader_code_reads_hotel_layout():
    code = (SCRAPER / "src" / "extractors" / "google_maps_extractor.py").read_text(encoding="utf-8")
    assert "span.fzvQIb" in code and "span.xRkPPb" in code
    assert '"rating_score": score_val' in code


def test_booking_same_review_found_by_its_text():
    code = (SCRAPER / "src" / "extractors" / "booking_extractor.py").read_text(encoding="utf-8")
    assert "compound_key in self.existing_keys or content_key in self.existing_content" in code
    assert "old_id = rev_id if rev_id in to_fix else self.existing_content.get(content_key)" in code
    # the refresh only re-opens reviews saved by the old reader (country never read)
    assert '(row.get("author_country") or "Unknown") == "Unknown"' in code
    # a restarted refresh skips hotels it already finished
    assert 'self.checkpoint.state.setdefault("score_refreshed_hotels", []).append(hotel_url)' in code


# ---------- English check ----------

GERMAN = ("Die Unterkunft war die beste die wir auf unserer Reise hatten. Es hat einfach alles gestimmt, das "
          "Frühstück war das beste was wir hatten und das Personal war sehr freundlich")
DUTCH = ("Good Een super lieve host en een toplocatie. De host stond steeds voor ons klaar en bood ons eten aan "
         "laat op de avond. Maakte dit zelf voor ons klaar.")
RUSSIAN = ("Good Хорошее расположение, тихое место, слышен только шум реки. Странные номера, нет розетки рядом "
           "с кроватью, окна странные, но персонал хороший и завтрак")
ENGLISH = ("The room was clean and the staff were very friendly. Breakfast by the pool was great and the view "
           "of the river from our balcony was lovely. We would stay again.")


def test_long_non_english_reviews_are_caught():
    for text in (GERMAN, DUTCH, RUSSIAN):
        assert language.is_english_heuristic(text) is False, text[:40]


def test_mixed_review_with_many_english_words_still_passes():
    # known limit: a foreign review full of English hotel words can still pass (32 of 589 long ones in the data)
    mixed = ("Very Good Wir haben uns in dem Hotel sehr wohl gefühlt, das Zimmer war groß und sauber, das Personal "
             "sehr freundlich und das Frühstück am Pool war ein Highlight unserer Reise")
    assert language.is_english_heuristic(mixed) is True


def test_english_and_short_reviews_unchanged():
    assert language.is_english_heuristic(ENGLISH) is True
    assert language.is_english_heuristic("Very Good") is True
    assert language.is_english_heuristic("Exceptional Excellent place") is True
    assert language.is_english_heuristic("Good Food") is True
    assert language.is_english_heuristic("Good. Clean room, nice staff, great food and quiet") is True


# ---------- each site's own score scale ----------

def test_score_scale_by_site():
    assert review_score_on_10(5.0, "Booking.com") == 5.0     # before: doubled to 10
    assert review_score_on_10(4.0, "Booking.com") == 4.0     # before: 8
    assert review_score_on_10(9.0, "Booking.com") == 9.0
    assert review_score_on_10(5.0, "Google Maps") == 10.0
    assert review_score_on_10(3.0, "TripAdvisor") == 6.0
    # unknown site: the old guess
    assert review_score_on_10(5.0, None) == 10.0
    assert review_score_on_10(8.0, "") == 8.0


def test_rating_disparity_uses_site_scale():
    engine = TrustEngine(use_ml_classifier=False)
    disparity, penalty = engine.calculate_rating_disparity(4.0, 9.0, "Booking.com")
    assert disparity == pytest.approx(5.0)                  # 4/10 against a 9.0 hotel
    assert penalty == pytest.approx(0.25)
    assert engine.calculate_rating_disparity(4.0, 9.0)[0] == pytest.approx(1.0)  # no site: old guess (8 vs 9)


def test_hotel_rating_uses_site_scale():
    engine = TrustEngine(use_ml_classifier=False)

    def reviews(platform):
        return [{"review_text": "The room was clean but the breakfast was cold and the wifi did not work at all.",
                 "rating_score": 4.0, "source_platform": platform, "is_verified_stay": True,
                 "review_date": "Reviewed: September 10, 2026", "author_account_age": "Verified Guest"}
                for _ in range(5)]

    booking = engine.compute_hotel_trust_metrics(reviews("Booking.com"), hotel_rating_baseline=8.0)
    google = engine.compute_hotel_trust_metrics(reviews("Google Maps"), hotel_rating_baseline=8.0)
    assert booking["time_decay_rating"] == pytest.approx(2.0)   # 4/10 = 2/5 (before: taken as 4/5)
    assert google["time_decay_rating"] == pytest.approx(4.0)    # 4 stars = 4/5


def test_suspicious_rule_uses_site_scale():
    engine = TrustEngine(use_ml_classifier=False)
    # short, unverified, 5/10: not an "extreme" score on Booking.com's scale (before: read as 5/5)
    review = {"review_text": "ok stay", "rating_score": 5.0, "source_platform": "Booking.com", "is_verified_stay": False}
    assert engine.detect_suspicious_review(review, trust_score=0.9) == 0
    review5 = dict(review, source_platform="Google Maps")   # 5 stars, short, unverified: extreme, as before
    assert engine.detect_suspicious_review(review5, trust_score=0.9) == 1


# ---------- export step uses the re-read scores ----------

def test_export_uses_refreshed_scores(tmp_path):
    fields_list = ["hotel_id", "hotel_name", "hotel_url", "city", "review_id", "source_platform", "review_date",
                   "rating_score", "review_title", "positive_text", "negative_text", "review_text", "author_id",
                   "author_country", "author_total_reviews", "is_verified_stay"]
    raw = tmp_path / "reviews_raw_booking.csv"
    with open(raw, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields_list)
        w.writeheader()
        for rid, title in (("r1", "Poor stay"), ("r2", "Lovely")):
            w.writerow({"hotel_id": "HTL_1", "hotel_name": "Test Hotel", "hotel_url": "https://x/test.html",
                        "city": "Ella", "review_id": rid, "source_platform": "Booking.com",
                        "review_date": "Reviewed: August 10, 2025", "rating_score": 8.0, "review_title": title,
                        "positive_text": "", "negative_text": "", "author_id": "USR_" + rid,
                        "review_text": f"{title}: the room was clean and the staff were friendly but the food was cold",
                        "author_country": "Unknown", "author_total_reviews": 1, "is_verified_stay": True})
    fixes = tmp_path / "reviews_booking_score_fixes.csv"
    with open(fixes, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["review_id", "hotel_id", "rating_score", "author_country"])
        w.writeheader()
        w.writerow({"review_id": "r1", "hotel_id": "HTL_1", "rating_score": 4.0, "author_country": "Germany"})

    script = textwrap.dedent(f"""
        import csv, json
        from pathlib import Path
        import src.processing.normalizer as n
        tmp = Path({str(tmp_path)!r})
        n.HOTELS_SEED_FILE = tmp / "no_seed.csv"
        n.REVIEWS_BOOKING_FILE = tmp / "reviews_raw_booking.csv"
        n.REVIEWS_TRIPADVISOR_FILE = tmp / "none_ta.csv"
        n.REVIEWS_GOOGLEMAPS_FILE = tmp / "none_gm.csv"
        n.BOOKING_SCORE_FIXES_FILE = tmp / "reviews_booking_score_fixes.csv"
        n.MASTER_DATASET_FILE = tmp / "unified.csv"
        n.DATA_REPORT_FILE = tmp / "report.json"
        n.REVIEWS_BOOKING_RANDOM_FILE = tmp / "none_random.csv"
        n.CHECKPOINT_FILE = tmp / "no_checkpoint.json"
        report = n.normalize_and_export_dataset()
        rows = {{r["review_id"]: r for r in csv.DictReader(open(tmp / "unified.csv", encoding="utf-8-sig"))}}
        print(json.dumps({{"fixed": report["booking_scores_re_read"],
                          "r1": [rows["r1"]["rating_score"], rows["r1"]["author_country"]],
                          "r2": [rows["r2"]["rating_score"], rows["r2"]["author_country"]]}}))
    """)
    out = subprocess.run([sys.executable, "-c", script], cwd=SCRAPER, capture_output=True, text=True,
                         encoding="utf-8", env={**__import__("os").environ, "PYTHONPATH": str(SCRAPER)})
    assert out.returncode == 0, out.stderr[-2000:]
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["fixed"] == 1
    assert result["r1"] == ["4.0", "Germany"]
    assert result["r2"] == ["8.0", "Unknown"]   # not re-read: unchanged


# ---------- random sample of each hotel's reviews (--random-sample) ----------

def test_random_pages_all_pages_for_small_hotels():
    assert fields.choose_random_pages(1, 5, "HTL_A") == [1]
    assert fields.choose_random_pages(4, 5, "HTL_A") == [1, 2, 3, 4]
    assert fields.choose_random_pages(5, 5, "HTL_A") == [1, 2, 3, 4, 5]
    assert fields.choose_random_pages(None, 5, "HTL_A") == [1]


def test_random_pages_big_hotel():
    pages = fields.choose_random_pages(136, 5, "HTL_COL_CINNAMON")
    assert len(pages) == 5 and len(set(pages)) == 5
    assert all(1 <= p <= 136 for p in pages) and pages == sorted(pages)
    # the same hotel and page count always gives the same sample (can be repeated); another hotel gets another
    assert fields.choose_random_pages(136, 5, "HTL_COL_CINNAMON") == pages
    assert fields.choose_random_pages(136, 5, "HTL_GAL_OTHER") != pages


def test_random_pages_cover_the_whole_list():
    # over many hotels every part of a 100-page list is picked about equally often (pages 1-50 vs 51-100)
    first_half = sum(p <= 50 for i in range(400) for p in fields.choose_random_pages(100, 5, f"HTL_{i}"))
    assert 0.45 < first_half / 2000 < 0.55


def test_visit_order_and_page_clicks():
    assert fields.visit_order([14, 50, 65, 97, 135], 136) == [14, 50, 65, 135, 97]
    shown = [1, 2, 3, 4, 5, 6, 7, 8, 135, 136]   # what Booking.com shows on page 1
    assert fields.next_page_click(shown, 60) == 8
    assert fields.next_page_click(shown, 100) == 135
    assert fields.next_page_click([1, 2, 8, 9, 10, 11, 12, 135, 136], 11) == 11
    assert fields.next_page_click([], 5) is None


def test_english_review_count():
    assert fields.english_review_count(["All (1668)", "English (1359)", "German (65)"]) == (1668, 1359)
    assert fields.english_review_count(["All (12)", "German (12)"]) == (12, None)
    assert fields.english_review_count(["All (1,240)", "English (1,240)"]) == (1240, 1240)


def test_random_mode_in_reader_and_command():
    code = (SCRAPER / "src" / "extractors" / "booking_extractor.py").read_text(encoding="utf-8")
    assert "select[data-testid='languages']" in code
    assert 'self._sort_reviews(page, "NEWEST_FIRST")' in code
    assert "BookingReviewExtractor(output_file=REVIEWS_BOOKING_RANDOM_FILE) if random_sample" in code
    main = (SCRAPER / "scraper_main.py").read_text(encoding="utf-8")
    assert "--random-sample" in main


def test_export_uses_random_sample_instead_of_older_reviews(tmp_path):
    cols = ["hotel_id", "hotel_name", "hotel_url", "city", "review_id", "source_platform", "review_date",
            "rating_score", "review_title", "positive_text", "negative_text", "review_text", "author_id",
            "author_country", "author_total_reviews", "is_verified_stay"]

    def write(path, rows):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)

    def row(hotel, rid, score):
        return {"hotel_id": "HTL_" + hotel, "hotel_name": hotel, "hotel_url": f"https://x/{hotel}.html", "city": "Ella",
                "review_id": rid, "source_platform": "Booking.com", "review_date": "Reviewed: August 10, 2025",
                "rating_score": score, "review_title": "Stay " + rid, "positive_text": "", "negative_text": "",
                "review_text": "The room was clean and the staff were very friendly, breakfast by the pool was good",
                "author_id": "USR_" + rid, "author_country": "Unknown", "author_total_reviews": 1, "is_verified_stay": True}

    write(tmp_path / "old.csv", [row("A", "a1", 8.0), row("A", "a2", 8.0), row("B", "b1", 8.0), row("C", "c1", 8.0)])
    # hotel A has no overall rating on Booking.com: empty in the seed (200 such hotels on 3 Dec) - must not crash
    with open(tmp_path / "seed.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["hotel_id", "hotel_name", "hotel_url", "city", "latitude", "longitude",
                                          "platform_overall_rating", "platform_total_reviews_count"])
        w.writeheader()
        w.writerow({"hotel_id": "HTL_A", "hotel_name": "A", "hotel_url": "https://x/A.html", "city": "Ella",
                    "latitude": "6.87", "longitude": "81.05", "platform_overall_rating": "",
                    "platform_total_reviews_count": ""})
    write(tmp_path / "random.csv", [row("A", "a9", 6.0)])
    # C was sampled too but had no written English reviews: it must not fall back to its older reviews
    (tmp_path / "state.json").write_text(json.dumps({"random_sample_hotels": ["https://x/A.html", "https://x/C.html"]}))
    script = textwrap.dedent(f"""
        import csv, json
        from pathlib import Path
        import src.processing.normalizer as n
        tmp = Path({str(tmp_path)!r})
        n.HOTELS_SEED_FILE = tmp / "no_seed.csv"
        n.REVIEWS_BOOKING_FILE = tmp / "old.csv"
        n.HOTELS_SEED_FILE = tmp / "seed.csv"
        n.REVIEWS_BOOKING_RANDOM_FILE = tmp / "random.csv"
        n.CHECKPOINT_FILE = tmp / "state.json"
        n.REVIEWS_TRIPADVISOR_FILE = tmp / "none_ta.csv"
        n.REVIEWS_GOOGLEMAPS_FILE = tmp / "none_gm.csv"
        n.BOOKING_SCORE_FIXES_FILE = tmp / "no_fixes.csv"
        n.MASTER_DATASET_FILE = tmp / "unified.csv"
        n.DATA_REPORT_FILE = tmp / "report.json"
        report = n.normalize_and_export_dataset()
        ids = sorted(r["review_id"] for r in csv.DictReader(open(tmp / "unified.csv", encoding="utf-8-sig")))
        print(json.dumps({{"ids": ids, "random_hotels": report["booking_hotels_random_sample"],
                          "replaced": report["booking_older_rows_replaced_by_random_sample"]}}))
    """)
    out = subprocess.run([sys.executable, "-c", script], cwd=SCRAPER, capture_output=True, text=True,
                         encoding="utf-8", env={**__import__("os").environ, "PYTHONPATH": str(SCRAPER)})
    assert out.returncode == 0, out.stderr[-2000:]
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["ids"] == ["a9", "b1"]   # A: only its random sample; B (not sampled yet): old; C (sampled, none): nothing
    assert result["random_hotels"] == 2 and result["replaced"] == 3


def test_spare_pages():
    chosen = fields.choose_random_pages(136, 5, "HTL_X")
    spare = fields.spare_pages(136, chosen, 2, "HTL_X")
    assert len(spare) == 2 and not set(spare) & set(chosen)
    assert fields.spare_pages(136, chosen, 2, "HTL_X") == spare          # repeatable
    assert fields.spare_pages(4, [1, 2, 3, 4], 2, "HTL_X") == []          # small hotel: all pages already read
    assert len(fields.spare_pages(6, [1, 2, 3, 4, 5], 2, "HTL_X")) == 1


def test_score_word_only_reviews():
    assert fields.is_score_word_only("Exceptional", "", "") is True
    assert fields.is_score_word_only("Very Good", "", "") is True
    assert fields.is_score_word_only("", "", "") is True
    assert fields.is_score_word_only("Exceptional", "Lovely pool", "") is False
    assert fields.is_score_word_only("Pleasant", "", "Noise") is False
    assert fields.is_score_word_only("Great location, friendly staff", "", "") is False   # the guest's own title


def test_reader_handles_hotel_without_rating():
    code = (SCRAPER / "src" / "extractors" / "booking_extractor.py").read_text(encoding="utf-8")
    assert 'float(hotel.get("platform_overall_rating") or 8.0)' in code
    assert 'float(hotel.get("platform_overall_rating", 8.0))' not in code
