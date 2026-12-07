"""Loading helpers for optional restaurant review evidence."""

from pathlib import Path

import pandas as pd


ABSA_EVIDENCE_COLUMNS = [
    "osm_id",
    "food_score",
    "service_score",
    "ambience_score",
    "value_score",
    "location_score",
    "total_review_count",
    "available_aspect_count",
    "absa_quality_score",
]


def load_absa_evidence(path: Path) -> pd.DataFrame:
    """Load restaurant ABSA scores, or return an empty mergeable frame.

    Missing evidence is distinct from a malformed evidence export: only a
    missing file activates the existing cuisine-and-detour ranking fallback.
    """
    if not path.exists():
        return pd.DataFrame(columns=ABSA_EVIDENCE_COLUMNS)

    evidence = pd.read_csv(path)
    if "osm_id" not in evidence.columns:
        raise ValueError("Restaurant ABSA evidence must include an 'osm_id' column.")

    identifiers = evidence["osm_id"].astype("string").str.strip()
    if identifiers.isna().any() or identifiers.eq("").any():
        raise ValueError("Restaurant ABSA evidence contains an empty 'osm_id'.")
    if identifiers.duplicated().any():
        raise ValueError("Restaurant ABSA evidence contains duplicate 'osm_id' values.")

    evidence["osm_id"] = identifiers
    return evidence
