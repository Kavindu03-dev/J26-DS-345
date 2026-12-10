"""
Enhanced Booking.com Multi-Page Review Extractor.
Extracts complete Trust Signals, Behavioral Attributes, Aspect Feedback, and Geolocation metadata.
"""

import csv
import sys
import time
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import (
    HOTELS_SEED_FILE,
    REVIEWS_BOOKING_FILE, BOOKING_SCORE_FIXES_FILE, REVIEWS_BOOKING_RANDOM_FILE,
    RESEARCH_DATASET_FIELDS, DEFAULT_REVIEWS_PER_ENTITY,
    DEFAULT_HEADLESS, DEFAULT_USER_AGENT,
    BOOKING_REVIEW_SORT
)
from src.extractors.base_extractor import BaseExtractor
from src.utils import (
    random_delay, long_delay, apply_stealth,
    clean_text, generate_review_id, generate_entity_id,
    anonymize_author
)
from src.processing.review_fields import (
    parse_booking_score, split_booking_avatar,
    choose_random_pages, spare_pages, visit_order, next_page_click, english_review_count, is_score_word_only
)

SCORE_FIX_FIELDS = ["review_id", "hotel_id", "rating_score", "author_country"]

def review_content_key(hotel_id, review_date, title, positive, negative):
    """Same hotel, date, title and text = the same review, even if the reviewer box text changed (added 2026-12-01)."""
    return (hotel_id or "", review_date or "", title or "", positive or "", negative or "")


