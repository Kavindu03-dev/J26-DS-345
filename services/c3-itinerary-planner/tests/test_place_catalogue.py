import pandas as pd
import pytest

from src.data.place_catalogue import (
    AmbiguousPlaceError,
    PlaceCatalogueError,
    PlaceNotFoundError,
    load_place_catalogue,
    match_place_names,
    overnight_candidate_places,
    require_unique_place,
)


@pytest.fixture
def catalogue_file(tmp_path):
    rows = [
        {"osm_id": "1", "name": "Galle", "name_en": "Galle", "name_si": "ගාල්ල", "name_ta": "காலி", "place_type": "city", "latitude": 6.03, "longitude": 80.21, "population": "101000", "source": "OpenStreetMap", "source_snapshot": "2026-10-01T20:22:06Z"},
        {"osm_id": "2", "name": "Springfield", "name_en": "Springfield", "name_si": "", "name_ta": "", "place_type": "town", "latitude": 7.1, "longitude": 80.1, "population": "", "source": "OpenStreetMap", "source_snapshot": "2026-10-01T20:22:06Z"},
        {"osm_id": "3", "name": "Springfield", "name_en": "Springfield", "name_si": "", "name_ta": "", "place_type": "village", "latitude": 8.1, "longitude": 81.1, "population": "", "source": "OpenStreetMap", "source_snapshot": "2026-10-01T20:22:06Z"},
    ]
    path = tmp_path / "places.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_load_and_match_multilingual_normalized_name(catalogue_file):
    catalogue = load_place_catalogue(catalogue_file)
    assert len(catalogue) == 3
    assert require_unique_place(catalogue, "  GＡＬＬＥ ")["osm_id"] == "1"
    assert require_unique_place(catalogue, "காலி")["osm_id"] == "1"


def test_same_name_nodes_are_preserved_and_reported_ambiguous(catalogue_file):
    catalogue = load_place_catalogue(catalogue_file)
    assert len(match_place_names(catalogue, "springfield")) == 2
    with pytest.raises(AmbiguousPlaceError) as error:
        require_unique_place(catalogue, "Springfield")
    assert set(error.value.matches["osm_id"]) == {"2", "3"}


def test_unknown_name_and_empty_query_have_explicit_errors(catalogue_file):
    catalogue = load_place_catalogue(catalogue_file)
    with pytest.raises(PlaceNotFoundError):
        require_unique_place(catalogue, "No Such Place")
    with pytest.raises(ValueError):
        match_place_names(catalogue, "  ")


@pytest.mark.parametrize("column,value", [("latitude", 90.1), ("longitude", 83.0), ("latitude", float("nan"))])
def test_rejects_invalid_coordinates(catalogue_file, column, value):
    frame = pd.read_csv(catalogue_file, keep_default_na=False)
    frame.loc[0, column] = value
    frame.to_csv(catalogue_file, index=False)
    with pytest.raises(PlaceCatalogueError, match="coordinate|latitude|longitude"):
        load_place_catalogue(catalogue_file)


def test_rejects_duplicate_osm_ids(catalogue_file):
    frame = pd.read_csv(catalogue_file, keep_default_na=False)
    frame.loc[1, "osm_id"] = 1
    frame.to_csv(catalogue_file, index=False)
    with pytest.raises(PlaceCatalogueError, match="Duplicate OSM node IDs"):
        load_place_catalogue(catalogue_file)


def test_rejects_rows_without_any_language_name(catalogue_file):
    frame = pd.read_csv(catalogue_file, keep_default_na=False)
    frame.loc[0, ["name", "name_en", "name_si", "name_ta"]] = ""
    frame.to_csv(catalogue_file, index=False)
    with pytest.raises(PlaceCatalogueError, match="at least one OSM name"):
        load_place_catalogue(catalogue_file)


def test_overnight_candidates_prioritize_city_and_town_and_label_limits(catalogue_file):
    catalogue = load_place_catalogue(catalogue_file)
    primary = overnight_candidate_places(catalogue)
    assert set(primary["place_type"]) == {"city", "town"}
    assert set(primary["accommodation_status"]) == {"unverified"}
    assert set(primary["osrm_accessibility_status"]) == {"not_checked"}
    expanded = overnight_candidate_places(catalogue, include_villages=True)
    assert len(expanded) == 3
    assert expanded.loc[expanded.place_type.eq("village"), "candidate_tier"].iloc[0] == "supplementary"


def test_missing_catalogue_is_not_silently_replaced(tmp_path):
    with pytest.raises(FileNotFoundError, match="catalogue not found"):
        load_place_catalogue(tmp_path / "missing.csv")
