"""Gap 6: what free cancellation costs at each hotel (room tables), and the advice in rupees."""
from datetime import date

import pandas as pd
import pytest

from src.c2.cancellation import (CancellationCosts, deadline_date, excluded_fees_factor, meal_kind, read_rates,
                                  same_room_pairs)
from src.c2.data import HotelData
from src.c2.pricing import cancellation_advice
from src.c2.ranker import recommend
from tests.helpers import make_request

TODAY = date(2026, 11, 30)


def rate(hotel, room, price, policy, meal=None, checkin="2026-12-20", tax="+LKR 2,000 taxes and fees"):
    return {"source_ota": "booking", "hotel_id_on_source": hotel, "checkin_date": checkin, "checkout_date": "2026-12-22",
            "nights": 2, "num_adults": 2, "num_children": 0, "room_id_raw": room,
            "displayed_price_raw": f"LKR {price:,}", "taxes_and_fees_raw": tax, "meal_plan_raw": meal,
            "cancellation_policy_raw": policy}


@pytest.fixture(scope="module")
def rates_file(tmp_path_factory):
    free = "Free cancellation before 2:00 PM on December 18, 2026"
    rows = [
        # k-pool: the same room with and without free cancellation -> 18,000 + 2,000 vs 16,000 + 2,000 = +11.1%
        rate("k-pool", "r1", 18000, free), rate("k-pool", "r1", 16000, "Non-refundable"),
        rate("k-pool", "r1", 22000, free, "Breakfast included"),            # another meal: not a pair
        # k-closed: free cancellation is the same price -> 0%
        rate("k-closed", "r2", 16000, "Free cancellation anytime"), rate("k-closed", "r2", 16000, "Non-refundable"),
        # k-cheap: only free-cancellation rates; k-lux: only non-refundable rates
        rate("k-cheap", "r3", 11000, "Free cancellation before December 15, 2026"),
        rate("k-lux", "r4", 88000, "Non-refundable"),
        rate("k-far", "r5", 15000, "Costs 50% to cancel"),                  # other policies are left out
    ]
    path = tmp_path_factory.mktemp("rates") / "booking_room_rates.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_reading_the_texts():
    assert meal_kind("Breakfast & dinner included") == "half board"
    assert meal_kind("Breakfast, lunch & dinner included") == "full board"
    assert meal_kind("Exceptional breakfast included") == "breakfast"
    assert meal_kind(None) == "room only"
    assert deadline_date("Free cancellation before 2:00 PM on December 20, 2026") == pd.Timestamp(2026, 12, 20)
    assert deadline_date("Free cancellation before January 3, 2027") == pd.Timestamp(2027, 1, 3)
    assert pd.isna(deadline_date("Non-refundable"))


def test_rates_read_from_the_us(tmp_path):
    """Room tables read by the weekly cloud run (US layout): stay price with the service charge, VAT left out."""
    note = "Included: 10 % Service charge | Excluded: 18 % VAT"
    us = [dict(rate("k-pool", "r1", 73051, "Free cancellation before December 1, 2026", tax=None),
               price_per_night_raw="LKR 33,205 per night", fees_note_raw=note),
          dict(rate("k-pool", "r1", 66410, "Non-refundable", tax=None),
               price_per_night_raw="LKR 30,186 per night", fees_note_raw=note),
          rate("k-lux", "r4", 77794, "Non-refundable", tax="+LKR 23,183 taxes and fees")]       # a Sri Lanka row
    path = tmp_path / "rates.csv"
    pd.DataFrame(us).to_csv(path, index=False)
    r = read_rates(path).set_index(["hotel_id_on_source", "kind"])
    assert r.loc[("k-pool", "refundable"), "per_night"] == pytest.approx(73051 * 1.18 / 2)
    assert r.loc[("k-lux", "non-refundable"), "per_night"] == pytest.approx((77794 + 23183) / 2)
    pair = same_room_pairs(read_rates(path)).iloc[0]
    assert pair.extra_pct == pytest.approx(100 * (73051 / 66410 - 1))
    assert excluded_fees_factor("Included: 10 % Service charge | Excluded: 18 % VAT, 4.59 % City tax") == \
        pytest.approx(1.2259)
    assert excluded_fees_factor("Included: 10 % Service charge") == 1.0
    assert pd.isna(excluded_fees_factor("Excluded: US$ 26.78 VAT per stay"))    # an amount: VAT 18% is used


