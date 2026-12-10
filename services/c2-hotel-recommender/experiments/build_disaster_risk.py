"""
Floods, landslides and storms by district and month - the "can it go wrong in that month?" part of the
free-cancellation advice (Gap 6). Replaces the rough rainy months (settings.RAINY_MONTHS).

Source: DesInventar Sri Lanka, the national disaster database of the Disaster Management Centre
(http://www.desinventar.lk:8081/DesInventar, region "Sri Lanka", code sl; open data). Two tables were downloaded on
30 Nov 2026 from its statistics page (district x year x month; sums of deaths, missing, affected, houses), for these
events only: FLOOD, FLASH FLOOD, URBAN FLOOD, HEAVY RAINS, CYCLONE & FLOOD, SPATE, LANDSLIDE, EARTH SLIP, ROCK FALL,
CUTTING FAILURE, CYCLONE, STORM, STRONG WIND, GALE, TORNADO, SURGE:
    desinventar_sl_weather_2000-2019_by_district_month_2026-11-30.xls
    desinventar_sl_weather_2020-2026_by_district_month_2026-11-30.xls
(in D:\\Research\\hotel_preprocessing\\hotel_preprocessing\\data\\desinventar\\; the address of each download is in the
DOWNLOAD line below; the site answers from Sri Lanka, not from every cloud computer).

A district-month is DISRUPTED when its floods / landslides / storms that month affected 1,000+ people, killed or left
missing anyone, or damaged / destroyed 50+ houses (fixed before looking at the results).
Risk of a district in a month = the share of years in which that district-month was disrupted.

    python experiments/build_disaster_risk.py [folder with the two .xls files]
    -> src/c2/reference/disaster_risk_district_month.csv     used by the service (years 2000-2025)
    -> experiments/disaster_risk_backtest.csv                 built on 2000-2019, tested on 2020-2025

Back-test (30 Nov 2026), 25 districts x 72 months of 2020-2025 = 1,800 district-months, 377 disrupted (20.9%):
                                       flags   catches   disrupted when flagged / not
    rough rainy months (old rule)      34.0%    61.0%    37.6% / 12.4%
    district hit in 1 of 4 past years  22.3%    43.5%    40.8% / 15.2%      <- the rule used now
    district hit in 1 of 5 past years  31.3%    54.6%    36.5% / 13.8%
The more often a district-month was hit in 2000-2019, the more often it was hit again in 2020-2025: never 5.8%,
1-2 years 14.0%, 3-4 years 23.6%, 5-6 years 36.4%, 7+ years 49.3%.
"""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "src" / "c2" / "reference" / "disaster_risk_district_month.csv"
FOLDER = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\Research\hotel_preprocessing\hotel_preprocessing\data\desinventar")
FILES = ["desinventar_sl_weather_2000-2019_by_district_month_2026-11-30.xls",
         "desinventar_sl_weather_2020-2026_by_district_month_2026-11-30.xls"]
EVENTS = ["FLOOD", "FLASH FLOOD", "URBAN FLOOD", "HEAVY RAINS", "CYCLONE & FLOOD", "SPATE", "LANDSLIDE", "EARTH SLIP",
          "ROCK FALL", "CUTTING FAILURE", "CYCLONE", "STORM", "STRONG WIND", "GALE", "TORNADO", "SURGE"]
DOWNLOAD = ("http://www.desinventar.lk:8081/DesInventar/stats_excel.jsp?bookmark=1&countrycode=sl&lang=EN&logic=AND"
            "&frompage=/definestats.jsp&bSum=Y&_stat=lev1_name_en,fichas.fechano,fichas.fechames&nlevels=3"
            "&_variables=1,fichas.muertos,fichas.desaparece,fichas.afectados,fichas.damnificados,fichas.vivdest,"
            "fichas.vivafec&eventos=<each event>&fromyear=<from>&toyear=<to>")
FIRST, LAST_TRAIN, LAST = 2000, 2019, 2025      # 2026 is not finished: left out
HIGH_SHARE = 0.25                                # hit in 1 of every 4 years or more -> a reason to stay flexible


