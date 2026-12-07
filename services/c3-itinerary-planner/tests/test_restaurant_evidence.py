import json
from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd
import pytest

from src.restaurants.evidence import load_absa_evidence


RANKER = Path(__file__).resolve().parents[1] / "src" / "restaurants" / "06_rank_restaurants_with_absa.py"
EVIDENCE_HELPER = RANKER.with_name("evidence.py")


def test_missing_absa_export_returns_empty_mergeable_evidence(tmp_path):
    evidence = load_absa_evidence(tmp_path / "missing.csv")

    assert "osm_id" in evidence.columns
    assert "total_review_count" in evidence.columns
    assert evidence.empty


def test_existing_absa_export_is_loaded_without_changing_scores(tmp_path):
    path = tmp_path / "scores.csv"
    expected = pd.DataFrame({"osm_id": ["node/1"], "food_score": [4.2]})
    expected.to_csv(path, index=False)

    actual = load_absa_evidence(path)

    assert actual["osm_id"].tolist() == expected["osm_id"].tolist()
    assert actual["food_score"].tolist() == expected["food_score"].tolist()


@pytest.mark.parametrize(
    ("csv_content", "message"),
    [
        ("restaurant_id,food_score\nnode/1,0.8\n", "must include an 'osm_id'"),
        ("osm_id,food_score\nnode/1,0.8\nnode/1,0.9\n", "duplicate 'osm_id'"),
        ("osm_id,food_score\n,0.8\n", "empty 'osm_id'"),
    ],
)
def test_malformed_absa_evidence_is_rejected(tmp_path, csv_content, message):
    path = tmp_path / "malformed.csv"
    path.write_text(csv_content, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_absa_evidence(path)


def run_ranker(tmp_path, *, absa_content=None):
    project = tmp_path / "isolated-c3"
    restaurants = project / "src" / "restaurants"
    restaurants.mkdir(parents=True)
    shutil.copy2(RANKER, restaurants / RANKER.name)
    shutil.copy2(EVIDENCE_HELPER, restaurants / EVIDENCE_HELPER.name)

    input_dir = project / "Data" / "input"
    processed_dir = project / "Data" / "processed"
    input_dir.mkdir(parents=True)
    processed_dir.mkdir(parents=True)
    (project / "ABSA" / "output").mkdir(parents=True)

    (input_dir / "c2_c3_input.json").write_text(
        json.dumps(
            {
                "trip_id": "isolated-test",
                "restaurant_preferences": {
                    "aspect_importance": {
                        "food": 5,
                        "service": 4,
                        "ambience": 3,
                        "value": 5,
                        "location": 3,
                    },
                    "cuisine_preferences": {"sri_lankan": 5, "local": 5},
                },
            }
        ),
        encoding="utf-8",
    )
    pd.DataFrame(
        [
            {
                "day": 1,
                "osm_id": "node/100",
                "name": "Evidence Match",
                "cuisine": "sri_lankan",
                "detour_score": 0.8,
                "detour_time_min": 2,
            },
            {
                "day": 1,
                "osm_id": "node/200",
                "name": "Fallback Candidate",
                "cuisine": "unlisted",
                "detour_score": 0.4,
                "detour_time_min": 4,
            },
        ]
    ).to_csv(processed_dir / "restaurant_detour_scores.csv", index=False)

    evidence_path = project / "ABSA" / "output" / "restaurant_aspect_scores.csv"
    if absa_content is not None:
        if isinstance(absa_content, str):
            evidence_path.write_text(absa_content, encoding="utf-8")
        else:
            pd.DataFrame(absa_content).to_csv(evidence_path, index=False)

    completed = subprocess.run(
        [sys.executable, str(restaurants / RANKER.name)],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    output_path = processed_dir / "final_ranked_restaurants.csv"
    output = pd.read_csv(output_path) if output_path.exists() else None
    return completed, output


def test_ranker_uses_matched_evidence_and_fallback_per_restaurant(tmp_path):
    completed, output = run_ranker(
        tmp_path,
        absa_content=[
            {
                "osm_id": "node/100",
                "food_score": 0.9,
                "service_score": 0.8,
                "total_review_count": 10,
                "available_aspect_count": 2,
                "absa_quality_score": 0.9,
            }
        ],
    )

    assert completed.returncode == 0, completed.stderr
    matched = output.set_index("osm_id").loc["node/100"]
    fallback = output.set_index("osm_id").loc["node/200"]
    assert matched["has_absa_data"]
    assert matched["scoring_mode"] == "absa+cuisine+detour"
    weighted_score = round((0.9 * 5 + 0.8 * 4) / 9, 4)
    assert matched["weighted_absa_score"] == weighted_score
    assert matched["final_restaurant_score"] == round(
        0.45 * weighted_score + 0.20 * 1.0 + 0.35 * 0.8, 4
    )
    assert not fallback["has_absa_data"]
    assert fallback["scoring_mode"] == "cuisine+detour"
    assert fallback["final_restaurant_score"] == round(
        (0.20 * 0.5 + 0.35 * 0.4) / (0.20 + 0.35), 4
    )


def test_ranker_uses_fallback_when_evidence_file_is_missing(tmp_path):
    completed, output = run_ranker(tmp_path)

    assert completed.returncode == 0, completed.stderr
    assert "evidence is unavailable" in completed.stdout
    assert output["has_absa_data"].eq(False).all()
    assert output["scoring_mode"].eq("cuisine+detour").all()


def test_ranker_fails_clearly_for_malformed_evidence(tmp_path):
    completed, output = run_ranker(
        tmp_path,
        absa_content="restaurant_id,food_score\nnode/100,0.9\n",
    )

    assert completed.returncode != 0
    assert "must include an 'osm_id' column" in completed.stderr
    assert output is None
