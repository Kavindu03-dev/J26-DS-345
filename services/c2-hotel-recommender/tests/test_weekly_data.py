"""The weekly data layout (output_clean_weekly/<day>/ + models_weekly/<day>/, made by pipeline/c2_export.py in
hotel-price-weekly): the newest COMPLETE export is used by default, unfinished ones never; an older one can be
chosen; the weekly model gets its own event inputs (event_name from the export's event_calendar.csv)."""
import json
import shutil
from datetime import date

import pandas as pd
import pytest

from src.c2 import settings
from src.c2.data import HotelData
from src.c2.events import EventCalendar
from src.c2.pricing import date_features
from src.c2.ranker import recommend
from src.c2.unseen_models import build
from tests.helpers import make_files_november, make_request

CALENDAR = {"2026-12-23": "Christmas", "2026-12-24": "Christmas", "2026-12-25": "Christmas",
            "2026-12-29": "New Year's Eve", "2026-12-30": "New Year's Eve"}


def export(data, name, *, complete=True, predictions=True, prices_collected="20 November 2026 - 8 December 2026"):
    """One export in the layout c2_export.py writes, made from the November test files."""
    clean5, models5 = data / "output_clean_v5", data / "models_v5_lgbm"
    clean, models = data / "output_clean_weekly" / name, data / "models_weekly" / name
    clean.mkdir(parents=True)
    models.mkdir(parents=True)
    for f in ("hotels_booking.csv", "town_centres.csv", "hotel_matches.csv"):
        shutil.copyfile(clean5 / f, clean / f)
    table = pd.read_csv(clean5 / "model_table.csv")
    table["event_name"] = table.checkin_date.map(CALENDAR).fillna("none")
    table["is_event_date"] = (table.event_name != "none").astype(int)
    table.to_csv(clean / "model_table.csv.gz", index=False)
    days = pd.date_range("2026-11-20", "2027-12-31").strftime("%Y-%m-%d")
    pd.DataFrame({"date": days, "event_name": [CALENDAR.get(d, "none") for d in days]}).to_csv(
        clean / "event_calendar.csv", index=False)
    if predictions:
        shutil.copyfile(models5 / "booking_v5_lgbm_predictions.csv", models / "booking_weekly_predictions.csv")
    (clean / "export_info.json").write_text(json.dumps({
        "complete": complete, "name": name, "prices": len(table), "hotels": int(table.booking_hotel_id.nunique()),
        "prices_collected": prices_collected, "model_learned_up_to": "2026-12-06",
        "model_choice": "new 25.25% vs old 27.29% on this week's unseen-hotel rows"}), encoding="utf-8")
    return clean, models


@pytest.fixture(scope="module")
def weekly_dirs(tmp_path_factory):
    data, extra = make_files_november(tmp_path_factory.mktemp("c2weekly"))
    export(data, "2026-12-06", prices_collected="20 November 2026 - 6 December 2026")
    export(data, "2026-12-08")
    return data, extra


def test_weekly_is_the_default_when_an_export_is_there(weekly_dirs, monkeypatch):
    d = HotelData(*weekly_dirs)
    assert d.version == "weekly" and d.prefix == "booking_weekly" and d.export == "2026-12-08"
    assert d.clean_dir.name == "2026-12-08" and d.models_dir.parent.name == "models_weekly"
    assert d.prices_collected == "20 November 2026 - 8 December 2026"
    assert d.live_dir == weekly_dirs[0] / "output_clean_weekly" / "live"        # the same for every export
    assert any(n.startswith("Weekly data:") and "learned up to 2026-12-06" in n for n in d.notes)
    assert d.stays.fair_price_lkr.notna().all()                                # model_table.csv.gz was read
    assert d.events is not None and d.events.name(date(2026, 12, 24)) == "Christmas"
    monkeypatch.setenv("C2_DATA_VERSION", "november")                          # the November data stays usable
    nov = HotelData(*weekly_dirs)
    assert nov.version == "november" and nov.events is None and nov.export is None


def test_an_older_export_can_be_chosen(weekly_dirs, monkeypatch):
    monkeypatch.setenv("C2_WEEKLY_EXPORT", "2026-12-06")
    d = HotelData(*weekly_dirs)
    assert d.export == "2026-12-06" and d.prices_collected == "20 November 2026 - 6 December 2026"


def test_unfinished_exports_are_never_used(tmp_path):
    data, extra = make_files_november(tmp_path)
    export(data, "2026-12-08", complete=False)                                 # stopped before the checks
    export(data, "2026-12-09", predictions=False)                              # no fair prices
    (data / "output_clean_weekly" / "2026-12-10.partial").mkdir()              # still being written
    assert settings.weekly_exports(data) == []
    assert settings.data_version(data) == "november"
    export(data, "2026-12-07")
    export(data, "2026-12-07_2")                                               # a second export on the same day
    assert [e[0] for e in settings.weekly_exports(data)] == ["2026-12-07", "2026-12-07_2"]
    assert HotelData(data, extra).export == "2026-12-07_2"


def test_no_export_yet_says_how_to_make_one(tmp_path, monkeypatch):
    data, extra = make_files_november(tmp_path)
    monkeypatch.setenv("C2_DATA_VERSION", "weekly")
    with pytest.raises(Exception, match="c2_export.py"):
        HotelData(data, extra)


def test_the_weekly_model_gets_its_own_event_inputs(weekly_dirs):
    events = EventCalendar(weekly_dirs[0] / "output_clean_weekly" / "2026-12-08" / "event_calendar.csv")
    today = date(2026, 12, 9)
    xmas = date_features(date(2026, 12, 24), 2, today, events)
    assert xmas["event_name"] == "Christmas" and xmas["is_event_date"] == 1 and xmas["lead_time_days"] == 15
    plain = date_features(date(2026, 12, 10), 2, today, events)
    assert plain["event_name"] == "none" and plain["is_event_date"] == 0
    assert events.name(date(2030, 1, 1)) == "none"                             # not in the calendar
    # the November / September models: no event_name, the old event windows (any night of the stay)
    old = date_features(date(2026, 12, 22), 2, today)
    assert "event_name" not in old and old["is_event_date"] == 1               # the night of 23 Dec is in a window
    assert date_features(date(2026, 12, 22), 2, today, events)["is_event_date"] == 0      # the weekly rule


def test_ranking_works_on_the_weekly_data(weekly_dirs):
    d = HotelData(*weekly_dirs)
    r = recommend(make_request(town="Kandy", ci="2027-01-20"), top_k=3, today="2026-12-09", data=d)
    hotels = r["results"][0]["ranked_hotels"]
    assert hotels and all(h["price"]["expected_price_lkr"] for h in hotels)
    assert r["prices_collected"] == "20 November 2026 - 8 December 2026" and r["data_version"] == "weekly"


def test_unseen_models_are_not_rebuilt_for_weekly_exports(weekly_dirs, monkeypatch):
    monkeypatch.setenv("C2_DATA_VERSION", "weekly")
    said = []
    assert build(weekly_dirs[0], log=said.append) is None
    assert "c2_export.py" in said[0]