def read_table(path):
    """DesInventar statistics sheet -> one row per district, year and month."""
    x = pd.read_excel(path, header=None, engine="xlrd")
    d = x.iloc[2:, :10].copy()
    d.columns = ["district", "year", "month", "cards", "deaths", "missing", "affected", "victims",
                 "houses_destroyed", "houses_damaged"]
    d = d[d.district.notna() & (d.district.astype(str).str.upper() != "TOTAL")]
    for c in d.columns[1:]:
        d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0)
    d["year"], d["month"] = d.year.astype(int), d.month.astype(int)
    return d[d.month.between(1, 12)]


def disrupted(d):
    return d[(d.affected + d.victims >= 1000) | (d.deaths + d.missing >= 1) |
             (d.houses_destroyed + d.houses_damaged >= 50)]


def risk_table(d, first, last):
    hit = disrupted(d[d.year.between(first, last)])
    years = last - first + 1
    districts = sorted(d.district.unique())
    k = hit.groupby(["district", "month"]).year.nunique()
    rows = [{"district": dist, "month": m, "years": years, "years_hit": int(k.get((dist, m), 0))}
            for dist in districts for m in range(1, 13)]
    t = pd.DataFrame(rows)
    t["share"] = (t.years_hit / t.years).round(3)
    t["high"] = t.share >= HIGH_SHARE
    t["period"] = f"{first}-{last}"
    return t


def backtest(d, rough=None):
    """Build on 2000-2019, check on 2020-2025. rough(district, month) -> bool: the old rainy-month rule."""
    t = risk_table(d, FIRST, LAST_TRAIN).set_index(["district", "month"])
    test = disrupted(d[d.year.between(LAST_TRAIN + 1, LAST)])
    actual = set(zip(test.district, test.year, test.month))
    b = pd.DataFrame([(dist, y, m, t.loc[(dist, m), "share"], (dist, y, m) in actual)
                      for dist, m in t.index for y in range(LAST_TRAIN + 1, LAST + 1)],
                     columns=["district", "year", "month", "share", "hit"])
    rules = {"district hit in 1 of 4 past years (used)": b.share >= HIGH_SHARE - 1e-9,
             "district hit in 1 of 5 past years": b.share >= 0.2 - 1e-9}
    if rough is not None:
        rules["rough rainy months (old rule)"] = pd.Series([rough(x, m) for x, m in zip(b.district, b.month)])
    out = []
    for name, flag in rules.items():
        out.append({"rule": name, "district_months": len(b), "disrupted": int(b.hit.sum()),
                    "flagged_pct": round(100 * flag.mean(), 1),
                    "catches_pct": round(100 * b.hit[flag].sum() / b.hit.sum(), 1),
                    "disrupted_when_flagged_pct": round(100 * b.hit[flag].mean(), 1),
                    "disrupted_when_not_pct": round(100 * b.hit[~flag].mean(), 1)})
    bins = pd.cut(b.share * 20, [-0.5, 0.5, 2.5, 4.5, 6.5, 20.5],
                  labels=["0 of 20 years", "1-2", "3-4", "5-6", "7+"])
    for label, g in b.groupby(bins, observed=True):
        out.append({"rule": f"calibration: hit in {label} (2000-2019)", "district_months": len(g),
                    "disrupted": int(g.hit.sum()), "disrupted_when_flagged_pct": round(100 * g.hit.mean(), 1)})
    return pd.DataFrame(out)


def rough_rule():
    """The old rule per district: the rainy months of the area most of the district's hotel towns belong to."""
    sys.path.insert(0, str(HERE.parent))
    from src.c2 import settings
    hotels = Path(settings.data_dir()) / "output_clean_v5" / "hotels_booking.csv"
    if not hotels.exists():
        return None
    h = pd.read_csv(hotels, usecols=["town", "district"])
    h["area"] = h.town.map(settings.TOWN_AREA)
    area = h.dropna().groupby("district").area.agg(lambda x: x.value_counts().index[0]).to_dict()
    return lambda dist, m: dist in area and m in settings.RAINY_MONTHS[area[dist]]


def main():
    d = pd.concat([read_table(FOLDER / f) for f in FILES], ignore_index=True)
    table = risk_table(d, FIRST, LAST)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT, index=False)
    print(f"{OUT}: {len(table)} district-months, high in {int(table.high.sum())}")
    bt = backtest(d, rough_rule())
    bt.to_csv(HERE / "disaster_risk_backtest.csv", index=False)
    pd.set_option("display.width", 200)
    print(bt.to_string(index=False))


if __name__ == "__main__":
    main()