def test_costs_per_hotel(rates_file):
    c = CancellationCosts(rates_file, {"k-pool": "Kandy", "k-closed": "Kandy"})
    pool = c.for_hotel("k-pool", "Kandy")
    assert pool["offers"] == "both" and pool["extra_pct"] == pytest.approx(11.1, abs=0.05)
    assert pool["basis"].startswith("measured at this hotel, 1 same-room") and pool["deadline_days"] == 2
    assert c.for_hotel("k-closed")["extra_pct"] == 0
    assert c.for_hotel("k-cheap")["offers"] == "free cancellation only"
    assert c.for_hotel("k-cheap")["deadline_days"] == 5
    assert c.for_hotel("k-lux")["offers"] == "non-refundable only"
    unknown = c.for_hotel("g-town", "Galle")                       # no room tables, town has < 5 hotels measured
    assert unknown["offers"] == "unknown" and unknown["basis"] == "typical in Sri Lanka"
    assert c.country["pairs"] == 2 and "2 same-room price pairs at 2 hotels" in c.note


def test_no_file_uses_the_november_median():
    c = CancellationCosts(None)
    assert c.for_hotel("anything")["extra_pct"] == 11.1 and "No room tables" in c.note


def test_advice_in_rupees(rates_file):
    c = CancellationCosts(rates_file)
    far, soon = date(2027, 6, 10), date(2026, 12, 3)
    # Mirissa in June, 6 months away, dates may change: 3 points -> pay; price shown has free cancellation
    a = cancellation_advice(far, TODAY, False, "Mirissa", 1, 20000, c.for_hotel("k-pool"))
    assert a["recommend_free_cancellation"] and a["extra_per_night_lkr"] == pytest.approx(2000, abs=5)  # 20,000 vs 18,000
    assert a["advice"].startswith("Pay about Rs 2,000 more a night (11%) for free cancellation (the trip is more")
    assert "until 2 days before check-in (about 8 Jun for your stay) here" in a["advice"]
    # 3 days away, dates fixed, but December can be rainy in Kandy: 1 point -> the non-refundable rate is fine;
    # the price shown has no free cancellation -> the other rate is +11% of it
    b = cancellation_advice(soon, TODAY, True, "Kandy", 0, 18000, c.for_hotel("k-pool"))
    assert not b["recommend_free_cancellation"] and b["extra_per_night_lkr"] == pytest.approx(2000, abs=5)
    assert b["advice"].startswith("Only one reason to keep the booking flexible (it can be rainy in Kandy in December), "
                                  "so the non-refundable rate is fine: it saves about Rs 2,000 a night (11%), about the usual")
    c0 = cancellation_advice(date(2027, 3, 2), date(2027, 2, 27), True, "Jaffna", 0, 18000, c.for_hotel("k-pool"))
    assert c0["points"] == 0 and c0["advice"].startswith("Nothing suggests your plans will change, so the non-refundable")
    # free cancellation costs nothing at k-closed -> always take it
    assert "costs almost nothing" in cancellation_advice(soon, TODAY, True, "Kandy", 1, 16000, c.for_hotel("k-closed"))["advice"]
    # only free-cancellation rates / only non-refundable rates
    assert "should not need to pay extra" in cancellation_advice(far, TODAY, False, "Mirissa", 1, 11000, c.for_hotel("k-cheap"))["advice"]
    # k-cheap: free cancellation ends 5 days before check-in -> for a stay 3 days from now it has ended already
    late = cancellation_advice(soon, TODAY, False, "Kandy", 1, 11000, c.for_hotel("k-cheap"))
    assert "has probably ended already" in late["advice"] and not late["recommend_free_cancellation"]
    assert late["free_until"] == "2026-11-28"
    lux = cancellation_advice(far, TODAY, False, "Mirissa", 0, 88000, c.for_hotel("k-lux"))["advice"]
    assert "only non-refundable rates" in lux and "choose a hotel with free cancellation" in lux


