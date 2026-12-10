"""Component 1 -> Component 2: the export file, the service, and what the "quality" part of the score is based on."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src.c2 import settings
from src.c2.c1_client import FileC1, HttpC1, c1_quality, make_c1
from src.c2.ranker import recommend
from tests.helpers import make_request


def record(hotel_id, aspects=4.6, trusted=39, suspicious=11):
    """One hotel as Component 1's export writes it (data/c2_hotels.json: {booking_hotel_id: record})."""
    return {"hotel_id": hotel_id, "booking_hotel_id": hotel_id, "c1_hotel_id": "c1-" + hotel_id,
            "aspect_scores": {a: aspects for a in ("food", "staff", "room", "cleanliness", "location", "wifi")},
            "overall_trust_score": 6.2, "time_decay_rating": 4.0, "quality_rating": 4.0,
            "verified_aspect_facts": [], "trusted_reviews": trusted, "suspicious_reviews": suspicious,
            "last_updated": "2026-11-28T10:18:38Z"}


def test_quality_from_the_aspect_scores():
    a, b = settings.C1_QUALITY_SCALE
    assert c1_quality(record("x", 4.6)) == round(a * 4.6 + b, 1)            # 8.8 on the Booking.com scale
    assert c1_quality(record("x", 4.6, trusted=settings.C1_QUALITY_MIN_TRUSTED - 1)) is None   # too few reviews
    assert c1_quality(None) is None
    assert c1_quality({"aspect_scores": {}}) is None
    assert c1_quality(record("x", 5.0)) <= 10


def test_the_export_file(tmp_path):
    path = tmp_path / "c2_hotels.json"
    path.write_text(json.dumps({"k-cheap": record("k-cheap"), "k-pool": record("k-pool", 3.9)}), encoding="utf-8")
    c1 = FileC1(str(path))
    assert c1.count == 2 and c1.get("k-pool")["aspect_scores"]["food"] == 3.9 and c1.get("k-far") is None


def test_file_mode_is_found_by_itself(tmp_path, monkeypatch):
    path = tmp_path / "c2_hotels.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.delenv("C1_MODE", raising=False)
    monkeypatch.delenv("C1_FILE", raising=False)
    monkeypatch.setattr(settings, "C1_EXPORT", path)
    assert settings.c1_mode() == "file" and settings.c1_file() == str(path)
    monkeypatch.setattr(settings, "C1_EXPORT", tmp_path / "missing.json")
    assert settings.c1_mode() == "dummy"
    monkeypatch.setenv("C1_MODE", "http")
    assert settings.c1_mode() == "http"


def test_ranking_with_real_c1_and_without(data, tmp_path):
    path = tmp_path / "c2_hotels.json"
    path.write_text(json.dumps({"k-cheap": record("k-cheap", 4.6), "k-pool": record("k-pool", 4.6, trusted=3)}),
                    encoding="utf-8")
    result = recommend(make_request(), top_k=10, data=data, c1=FileC1(str(path)))
    hotels = {h["hotel_id"]: h for h in result["results"][0]["ranked_hotels"]}
    cheap = hotels["k-cheap"]
    assert cheap["quality"]["source"] == "component_1" and cheap["quality"]["rating"] == c1_quality(record("x", 4.6))
    assert "Component 1 from 39 trusted reviews; 11 left out as suspicious" in cheap["explanation"]
    assert cheap["score_parts"]["quality"] == pytest.approx(cheap["quality"]["rating"] / 10)
    few = hotels["k-pool"]                                    # only 3 trusted reviews -> Booking.com rating
    assert few["quality"]["source"] == "booking_com" and "only 3 trusted reviews" in few["explanation"]
    other = next(h for k, h in hotels.items() if k not in ("k-cheap", "k-pool"))
    assert other["quality"]["source"] == "booking_com"
    assert "no Component 1 reviews for this hotel yet" in other["explanation"]


def test_words_when_too_few_trusted_reviews():
    from src.c2.ranker import few_trusted_words
    assert few_trusted_words(record("x", trusted=4, suspicious=4)) == " (Component 1 has only 4 trusted reviews for it)"
    assert few_trusted_words(record("x", trusted=1, suspicious=0)) == " (Component 1 has only 1 trusted review for it)"
    assert few_trusted_words(record("x", trusted=0, suspicious=1)) == " (Component 1 left out its only review as suspicious)"
    assert few_trusted_words(record("x", trusted=0, suspicious=3)) == \
        " (Component 1 left out all 3 of its reviews as suspicious)"
    assert few_trusted_words(record("x", trusted=0, suspicious=0)) == " (Component 1 has no trusted reviews for it yet)"


