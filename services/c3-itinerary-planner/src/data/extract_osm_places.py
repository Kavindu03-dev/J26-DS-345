"""Stream named Sri Lankan OSM city, town, and village nodes into a CSV.

Run with: python -m src.data.extract_osm_places --input <PBF> --output <CSV>
Requires the offline-only dependency in requirements-data.txt.
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
from importlib.metadata import version as package_version
import json
import math
import os
from pathlib import Path
import re
import tempfile

import osmium

from .place_catalogue import NAME_FIELDS, normalize_place_name


TARGET_PLACE_TYPES = frozenset({"city", "town", "village"})
OUTPUT_COLUMNS = [
    "osm_id", "name", "name_en", "name_si", "name_ta", "place_type",
    "latitude", "longitude", "population", "population_raw", "name_normalized",
    "source", "source_snapshot",
]


def parse_population(value):
    raw = (value or "").strip()
    if not raw:
        return "", "", "missing"
    digits = re.sub(r"[\s,]", "", raw)
    if not digits.isdigit():
        return "", raw, "invalid"
    return int(digits), raw, "valid"


def _safe_name(tags, key):
    value = tags.get(key, "")
    return value.strip() if value else ""


class PlaceNodeWriter(osmium.SimpleHandler):
    def __init__(self, csv_writer, snapshot, source_box):
        super().__init__()
        self.writer = csv_writer
        self.snapshot = snapshot
        self.source_box = source_box
        self.place_tag_counts = Counter()
        self.target_tag_counts = Counter()
        self.written_by_type = Counter()
        self.skipped_unnamed = 0
        self.invalid_coordinates = 0
        self.duplicate_ids = 0
        self.missing_english_names = 0
        self.missing_population = 0
        self.invalid_population = 0
        self.seen_ids = set()
        self.name_locations = defaultdict(list)
        self.extents = {"min_latitude": None, "max_latitude": None,
                        "min_longitude": None, "max_longitude": None}

    def node(self, node):
        tags = node.tags
        place_type = (tags.get("place") or "").strip().casefold()
        if not place_type:
            return
        self.place_tag_counts[place_type] += 1
        if place_type not in TARGET_PLACE_TYPES:
            return
        self.target_tag_counts[place_type] += 1
        names = {
            "name": _safe_name(tags, "name"),
            "name_en": _safe_name(tags, "name:en"),
            "name_si": _safe_name(tags, "name:si"),
            "name_ta": _safe_name(tags, "name:ta"),
        }
        canonical = next((names[field] for field in NAME_FIELDS if names[field]), "")
        if not canonical:
            self.skipped_unnamed += 1
            return
        if str(node.id) in self.seen_ids:
            self.duplicate_ids += 1
            return
        self.seen_ids.add(str(node.id))
        if not node.location.valid():
            self.invalid_coordinates += 1
            return
        latitude, longitude = float(node.location.lat), float(node.location.lon)
        if (not math.isfinite(latitude) or not math.isfinite(longitude)
                or not -90 <= latitude <= 90 or not -180 <= longitude <= 180
                or not self.source_box.contains(node.location)):
            self.invalid_coordinates += 1
            return
        population, population_raw, population_status = parse_population(tags.get("population"))
        self.missing_english_names += not bool(names["name_en"])
        self.missing_population += population_status == "missing"
        self.invalid_population += population_status == "invalid"
        normalized = normalize_place_name(canonical)
        self.name_locations[normalized].append({"osm_id": str(node.id), "name": canonical,
                                                "place_type": place_type, "latitude": latitude,
                                                "longitude": longitude})
        self.extents["min_latitude"] = latitude if self.extents["min_latitude"] is None else min(self.extents["min_latitude"], latitude)
        self.extents["max_latitude"] = latitude if self.extents["max_latitude"] is None else max(self.extents["max_latitude"], latitude)
        self.extents["min_longitude"] = longitude if self.extents["min_longitude"] is None else min(self.extents["min_longitude"], longitude)
        self.extents["max_longitude"] = longitude if self.extents["max_longitude"] is None else max(self.extents["max_longitude"], longitude)
        self.written_by_type[place_type] += 1
        self.writer.writerow({
            "osm_id": str(node.id), **names, "place_type": place_type,
            "latitude": f"{latitude:.7f}", "longitude": f"{longitude:.7f}",
            "population": population, "population_raw": population_raw,
            "name_normalized": normalized, "source": "OpenStreetMap",
            "source_snapshot": self.snapshot,
        })

    def quality_summary(self):
        duplicate_name_groups = {
            name: records for name, records in self.name_locations.items() if len(records) > 1
        }
        return {
            "total_extracted_records": sum(self.written_by_type.values()),
            "records_by_place_type": {kind: self.written_by_type[kind] for kind in sorted(TARGET_PLACE_TYPES)},
            "matching_place_tags_seen": {kind: self.target_tag_counts[kind] for kind in sorted(TARGET_PLACE_TYPES)},
            "other_place_tag_counts_not_included_as_candidates": dict(sorted(
                (key, value) for key, value in self.place_tag_counts.items()
                if key not in TARGET_PLACE_TYPES
            )),
            "skipped_target_nodes_without_any_name_tag": self.skipped_unnamed,
            "missing_english_names": self.missing_english_names,
            "missing_population_values": self.missing_population,
            "unparsed_population_values": self.invalid_population,
            "invalid_coordinate_records": self.invalid_coordinates,
            "duplicate_osm_identifiers": self.duplicate_ids,
            "duplicate_normalized_name_groups": len(duplicate_name_groups),
            "duplicate_normalized_name_records": sum(len(items) for items in duplicate_name_groups.values()),
            "duplicate_name_examples": list(duplicate_name_groups.items())[:50],
            "coordinate_coverage": self.extents,
        }


def extract(input_path: Path, output_path: Path, summary_path: Path, *, overwrite=False):
    input_path, output_path, summary_path = map(Path, (input_path, output_path, summary_path))
    if not input_path.is_file():
        raise FileNotFoundError(f"Input PBF not found: {input_path}")
    if output_path.resolve() == input_path.resolve():
        raise ValueError("Output CSV must not overwrite the source PBF.")
    if summary_path.resolve() == input_path.resolve():
        raise ValueError("Summary JSON must not overwrite the source PBF.")
    existing = [path for path in (output_path, summary_path) if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing output(s): {existing}; pass --overwrite explicitly.")

    reader = osmium.io.Reader(str(input_path))
    header = reader.header()
    source_box = header.box()
    header_metadata = {
        key: header.get(key) for key in (
            "generator", "osmosis_replication_timestamp", "osmosis_replication_sequence_number",
            "osmosis_replication_base_url", "pbf_dense_nodes",
        ) if header.get(key) is not None
    }
    reader.close()
    snapshot = header_metadata.get("osmosis_replication_timestamp") or f"filename:{input_path.name}"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    csv_tmp = None
    json_tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False,
                                         dir=output_path.parent, suffix=".tmp") as temp_csv:
            csv_tmp = Path(temp_csv.name)
            writer = csv.DictWriter(temp_csv, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            handler = PlaceNodeWriter(writer, snapshot, source_box)
            handler.apply_file(str(input_path), locations=False)

        csv_summary = handler.quality_summary()
        metadata = input_path.stat()
        summary = {
            "source": "OpenStreetMap PBF",
            "input_pbf": str(input_path.resolve()),
            "input_pbf_bytes": metadata.st_size,
            "input_pbf_modified_utc": datetime.fromtimestamp(metadata.st_mtime, timezone.utc).isoformat(),
            "pbf_header": header_metadata,
            "pbf_header_bounds": str(source_box),
            "pyosmium_version": package_version("osmium"),
            "output_csv": str(output_path.resolve()),
            "output_bytes": csv_tmp.stat().st_size,
            "schema": OUTPUT_COLUMNS,
            "quality": csv_summary,
        }
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", delete=False,
                                         dir=summary_path.parent, suffix=".tmp") as temp_json:
            json_tmp = Path(temp_json.name)
            json.dump(summary, temp_json, ensure_ascii=False, indent=2)
            temp_json.write("\n")
        if output_path.exists() and overwrite:
            output_path.unlink()
        if summary_path.exists() and overwrite:
            summary_path.unlink()
        os.replace(csv_tmp, output_path)
        csv_tmp = None
        os.replace(json_tmp, summary_path)
        json_tmp = None
        return summary
    finally:
        for temp_path in (csv_tmp, json_tmp):
            if temp_path and temp_path.exists():
                temp_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Read-only source OSM PBF path")
    parser.add_argument("--output", required=True, type=Path, help="Generated catalogue CSV path")
    parser.add_argument("--summary", type=Path, help="Quality JSON path (default: <output>.quality.json)")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing generated outputs explicitly")
    args = parser.parse_args()
    summary_path = args.summary or args.output.with_suffix(".quality.json")
    summary = extract(args.input, args.output, summary_path, overwrite=args.overwrite)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