def test_old_rule_without_costs():
    a = cancellation_advice(date(2027, 6, 10), TODAY, False, "Mirissa", 1)
    assert a["advice"].startswith("Pay a little more for free cancellation") and a["points"] == 3


def test_ranking_carries_the_cost(fixture_dirs, rates_file):
    d = HotelData(*fixture_dirs, room_rates_file=rates_file)
    hotels = {h["hotel_id"]: h for h in recommend(make_request(), top_k=10, data=d)["results"][0]["ranked_hotels"]}
    pool = hotels["k-pool"]["free_cancellation"]
    assert pool["offers"] == "both" and pool["extra_pct"] == pytest.approx(11.1, abs=0.05)
    assert pool["extra_per_night_lkr"] > 0 and "Rs" in pool["advice"]
    assert hotels["k-cheap"]["free_cancellation"]["offers"] == "free cancellation only"


# ---------------- floods / landslides / storms by district and month (DesInventar) ----------------
from src.c2.disaster_risk import DEFAULT, DisasterRisk   # noqa: E402


def test_district_records():
    r = DisasterRisk(DEFAULT, {"Ella": "Badulla"})
    assert r.loaded and r.period == "2000-2025"
    kandy = r.for_month("Kandy", 11)
    assert kandy["years"] == 26 and kandy["high"] == (kandy["share"] >= 0.25)
    assert kandy["sentence"] == f"floods, landslides or storms hit Kandy district in November in {kandy['years_hit']} of the 26 years 2000-2025"
    assert r.for_month("Galle", 2)["high"] is False             # the dry month in the south-west
    assert r.district_of(None, "Ella") == "Badulla" and r.district_of("Galle", "Ella") == "Galle"
    assert r.for_month(None, 5) is None and r.for_month("Nowhere", 5) is None
    assert not DisasterRisk(None).loaded


def test_records_replace_the_rainy_months():
    r = DisasterRisk(DEFAULT)
    may, jul = r.for_month("Galle", 5), r.for_month("Galle", 7)
    assert may["high"] and not jul["high"]
    # Galle in May: the district record is the reason (not the rough "it can be rainy")
    a = cancellation_advice(date(2027, 5, 10), TODAY, False, "Galle", 1, risk=may)
    assert a["points"] == 3 and "hit Galle district in May" in a["advice"] and "rainy" not in a["advice"]
    # Galle in July: the rough rule says rainy (south-west, May-November), the records say not often -> no point
    b = cancellation_advice(date(2027, 7, 10), TODAY, True, "Galle", 1, risk=jul)
    assert b["points"] == 1 and "rainy" not in b["advice"]
    assert cancellation_advice(date(2027, 7, 10), TODAY, True, "Galle", 1)["points"] == 2      # old rule


def test_ranking_uses_the_district_record(fixture_dirs):
    d = HotelData(*fixture_dirs, disaster_risk_file=DEFAULT)
    d.disaster_risk.town_district["Kandy"] = "Kandy"             # the made-up hotels have no district column
    req = make_request(ci="2027-11-10")
    h = recommend(req, top_k=3, data=d, today="2026-11-30")["results"][0]["ranked_hotels"][0]
    risk = h["free_cancellation"]["disaster_risk"]
    assert risk["district"] == "Kandy" and risk["month"] == 11


def test_chance_against_the_extra_cost():
    """The weather reason counts when half the district-month's chance is more than the hotel's extra cost."""
    risk = {"share": 0.2, "high": False, "sentence": "floods, landslides or storms hit X district in May in 5 of the 26 years 2000-2025"}
    cheap = {"offers": "both", "extra_pct": 5.0, "basis": "b", "deadline_days": 2}
    dear = dict(cheap, extra_pct=18.0)
    when = date(2027, 5, 10)
    assert cancellation_advice(when, TODAY, True, "Galle", 1, 10000, cheap, risk)["points"] == 2      # 0.5 x 20% > 5%
    assert cancellation_advice(when, TODAY, True, "Galle", 1, 10000, dear, risk)["points"] == 1       # 10% < 18%