class FakeC1(BaseHTTPRequestHandler):
    """Component 1's service: GET /c2/hotels/{booking_hotel_id}; 404 when it has no reviews for the hotel."""

    def do_GET(self):
        if self.path == "/c2/hotels/k-cheap":
            body = json.dumps(record("k-cheap")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


def test_the_service():
    server = HTTPServer(("127.0.0.1", 0), FakeC1)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c1 = HttpC1(f"http://127.0.0.1:{server.server_port}")
        assert c1.get("k-cheap")["trusted_reviews"] == 39
        assert c1.get("k-far") is None and not c1.down                  # 404: just no reviews for that hotel
    finally:
        server.shutdown()
    gone = HttpC1("http://127.0.0.1:9", timeout=1)                     # nothing listens there
    assert gone.get("k-cheap") is None and gone.down and "NOT REACHABLE" in gone.source
    assert gone.get("k-pool") is None                                  # not asked again


def test_make_c1_modes(data, tmp_path, monkeypatch):
    path = tmp_path / "c2_hotels.json"
    path.write_text(json.dumps({"k-cheap": record("k-cheap")}), encoding="utf-8")
    monkeypatch.setenv("C1_MODE", "file")
    monkeypatch.setenv("C1_FILE", str(path))
    assert isinstance(make_c1(data.hotels), FileC1)
    monkeypatch.setenv("C1_MODE", "http")
    assert isinstance(make_c1(data.hotels), HttpC1)


@pytest.mark.parametrize("sentence, feature, answer", [
    # real sentences from Component 1's trusted reviews (export of 28 Nov 2026)
    ("Just came, checked and went 2 - Swimming pool was under maintenance which was never communicated", "pool",
     "contradicted"),
    ("No pool but not really necessary.", "pool", "contradicted"),
    ("Gym and pool under repair so not as it is in photos.", "pool", "contradicted"),
    ("The bathroom was not clean, the wifi did not work, and the swimming pool was full of insects.", "wifi",
     "contradicted"),
    ("HOWEVER the only restaurant on the property is on the second floor and there is no lift", "low_steps",
     "contradicted"),
    ("The room was noisy due to the fact that it was directly on a corridor used by everyone.", "quiet", "contradicted"),
    # a problem NEAR the feature is not the feature missing (the old rule said "no pool" to all three)
    ("The swimming pool shower was not working.", "pool", None),
    ("In our room, some bricks were missing from the wall, the pool lights were broken, and so on.", "pool", None),
    ("Nice place with a great pool, but the room near reception was noisy and unclean.", "pool", "confirmed"),
    ("Climbing Lion Rock, safari, local food and coffee shops. Very nice room and pool with view on Lion Rock.",
     "flat_ground", None),
    # real sentences from the 3 Dec 2026 export (random sample of 50 English reviews per hotel)
    ("The pool was closed until 8:30 AM in the morning.", "pool", None),                    # opening hours
    ("Disappointing stay - poorly maintained, under construction, no pool, unclean rooms, insects.", "pool",
     "contradicted"),
    ("Had to ask for a shower carpet and a hand towel, no pool towels provided.", "pool", None),
    ("We booked balcony room but no furniture, so could not use and also no pool furniture.", "pool", None),
    ("The pool/ snooker table on site was a great for evening.", "pool", None),
    ("The hidden extra here is the pool in the river just below the hotel which is clean for swimming.", "pool", None),
    ("Far from noise & traffic, tree houses set around a swimming pool.", "quiet", "confirmed"),
    ("The location is perfect: away from the very loud main street, yet just a few minutes walk from the beach.",
     "quiet", "confirmed"),
    ("It is set slightly back, so traffic noise is not an issue at all.", "quiet", "confirmed"),
    ("As a couple who wanted to relax it was a bit noisy because there were many families staying there.", "quiet",
     "contradicted"),
    ("Great stay at Srinill Beach Resort - it was a great end to our Sri Lanka holiday.", "beach", None),
    ("Also a nice pool and beautiful garden where you can relax after a day exploring or on the beach.", "beach",
     None),
    ("Very good location 2 minute to Hikkaduwa beach and coral reef.", "beach", "confirmed"),
    ("No wifi code in the room or available at reception and the fridge was locked.", "wifi", None),
    ("There is no WiFi, mosquito nets or small fridge in the room.", "wifi", "contradicted"),
])
def test_real_review_sentences(sentence, feature, answer):
    from src.c2.features import review_evidence
    got = review_evidence({"verified_aspect_facts": [sentence]}).get(feature)
    assert (got[0] if got else None) == answer