class BookingReviewExtractor(BaseExtractor):
    def __init__(self, output_file=REVIEWS_BOOKING_FILE):
        super().__init__(output_file=output_file, fieldnames=RESEARCH_DATASET_FIELDS)
        self.existing_content = {}  # review_content_key -> review_id of reviews already in the file
        self.blocked = False        # set when Booking.com showed its bot page (the run stops; see _blocked_page)
        if self.output_file.exists():
            with open(self.output_file, "r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    key = review_content_key(row.get("hotel_id"), row.get("review_date"), row.get("review_title"),
                                             row.get("positive_text"), row.get("negative_text"))
                    self.existing_content.setdefault(key, row.get("review_id", ""))

    def _sort_reviews(self, page, order=BOOKING_REVIEW_SORT):
        """Choose an order in Booking.com's own "Sort reviews by" box of the open reviews list.

        Added 2026-11-28 for Component 2: newest reviews first (config BOOKING_REVIEW_SORT), so the
        collected reviews show what is true now. Only the order changes; the cards are read as before.
        If the box is missing or the sort fails, Booking.com's default order is kept (the old behaviour).
        """
        order = (order or "").strip()
        if not order or order == "MOST_RELEVANT":
            return False
        try:
            sorter = page.locator("select[data-testid='reviews-sorter-component'], select#reviewListSorters").first
            if sorter.count() == 0:
                print("  ℹ️ No 'Sort reviews by' box found: keeping Booking.com's default order.")
                return False
            cards = page.locator("[data-testid='review-card']")
            before = cards.first.inner_text(timeout=3000) if cards.count() > 0 else ""
            sorter.select_option(order, timeout=5000)
            for _ in range(16):  # wait up to ~8 s until the list has reloaded in the new order
                time.sleep(0.5)
                if cards.count() > 0 and cards.first.inner_text(timeout=2000) != before:
                    break
            random_delay(1.0, 2.0)
            print(f"  -> Reviews sorted: {order}")
            return True
        except Exception as e:
            print(f"  ℹ️ Could not sort the reviews ({e}): keeping Booking.com's default order.")
            return False

    # Anything that shows the hotel page has loaded its reviews part (same selectors as the reviews trigger list)
    REVIEW_LINK_SELECTOR = (
        "a[data-decider-header='reviews'], a:has-text('Guest reviews'), button:has-text('Guest reviews'), "
        "button:has-text('Read all reviews'), [data-testid='review-score-component'], "
        "[data-testid='review-score-right-component'], a.js-hotel-review-score, [data-testid='review-card']"
    )

    @staticmethod
    def _page_title(page):
        try:
            return (page.title() or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _blocked_page(page):
        """Booking.com's bot pages: a CAPTCHA / challenge, or "403 Access Forbidden - You have been detected as a
        robot" (seen 9 Dec 2026 from a cloud computer). Before this check the 403 page was taken as "0 reviews" and the
        hotel was marked done, so it was never tried again (added 2026-12-09)."""
        try:
            title, text = (page.title() or "").lower(), page.content().lower()
        except Exception:
            return False
        return ("challenge" in page.url.lower() or "verify you are human" in text
                or "access forbidden" in title or "detected as a robot" in text)

    def _wait_for_hotel_page(self, page, timeout_ms=15000):
        """Wait until the hotel page has really loaded (added 2026-11-28).

        A slow page (still empty, e.g. during Booking.com's short loading check) has no reviews link yet. Before
        this fix such a hotel was saved as "0 reviews" in the checkpoint and never tried again. Waits for the
        reviews link; if the page is still empty (no title), reloads it once. True = reviews link is on the page.
        """
        for attempt in range(2):
            try:
                page.locator(self.REVIEW_LINK_SELECTOR).first.wait_for(state="attached", timeout=timeout_ms)
                return True
            except Exception:
                pass
            if attempt == 0 and not self._page_title(page):
                print("  ... hotel page still loading: reloading it once")
                try:
                    page.reload(wait_until="domcontentloaded", timeout=60000)
                    random_delay(2.0, 4.0)
                except Exception:
                    pass
            else:
                break
        return False

    @staticmethod
    def _wait_for_review_cards(page, timeout_ms=4000):
        """After clicking the reviews link: wait a little for the review cards (added 2026-11-28)."""
        cards = page.locator("[data-testid='review-card']")
        try:
            cards.first.wait_for(state="attached", timeout=timeout_ms)
            return True
        except Exception:
            return cards.count() > 0

    # ---------- random sample (added 2026-12-01, `--random-sample`) ----------
    # Finds the page buttons of the open reviews list (next to "Next page" / "Previous page"); clicks one if asked.
    PAGER_JS = r"""(target) => {
        const nb = document.querySelector("button[aria-label='Next page']") ||
                   document.querySelector("button[aria-label='Previous page']");
        if (!nb) return {pages: [], current: null, clicked: false};
        let box = nb.parentElement;
        for (let i = 0; i < 5 && box && box.querySelectorAll('button').length < 4; i++) box = box.parentElement;
        const btns = Array.from((box || document).querySelectorAll('button'))
            .filter(b => /^Page [0-9]+$/.test(b.getAttribute('aria-label') || ''));
        const num = b => parseInt(b.getAttribute('aria-label').slice(5));
        const cur = btns.find(b => b.getAttribute('aria-current'));
        let clicked = false;
        if (target) {
            const t = btns.find(b => num(b) === target);
            if (t) { t.click(); clicked = true; }
        }
        return {pages: btns.map(num), current: cur ? num(cur) : null, clicked};
    }"""

    def _pager(self, page, click=None):
        try:
            return page.evaluate(self.PAGER_JS, click)
        except Exception:
            return {"pages": [], "current": None, "clicked": False}

    @staticmethod
    def _first_card_text(page):
        cards = page.locator("[data-testid='review-card']")
        try:
            return cards.first.inner_text(timeout=3000) if cards.count() > 0 else ""
        except Exception:
            return ""

    def _english_only(self, page):
        """Choose "English" in the review-language box of the open reviews list.

        Returns "on" (only English reviews are listed now), "all" (every review is English, nothing to change),
        "none" (the hotel has no English reviews) or "no_box" (no language box: all languages stay listed).
        """
        self.listed_reviews = None
        self.pages_before_filter = None
        box = page.locator("select[data-testid='languages']").first
        try:
            if box.count() == 0:
                return "no_box"
            options = box.evaluate("s => Array.from(s.options).map(o => [o.value, o.text])")
        except Exception:
            return "no_box"
        total, english = english_review_count([text for _, text in options])
        self.listed_reviews = english or total
        if "en" not in [value for value, _ in options] or not english:
            return "none"
        if total is not None and english >= total:
            return "all"
        before = (self._first_card_text(page), max(self._pager(page).get("pages") or [1]))
        self.pages_before_filter = before[1]
        try:
            box.select_option("en", timeout=5000)
        except Exception:
            return "no_box"
        for _ in range(16):  # up to ~8 s for the list to reload (first review or number of pages changes)
            time.sleep(0.5)
            if (self._first_card_text(page), max(self._pager(page).get("pages") or [1])) != before:
                break
        random_delay(0.8, 1.5)
        return "on"

    def _page_count(self, page, pages_before_filter=None, wait_s=10.0):
        """Number of review pages, read once the page buttons have settled after the filter and the sort.

        The buttons change a moment after the list reloads, so: wait until the number differs from the one before
        the English filter (if the filter was used) and has stayed the same for 1.5 s (at most `wait_s`).
        Booking.com shows either all reviews (Cinnamon Grand: 136 English pages) or only reviews with text
        (75 pages); both reach back about 3 years and both work for the random sample.
        """
        last, same_since = None, time.time()
        deadline = time.time() + wait_s
        while True:
            now = max(self._pager(page).get("pages") or [1])
            if now != last:
                last, same_since = now, time.time()
            changed = pages_before_filter is None or now != pages_before_filter
            if (changed and time.time() - same_since >= 1.5) or time.time() > deadline:
                return now
            time.sleep(0.4)

    def _go_to_page(self, page, target, max_clicks=400):
        """Click through the shown page buttons until review page `target` is open."""
        for _ in range(max_clicks):
            info = self._pager(page)
            current = info.get("current") or 1
            if current == target:
                return True
            step = next_page_click([n for n in info.get("pages", []) if n != current], target)
            if step is None:
                return False
            before = self._first_card_text(page)
            if not self._pager(page, click=step).get("clicked"):
                return False
            # The page number changes at once, the reviews a moment later: wait for both (up to ~10 s)
            for _ in range(40):
                time.sleep(0.25)
                if self._pager(page).get("current") == step and self._first_card_text(page) != before:
                    break
            else:
                if self._pager(page).get("current") != step:
                    return False
            time.sleep(0.4)
        return False

    def _old_reviews_by_hotel(self):
        """Review ids per hotel that still need their real score (for --refresh-scores).

        Only reviews saved by the old reader: it never read the country, so they all have "Unknown".
        Reviews collected with the fixed reader already have their real score and are not opened again.
        """
        by_hotel = {}
        if self.output_file.exists():
            with open(self.output_file, "r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    if row.get("review_id") and (row.get("author_country") or "Unknown") == "Unknown":
                        by_hotel.setdefault(row.get("hotel_id", ""), set()).add(row["review_id"])
        return by_hotel

    def _mark_sampled(self, hotel_url, sampled):
        """Remember a hotel as sampled (random sample), so a restarted run does not open it again."""
        sampled.add(hotel_url)
        self.checkpoint.state.setdefault("random_sample_hotels", []).append(hotel_url)
        self.checkpoint.save()

    @staticmethod
    def _fixed_review_ids(fixes_file=BOOKING_SCORE_FIXES_FILE):
        if not fixes_file.exists():
            return set()
        with open(fixes_file, "r", encoding="utf-8-sig") as f:
            return {row.get("review_id", "") for row in csv.DictReader(f)}

    @staticmethod
    def _save_score_fixes(rows, fixes_file=BOOKING_SCORE_FIXES_FILE):
        if not rows:
            return
        new_file = not fixes_file.exists()
        fixes_file.parent.mkdir(parents=True, exist_ok=True)
        with open(fixes_file, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=SCORE_FIX_FIELDS)
            if new_file:
                writer.writeheader()
            writer.writerows(rows)

    def extract_all(self, max_reviews_per_hotel=DEFAULT_REVIEWS_PER_ENTITY, headless=DEFAULT_HEADLESS, limit_hotels=None,
                    refresh_scores=False, random_sample=False, only_urls=None):
        """Collect Booking.com reviews for the hotels in hotels_seed.csv.

        random_sample=True (added 2026-12-01, `--random-sample`): a random sample instead of the first reviews.
        In the hotel's reviews list only English reviews are kept and the list is put newest first. A hotel with
        up to `max_reviews_per_hotel` reviews gives all of them; otherwise that many reviews / 10 pages are picked
        at random (10 reviews per page), so the sample spreads over the hotel's whole review history. Saved in
        data/raw/reviews_raw_booking_random.csv. Every hotel in the seed is sampled once (also hotels collected
        before); a stopped run continues where it stopped.

        refresh_scores=True (added 2026-12-01, `--refresh-scores`): collect nothing new. Instead open the review
        pages of hotels that already have reviews in the file and read the real score and reviewer country of
        those same reviews (same review id). They go to data/raw/reviews_booking_score_fixes.csv; the export
        step uses them. The collected file itself is not changed. Hotels whose reviews are all fixed are skipped,
        so the command can be stopped and run again.

        only_urls (added 2026-12-09, for live_hotel.py): only these hotel_url values of the seed file, e.g. the one
        hotel Component 2 recommended that has no reviews yet. With random_sample they are sampled even if they are
        on the done-list already (live_hotel.py asks for that only when the earlier sample saved no review).
        Everything else works the same.
        """
        print("==========================================================")
        if refresh_scores:
            print("   Booking.com: re-reading scores of reviews already collected   ")
        elif random_sample:
            print("   Booking.com: random sample of each hotel's English reviews   ")
        else:
            print("   Starting Phase 3: Booking.com Trust-Aware Extraction   ")
        print(f" Target: Up to {max_reviews_per_hotel} reviews per property")
        print("==========================================================")

        # 1. Load hotel entity seeds
        hotels = []
        if HOTELS_SEED_FILE.exists():
            with open(HOTELS_SEED_FILE, "r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row.get("hotel_url"):
                        hotels.append(row)

        if not hotels:
            print("⚠️ No hotels found in seed files. Run discovery first.")
            return 0

        old_reviews, already_fixed = {}, set()
        if refresh_scores:
            old_reviews = self._old_reviews_by_hotel()
            already_fixed = self._fixed_review_ids()
            refreshed = set(self.checkpoint.state.get("score_refreshed_hotels", []))
            hotels = [h for h in hotels
                      if h.get("hotel_url") not in refreshed
                      and old_reviews.get(h.get("hotel_id") or generate_entity_id(h.get("hotel_name", "Unknown"), h.get("city", "")),
                                          set()) - already_fixed]
            print(f"Hotels with collected reviews still to re-read: {len(hotels)} "
                  f"({len(refreshed)} hotels / {len(already_fixed)} reviews done in earlier runs)")

        sampled = set()
        pages_wanted = max(1, (max_reviews_per_hotel + 9) // 10)
        if random_sample:
            sampled = set(self.checkpoint.state.get("random_sample_hotels", []))
            again = set(only_urls or [])          # (only_urls: asked for by name, so sampled again)
            hotels = [h for h in hotels if h.get("hotel_url") not in sampled or h.get("hotel_url") in again]
            print(f"Hotels still to sample: {len(hotels)} ({len(sampled)} sampled in earlier runs); "
                  f"{pages_wanted} random pages of 10 reviews each, or all reviews if a hotel has fewer.")

        if only_urls is not None:
            wanted = set(only_urls)
            hotels = [h for h in hotels if h.get("hotel_url") in wanted]
            if not hotels:
                print("Nothing to collect for the hotel(s) asked for (not in the seed file, or already done).")
                return 0

        if limit_hotels and limit_hotels > 0:
            hotels = hotels[:limit_hotels]

        print(f"Loaded {len(hotels)} hotels from seed registry.")
        max_pages_per_hotel = max(1, (max_reviews_per_hotel + 9) // 10)
        total_extracted_reviews = 0
        total_fixed = 0
        unread_scores = 0   # cards whose score could not be read (saved with the old default 8.0)
        score_only = 0      # random sample: reviews with only a score and no text, not saved
        not_loaded = []  # hotels whose page never loaded: NOT marked done, so the next run tries them again

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(
                user_agent=DEFAULT_USER_AGENT,
                viewport={"width": 1920, "height": 1080},
                locale="en-US"
            )
            page = context.new_page()
            apply_stealth(page)

            for h_idx, hotel in enumerate(hotels, 1):
                hotel_name = hotel.get("hotel_name", "Unknown")
                hotel_url = hotel.get("hotel_url", "")
                hotel_id = hotel.get("hotel_id", generate_entity_id(hotel_name, hotel.get("city", "")))
                
                print(f"\n[{h_idx}/{len(hotels)}] Processing: {hotel_name}")
                
                # Check if already processed (a score refresh or a random sample re-opens finished hotels on purpose)
                if not refresh_scores and not random_sample and self.checkpoint.is_hotel_completed(hotel_url):
                    print(f"  ⏩ Hotel already marked completed in checkpoint. Skipping.")
                    continue

                try:
                    # Append English query params to force English locale
                    target_url = hotel_url
                    if "?" in target_url:
                        target_url += "&lang=en-us&selected_currency=USD"
                    else:
                        target_url += "?lang=en-us&selected_currency=USD"

                    page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                    random_delay(2.0, 4.0)
                    page_ready = self._wait_for_hotel_page(page)

                    # Bot challenge check
                    if self._blocked_page(page):
                        self.blocked = True
                        print("⚠️ Blocked by CAPTCHA. Pausing extraction.")
                        break

                    # Handle cookie banner
                    try:
                        cookie_btn = page.locator("button:has-text('Accept'), button:has-text('Accept all')").first
                        if cookie_btn.is_visible(timeout=1500):
                            cookie_btn.click()
                            time.sleep(1)
                    except Exception:
                        pass

                    # Extract coordinates from page if not already populated
                    if float(hotel.get("latitude", 0.0)) == 0.0:
                        try:
                            coords = page.evaluate(r"""() => {
                                const mapEl = document.querySelector('[data-atlas-latlng], [data-lat]');
                                if (mapEl) {
                                    const lat = mapEl.getAttribute('data-atlas-latlng') || mapEl.getAttribute('data-lat');
                                    return lat;
                                }
                                return '';
                            }""")
                            if coords and "," in coords:
                                parts = coords.split(",")
                                hotel["latitude"] = float(parts[0].strip())
                                hotel["longitude"] = float(parts[1].strip())
                        except Exception:
                            pass

                    # Trigger Guest Reviews modal / sidebar
                    opened_sidebar = False
                    trigger_selectors = [
                        "a[data-decider-header='reviews']",
                        "a:has-text('Guest reviews')",
                        "button:has-text('Guest reviews')",
                        "button:has-text('Read all reviews')",
                        "[data-testid='review-score-component']",
                        "[data-testid='review-score-right-component']",
                        "a.js-hotel-review-score"
                    ]

                    for sel in trigger_selectors:
                        try:
                            btn = page.locator(sel).first
                            if btn.count() > 0 and btn.is_visible():
                                btn.scroll_into_view_if_needed()
                                time.sleep(0.5)
                                btn.click()
                                time.sleep(2.5)
                                if self._wait_for_review_cards(page):
                                    opened_sidebar = True
                                    break
                        except Exception:
                            continue

                    if not opened_sidebar:
                        if page.locator("[data-testid='review-card']").count() > 0:
                            opened_sidebar = True
                        elif not page_ready and not self._page_title(page):
                            not_loaded.append(hotel_name)
                            print("  ⚠️ Hotel page did not load: NOT marked done, so the next run tries it again.")
                            continue
                        else:
                            print(f"  ℹ️ No reviews sidebar found or property has 0 reviews.")
                            if random_sample:
                                self._mark_sampled(hotel_url, sampled)
                            else:
                                self.checkpoint.mark_hotel_completed(hotel_url)
                            continue

                    visit = None
                    if random_sample:
                        language = self._english_only(page)
                        if language == "none":
                            print("  ℹ️ No English reviews: nothing to sample.")
                            self._mark_sampled(hotel_url, sampled)
                            continue
                        self._sort_reviews(page, "NEWEST_FIRST")
                        total_pages = self._page_count(page, self.pages_before_filter if language == "on" else None)
                        chosen = choose_random_pages(total_pages, pages_wanted, hotel_id)
                        spare = spare_pages(total_pages, chosen, 5, hotel_id)
                        # spare pages last: they are opened only if the chosen pages give too few reviews
                        visit = visit_order(chosen, total_pages) + spare
                        lang_note = {"on": "English only", "all": "all English", "no_box": "all languages"}[language]
                        print(f"  -> {total_pages} page(s) of reviews ({lang_note}); reading page(s) {chosen}"
                              + (f", spare {spare}" if spare else ""))
                    else:
                        # Newest reviews first for Component 2 (Booking.com's default order if the sort box is missing)
                        self._sort_reviews(page)

                    hotel_reviews_count = 0
                    to_fix = (old_reviews.get(hotel_id, set()) - already_fixed) if refresh_scores else set()
                    if refresh_scores:
                        # read as many pages as the first collection did, plus a few (the order may have shifted)
                        max_pages_per_hotel = max(1, (max_reviews_per_hotel + 9) // 10) + 3
                    fixes = []

                    # Pagination loop
                    for page_num in range(1, (len(visit) if visit else max_pages_per_hotel) + 1):
                        if visit and not self._go_to_page(page, visit[page_num - 1]):
                            print(f"  ⚠️ Could not open review page {visit[page_num - 1]}: skipped.")
                            continue
                        raw_cards = page.evaluate(r"""() => {
                            const cards = Array.from(document.querySelectorAll('[data-testid="review-card"]'));
                            return cards.map(c => {
                                const getTxt = (sel) => {
                                    const el = c.querySelector(sel);
                                    return el ? el.innerText.trim() : '';
                                };
                                
                                // Fixed 2026-12-01: the reviewer box and the score are now read in Python
                                // (split_booking_avatar, parse_booking_score). The old code here searched for a
                                // backslash, so the name and country stayed together and no score was ever found.
                                const avatarArea = c.querySelector('[data-testid="review-avatar"]');
                                const avatarText = avatarArea ? avatarArea.innerText : '';
                                const scoreText = getTxt('[data-testid="review-score"]');
                                
                                let rawDate = getTxt('[data-testid="review-date"]');
                                let reviewDate = rawDate.replace(/^Reviewed:\\s*/i, '').trim();
                                
                                const title = getTxt('[data-testid="review-title"]');
                                const positive = getTxt('[data-testid="review-positive-text"]');
                                const negative = getTxt('[data-testid="review-negative-text"]');
                                const room = getTxt('[data-testid="review-room-name"]');
                                const nights = getTxt('[data-testid="review-num-nights"]');
                                const travelerType = getTxt('[data-testid="review-traveler-type"]');
                                const stayDate = getTxt('[data-testid="review-stay-date"]');
                                const helpfulCount = getTxt('[data-testid="review-helpful-count"]');
                                
                                return {
                                    avatarText,
                                    scoreText,
                                    reviewDate,
                                    title,
                                    positive,
                                    negative,
                                    room,
                                    nights,
                                    travelerType,
                                    stayDate,
                                    helpfulCount
                                };
                            });
                        }""")

                        batch_records = []
                        for card in raw_cards:
                            if hotel_reviews_count >= max_reviews_per_hotel:
                                break

                            # The whole reviewer box stays the name key (as before), so ids do not change
                            author_name, author_country, author_count = split_booking_avatar(card.get("avatarText", ""))
                            # Date text kept exactly as before ("Reviewed: ...") so review ids do not change
                            rev_date = card.get("reviewDate", "")
                            title = clean_text(card.get("title", ""))
                            pos_text = clean_text(card.get("positive", ""))
                            neg_text = clean_text(card.get("negative", ""))

                            # Build unified text
                            full_parts = []
                            if title: full_parts.append(title)
                            if pos_text: full_parts.append(pos_text)
                            if neg_text: full_parts.append(neg_text)
                            full_review_text = " ".join(full_parts)

                            if not full_review_text:
                                continue
                            if random_sample and is_score_word_only(title, pos_text, neg_text):
                                # random sample: only reviews the guest wrote something in. A review with only a score
                                # shows just the score word ("Exceptional", "Good") and Component 1 drops it anyway.
                                score_only += 1
                                continue

                            # Score of this review (1-10). If it cannot be read: the old default 8.0, counted below.
                            score_read = parse_booking_score(card.get("scoreText", ""))
                            score_val = score_read if score_read is not None else 8.0

                            # Deduplication key check. Fixed 2026-12-01: the saved file keeps the anonymised author id,
                            # so the key must use it too (before, reviews collected in an earlier run were added again).
                            rev_id = generate_review_id(hotel_id, author_name, rev_date, title)
                            compound_key = (hotel_id, anonymize_author(author_name), rev_date, title)

                            content_key = review_content_key(hotel_id, rev_date, title, pos_text, neg_text)
                            if refresh_scores:
                                old_id = rev_id if rev_id in to_fix else self.existing_content.get(content_key)
                                if old_id in to_fix and score_read is not None:
                                    fixes.append({"review_id": old_id, "hotel_id": hotel_id,
                                                  "rating_score": score_read, "author_country": author_country})
                                    to_fix.discard(old_id)
                                continue

                            if compound_key in self.existing_keys or content_key in self.existing_content:
                                continue
                            if score_read is None:
                                unread_scores += 1

                            # Author review count (Booking.com no longer shows it: 1 as before)
                            author_reviews_int = author_count or 1

                            # Parse helpful votes
                            helpful_match = re.search(r'([0-9]+)', card.get("helpfulCount", "0"))
                            helpful_int = int(helpful_match.group(1)) if helpful_match else 0

                            # Construct complete 35-field row
                            row_record = {
                                # 1. Hotel Entity Metadata (16 fields)
                                "hotel_id": hotel_id,
                                "hotel_name": hotel_name,
                                "hotel_url": hotel_url,
                                "latitude": hotel.get("latitude", 0.0),
                                "longitude": hotel.get("longitude", 0.0),
                                "address_street": hotel.get("address_street", ""),
                                "city": hotel.get("city", ""),
                                "district": hotel.get("district", ""),
                                "province": hotel.get("province", ""),
                                "property_type": hotel.get("property_type", "Hotel"),
                                "star_rating": hotel.get("star_rating", 0.0),
                                "price_tier": hotel.get("price_tier", "Mid-Range"),
                                "avg_price_per_night": hotel.get("avg_price_per_night", 0.0),
                                "amenities": hotel.get("amenities", "Free Wi-Fi, AC"),
                                "platform_overall_rating": hotel.get("platform_overall_rating", 0.0),
                                "platform_total_reviews_count": hotel.get("platform_total_reviews_count", 0),
                                
                                # 2. Core Review Fields (9 fields)
                                "review_id": rev_id,
                                "source_platform": "Booking.com",
                                "review_date": rev_date,
                                "rating_score": score_val,
                                "review_title": title,
                                "positive_text": pos_text,
                                "negative_text": neg_text,
                                "review_text": full_review_text,
                                
                                # 3. Reviewer & Behavioral Features for Trust Scoring (6 fields)
                                "author_id": anonymize_author(author_name),
                                "author_country": author_country,
                                "author_total_reviews": author_reviews_int,
                                "author_account_age": "Verified Guest",
                                "helpful_votes": helpful_int,
                                "is_verified_stay": True,
                                
                                # 4. Stay & Contextual Metadata for Recommender (4 fields)
                                "stay_date": card.get("stayDate", ""),
                                "nights_stayed": clean_text(card.get("nights", "")),
                                "traveler_type": clean_text(card.get("travelerType", "Solo traveller")),
                                "room_type": clean_text(card.get("room", "")),
                                
                                # 5. Derived & Output Fields (Placeholders for NLP/Model pipeline)
                                "text_length_words": len(full_review_text.split()),
                                # a hotel without an overall rating has an empty value: 8.0 as before (fixed 2026-12-03)
                                "sentiment_rating_disparity": round(abs(score_val - float(hotel.get("platform_overall_rating") or 8.0)), 2),
                                "trust_score": 0.0,
                                "is_suspicious": 0,
                                "aspect_food_sentiment": "Neutral",
                                "aspect_staff_sentiment": "Neutral",
                                "aspect_cleanliness_sentiment": "Neutral",
                                "aspect_room_sentiment": "Neutral",
                                "aspect_location_sentiment": "Neutral",
                                "aspect_wifi_sentiment": "Neutral",
                                "trust_weighted_aspect_score": 0.0
                            }

                            batch_records.append(row_record)
                            self.existing_keys.add(compound_key)
                            self.existing_content[content_key] = rev_id
                            hotel_reviews_count += 1

                        if refresh_scores:
                            if not to_fix:
                                break
                        else:
                            # Save batch atomically
                            if batch_records:
                                self.append_batch(batch_records)
                                total_extracted_reviews += len(batch_records)

                            shown_num = visit[page_num - 1] if visit else page_num
                            print(f"  -> Page {shown_num}: Extracted {len(batch_records)} new reviews (Hotel Total: {hotel_reviews_count})")

                            if hotel_reviews_count >= max_reviews_per_hotel:
                                break

                        if visit:
                            continue  # random sample: the next chosen page is opened at the top of the loop

                        # Click Next Page
                        next_btn = page.locator("button[aria-label='Next page'], button:has-text('Next page')").first
                        if next_btn.count() > 0 and next_btn.is_visible() and not next_btn.is_disabled():
                            next_btn.click()
                            random_delay(1.5, 3.0)
                        else:
                            break

                    if refresh_scores:
                        self._save_score_fixes(fixes)
                        total_fixed += len(fixes)
                        # remember the hotel, so a restarted refresh does not open it again
                        self.checkpoint.state.setdefault("score_refreshed_hotels", []).append(hotel_url)
                        self.checkpoint.save()
                        print(f"  [OK] {hotel_name}: real score read for {len(fixes)} collected reviews"
                              f" ({len(to_fix)} not shown by Booking.com any more)")
                        continue
                    if random_sample:
                        self._mark_sampled(hotel_url, sampled)
                    else:
                        self.checkpoint.mark_hotel_completed(hotel_url)
                    print(f"  [OK] Completed {hotel_name}: {hotel_reviews_count} reviews saved.")

                except Exception as e:
                    print(f"  [!] Error extracting reviews for {hotel_name}: {e}")

                random_delay(3.0, 6.0)

            browser.close()

        print("\n==========================================================")
        if refresh_scores:
            print(f" Score refresh finished: real score read for {total_fixed} collected reviews.")
            print(f" Saved in: {BOOKING_SCORE_FIXES_FILE} (used by `--phase export`)")
        else:
            print(f" Extraction Phase Finished: {total_extracted_reviews} reviews collected!")
            print(f" Output Location: {self.output_file}")
            if unread_scores:
                print(f" {unread_scores} review score(s) could not be read and were saved as 8.0.")
            if score_only:
                print(f" {score_only} review(s) with only a score and no text were left out of the random sample.")
        if not_loaded:
            print(f" {len(not_loaded)} hotel page(s) did not load and were NOT marked done: run the same command again to retry them.")
        print("==========================================================")
        return total_extracted_reviews

def extract_reviews(max_reviews_per_hotel=DEFAULT_REVIEWS_PER_ENTITY, headless=DEFAULT_HEADLESS, limit_hotels=None,
                    refresh_scores=False, random_sample=False, only_urls=None):
    extractor = BookingReviewExtractor(output_file=REVIEWS_BOOKING_RANDOM_FILE) if random_sample else BookingReviewExtractor()
    return extractor.extract_all(max_reviews_per_hotel=max_reviews_per_hotel, headless=headless, limit_hotels=limit_hotels,
                                 refresh_scores=refresh_scores, random_sample=random_sample, only_urls=only_urls)

if __name__ == "__main__":
    extract_reviews(max_reviews_per_hotel=30)
