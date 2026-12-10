"""Christmas / New Year charges from the hotels' fine print (festive.py, gala_charges.csv from the weekly pipeline):
compulsory ones are added to the true cost (price label, budget, total), the others are sentences only."""
from datetime import date

import pandas as pd
import pytest

from src.c2.data import HotelData
from src.c2.festive import FestiveCharges
from src.c2.ranker import recommend
from tests.helpers import make_request

COLS = ["hotel_id", "hotel_name", "event", "night", "status", "plan", "currency", "adult", "child", "child_pct",
        "child_age_from", "child_age_to", "per", "notes", "evidence", "read_at_utc"]


def gala_file(path, rows):
    pd.DataFrame([dict(dict.fromkeys(COLS, ""), **r) for r in rows], columns=COLS).to_csv(path, index=False)
    return path


def row(hid, night, status, adult=None, child=None, child_pct=None, ages=(None, None), plan="any", currency="USD",
        per="person"):
    return {"hotel_id": hid, "night": night, "status": status, "adult": adult, "child": child, "child_pct": child_pct,
            "child_age_from": ages[0], "child_age_to": ages[1], "plan": plan, "currency": currency, "per": per,
            "event": "christmas_eve" if night == "12-24" else "new_years_eve", "evidence": "the hotel's words"}


@pytest.fixture
def charges(tmp_path):
    return FestiveCharges(gala_file(tmp_path / "gala_charges.csv", [
        row("galle-radisson", "12-24", "compulsory", 126, 63, ages=(6, 11)),
        row("galle-radisson", "12-31", "compulsory", 126, 63, ages=(6, 11)),
        row("tissa-tamarind", "12-31", "compulsory", 45, plan="bb"),
        row("tissa-tamarind", "12-31", "compulsory", 30, plan="hb"),
        row("bentota-villa", "12-31", "only extra guests", 150, child_pct=50, ages=(4, 11)),
        row("riff", "12-31", "listed", 120),
        row("cinnamon-grand", "12-31", "compulsory, no amount", currency=""),
        row("kurunegala", "12-31", "compulsory", 2500, currency="LKR"),
    ]), usd_lkr=300)


def test_compulsory_charges_of_the_nights_the_stay_covers(charges):
    f = charges.for_stay("galle-radisson", date(2026, 12, 23), 2, [(2, 1)])            # nights of 23 and 24 Dec
    assert [i["night"] for i in f["items"]] == ["2026-12-24"]
    assert f["added_lkr"] == (2 * 126 + 63) * 300                                      # 2 adults + a child of 8
    assert "compulsory" in f["sentences"][0] and "not in the Booking.com price" in f["sentences"][0]
    both = charges.for_stay("galle-radisson", date(2026, 12, 24), 8, [(2, 0)])        # 24 Dec to 1 Jan
    assert both["added_lkr"] == 2 * 2 * 126 * 300
    assert charges.for_stay("galle-radisson", date(2026, 12, 26), 3, [(2, 0)]) is None    # no gala night
    assert charges.for_stay("not-in-file", date(2026, 12, 24), 2, [(2, 0)]) is None


def test_the_meal_plan_price_and_rupees(charges):
    assert charges.for_stay("tissa-tamarind", date(2026, 12, 31), 1, [(2, 0)], "breakfast")["added_lkr"] == 2 * 45 * 300
    assert charges.for_stay("tissa-tamarind", date(2026, 12, 31), 1, [(2, 0)], "half_board")["added_lkr"] == 2 * 30 * 300
    assert charges.for_stay("kurunegala", date(2026, 12, 31), 1, [(2, 0)])["added_lkr"] == 5000     # already rupees


def test_only_charges_that_must_be_paid_are_added(charges):
    extra = charges.for_stay("bentota-villa", date(2026, 12, 31), 1, [(2, 0)])
    assert extra["added_lkr"] == 0 and "none for your group" in extra["sentences"][0]
    family = charges.for_stay("bentota-villa", date(2026, 12, 31), 1, [(2, 2)])         # 2 children = 3rd, 4th person
    assert family["added_lkr"] == 2 * 75 * 300
    listed = charges.for_stay("riff", date(2026, 12, 31), 1, [(2, 0)])
    assert listed["added_lkr"] == 0 and "ask the hotel" in listed["sentences"][0]
    unknown = charges.for_stay("cinnamon-grand", date(2026, 12, 31), 1, [(2, 0)])
    assert unknown["added_lkr"] == 0 and "gives no amount" in unknown["sentences"][0]


def test_a_compulsory_gala_dinner_changes_the_label_budget_and_total(fixture_dirs, tmp_path, monkeypatch):
    plain = recommend(make_request(town="Kandy", ci="2026-12-23", nights=2), top_k=10, today="2026-12-09",
                      data=HotelData(*fixture_dirs))
    before = {h["hotel_id"]: h for h in plain["results"][0]["ranked_hotels"]}["k-pool"]
    monkeypatch.setenv("C2_GALA_CHARGES", str(gala_file(tmp_path / "g.csv", [row("k-pool", "12-24", "compulsory", 100)])))
    monkeypatch.setenv("C2_USD_LKR", "300")
    d = HotelData(*fixture_dirs)
    assert d.festive.loaded
    r = recommend(make_request(town="Kandy", ci="2026-12-23", nights=2, bmax=20000), top_k=10, today="2026-12-09",
                  data=d)
    after = {h["hotel_id"]: h for h in r["results"][0]["ranked_hotels"]}.get("k-pool")
    assert before["price"]["price_status"] == "Within Expected Price Range"
    assert after is None or after["must_check"]["budget"] == "no"          # 9,000 + 30,000 a night > Rs 20,000
    r = recommend(make_request(town="Kandy", ci="2026-12-23", nights=2), top_k=10, today="2026-12-09", data=d)
    after = {h["hotel_id"]: h for h in r["results"][0]["ranked_hotels"]}["k-pool"]
    p = after["price"]
    assert p["festive_charges"]["added_lkr"] == 2 * 100 * 300
    assert p["price_with_festive_per_night_lkr"] == p["price_per_night_lkr"] + 30000
    assert p["price_status"] == "Potentially Overpriced"
    assert after["total_hotel_cost_lkr"] == p["price_per_night_lkr"] * 2 + 60000
    assert "compulsory" in after["explanation"] and "Christmas Eve" in after["explanation"]
