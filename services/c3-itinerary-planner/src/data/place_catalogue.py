"""Validated access to OSM place-node catalogues.

This catalogue records geographic place nodes only. It does not establish road
accessibility, overnight suitability, or hotel availability.
"""

from pathlib import Path
import math
import re
import unicodedata

import pandas as pd


PLACE_TYPES = frozenset({"city", "town", "village"})
PRIMARY_OVERNIGHT_TYPES = frozenset({"city", "town"})
# Broad Sri Lanka extent, deliberately wider than the current PBF's place-node
# coverage. This is a plausibility check, not a national-boundary polygon.
SRI_LANKA_BOUNDS = {"min_latitude": 5.5, "max_latitude": 10.2,
                    "min_longitude": 79.0, "max_longitude": 82.8}
NAME_FIELDS = ("name", "name_en", "name_si", "name_ta")
REQUIRED_COLUMNS = {
    "osm_id", "name", "name_en", "name_si", "name_ta", "place_type",
    "latitude", "longitude", "population", "source", "source_snapshot",
}


class PlaceCatalogueError(ValueError):
    """The catalogue is malformed or contains ambiguous place data."""


class PlaceNotFoundError(PlaceCatalogueError):
    """No catalogue entry matches the requested place name."""


class AmbiguousPlaceError(PlaceCatalogueError):
    """A name matched multiple OSM place nodes and needs explicit selection."""

    def __init__(self, query: str, matches: pd.DataFrame):
        self.query = query
        self.matches = matches.copy()
        choices = ", ".join(
            f"{row.osm_id} ({row.place_type}, {row.latitude:.5f},{row.longitude:.5f})"
            for row in matches.itertuples()
        )
        super().__init__(f"Place name {query!r} is ambiguous; select one OSM place explicitly: {choices}")


def normalize_place_name(value) -> str:
    """Normalize spacing and Unicode form for matching; retain raw names."""
    if value is None or pd.isna(value):
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip().casefold()


def _primary_name(row) -> str:
    for field in NAME_FIELDS:
        name = str(row.get(field, "") or "").strip()
        if name:
            return name
    return ""


def load_place_catalogue(path: str | Path) -> pd.DataFrame:
    """Read and validate a catalogue, preserving repeated names at distinct IDs."""
    catalogue_path = Path(path)
    if not catalogue_path.is_file():
        raise FileNotFoundError(f"OSM place catalogue not found: {catalogue_path}")
    frame = pd.read_csv(catalogue_path, dtype={"osm_id": "string"}, keep_default_na=False)
    missing = REQUIRED_COLUMNS - set(frame.columns)
    if missing:
        raise PlaceCatalogueError(f"Place catalogue is missing columns: {sorted(missing)}")
    frame["osm_id"] = frame["osm_id"].astype("string").str.strip()
    if frame["osm_id"].isna().any() or frame["osm_id"].eq("").any():
        raise PlaceCatalogueError("Every place record must have an OSM node ID.")
    if frame["osm_id"].duplicated().any():
        repeated = frame.loc[frame["osm_id"].duplicated(keep=False), "osm_id"].tolist()
        raise PlaceCatalogueError(f"Duplicate OSM node IDs: {repeated[:10]}")
    frame["place_type"] = frame["place_type"].astype(str).str.strip().str.casefold()
    invalid_types = sorted(set(frame["place_type"]) - PLACE_TYPES)
    if invalid_types:
        raise PlaceCatalogueError(f"Unsupported place_type values: {invalid_types}")
    for field, low, high in (("latitude", -90, 90), ("longitude", -180, 180)):
        frame[field] = pd.to_numeric(frame[field], errors="coerce")
        if frame[field].isna().any() or not frame[field].map(math.isfinite).all():
            raise PlaceCatalogueError(f"Place catalogue contains missing or non-finite {field} values.")
        if not frame[field].between(low, high).all():
            raise PlaceCatalogueError(f"Place catalogue contains out-of-range {field} values.")
    in_country_extent = (
        frame["latitude"].between(SRI_LANKA_BOUNDS["min_latitude"], SRI_LANKA_BOUNDS["max_latitude"])
        & frame["longitude"].between(SRI_LANKA_BOUNDS["min_longitude"], SRI_LANKA_BOUNDS["max_longitude"])
    )
    if not in_country_extent.all():
        raise PlaceCatalogueError("Place catalogue contains coordinates outside the configured Sri Lanka extent.")
    for field in NAME_FIELDS:
        frame[field] = frame[field].astype(str).str.strip()
    has_name = frame.loc[:, list(NAME_FIELDS)].apply(lambda col: col.ne("")).any(axis=1)
    if not has_name.all():
        raise PlaceCatalogueError("Every catalogue row must retain at least one OSM name tag.")
    frame["population"] = pd.to_numeric(frame["population"].replace("", pd.NA), errors="coerce").astype("Int64")
    frame["name_normalized"] = frame.apply(lambda row: normalize_place_name(_primary_name(row)), axis=1)
    if frame["name_normalized"].eq("").any():
        raise PlaceCatalogueError("Place-name normalization produced empty values.")
    return frame


def match_place_names(catalogue: pd.DataFrame, query: str, *, place_types=None) -> pd.DataFrame:
    """Return every exact normalized-name match; never choose among duplicates."""
    normalized_query = normalize_place_name(query)
    if not normalized_query:
        raise ValueError("A non-empty place name is required.")
    allowed = set(place_types) if place_types is not None else PLACE_TYPES
    unknown = allowed - PLACE_TYPES
    if unknown:
        raise ValueError(f"Unsupported place types: {sorted(unknown)}")
    name_match = pd.Series(False, index=catalogue.index)
    for field in NAME_FIELDS:
        name_match |= catalogue[field].map(normalize_place_name).eq(normalized_query)
    return catalogue.loc[name_match & catalogue["place_type"].isin(allowed)].copy()


def require_unique_place(catalogue: pd.DataFrame, query: str, *, place_types=None) -> pd.Series:
    matches = match_place_names(catalogue, query, place_types=place_types)
    if matches.empty:
        raise PlaceNotFoundError(f"No OSM place node matches {query!r}.")
    if len(matches) > 1:
        raise AmbiguousPlaceError(query, matches)
    return matches.iloc[0]


def overnight_candidate_places(catalogue: pd.DataFrame, *, include_villages: bool = False) -> pd.DataFrame:
    """Return geographic candidates; accommodation and road access stay unverified."""
    types = PRIMARY_OVERNIGHT_TYPES | ({"village"} if include_villages else set())
    result = catalogue.loc[catalogue["place_type"].isin(types)].copy()
    result["accommodation_status"] = "unverified"
    result["osrm_accessibility_status"] = "not_checked"
    result["candidate_tier"] = result["place_type"].map(
        lambda value: "primary" if value in PRIMARY_OVERNIGHT_TYPES else "supplementary"
    )
    return result
