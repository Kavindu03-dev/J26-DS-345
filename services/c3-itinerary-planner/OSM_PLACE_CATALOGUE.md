# OSM place-node catalogue (Phase 5A)

**Status:** A reproducible extraction and validated lookup catalogue are implemented. This is input data groundwork only. The multi-day itinerary optimizer, overnight-town selection, C2 accommodation queries, and confirmed-accommodation replanning remain unimplemented; the current `multi_destination` API remains unsupported.

## Source and reproducibility

The generated catalogue was extracted from the existing read-only source `D:\Component3_OSRM\sri-lanka-261001.osm.pbf`. The PBF header reports Geofabrik replication time `2026-10-01T20:22:06Z` (sequence `4640`) and generator `osmium/1.16.0`. Extraction used PyOsmium `4.4.0`, installed in the C3 development virtual environment. It is isolated from runtime dependencies in `requirements-data.txt`.

From `services/c3-itinerary-planner`, set `OSM_PBF_PATH` to the location of the approved Sri Lanka PBF on your machine, then run:

```powershell
..\..\.venv\Scripts\python.exe -m pip install -r requirements-data.txt
$env:OSM_PBF_PATH = '<path to the approved Sri Lanka PBF>'
..\..\.venv\Scripts\python.exe -m src.data.extract_osm_places `
  --input $env:OSM_PBF_PATH `
  --output 'Data/reference/sl_place_catalogue.csv'
```

The extractor reads the PBF and writes a CSV plus adjacent `.quality.json`; it refuses to overwrite either unless `--overwrite` is explicitly given. The generated catalogue is ignored by Git under the repository's runtime-data rule. Do not add it with force. To reproduce in another environment, obtain the same PBF snapshot through the project data owner and record its provenance; this phase did not download data. The source path is an explicit CLI input, not a baked-in application path.

## Contents and quality

The extraction retained named OSM **nodes** tagged `place=city`, `place=town`, or `place=village`. It produced 3,834 rows: 31 city, 374 town, and 3,429 village nodes. Forty-five matching tagged nodes had no name and were excluded. There were no invalid coordinates, duplicate OSM IDs, or unparsed population strings. 3,784 rows lack an English name, and 1,889 lack a population value. There are 175 repeated normalized-name groups; records and OSM IDs are retained separately.

Columns retain OSM ID, `name` and available `name:en`/`name:si`/`name:ta` values, place type, original node latitude/longitude, parsed and raw population, normalized primary name, source, and PBF snapshot. Coordinates are mapped place-node coordinates. They are **not** town boundaries, geometric centroids, verified town centres, hotel locations, or proof of accommodation or road access.

`src.data.place_catalogue` validates schema, IDs, supported place types, finite coordinates within the broad Sri Lanka plausibility extent, and at least one name. Exact normalized name matching returns all matches. `require_unique_place` raises an explicit not-found or ambiguity error; callers must resolve duplicate names by OSM identity or another grounded criterion. Overnight candidates default to city/town and label accommodation `unverified` and OSRM accessibility `not_checked`. Villages may be included as supplementary geographic candidates only.

The generated catalogue is a required runtime data artifact for future multi-destination requests that resolve place names or select provisional overnight towns. It is not checked into Git. The loader raises `FileNotFoundError` if the configured catalogue is missing; a multi-destination API integration must translate that into a structured `data_unavailable` response. Until that consumer exists, the API does not load this catalogue and continues to report multi-destination planning as unsupported. Generate the artifact before enabling that planner; do not fall back silently to attraction addresses or invented coordinates.

For the extracted catalogue, exact matching uniquely resolves Galle (OSM node `3639546887`, 6.0328139, 80.2149550) and Anuradhapura (`566574942`, 8.3349850, 80.4106096). These are place nodes, not hotel data. The OSRM verification on the current existing service returned Route API `Ok`, 304,098.9 m, 18,729.7 s, and 3,923 geometry coordinates. The 2x2 Table API returned `Ok`; Galle-to-Anuradhapura distance 302,823.2 m and duration 18,729.7 s. This validates road routing between those coordinates only; it is not a multi-day itinerary or evidence of endpoint accommodation.

## Attribution and limitations

OpenStreetMap data is available under the Open Database License (ODbL). Any distribution or public display of derived data must include appropriate attribution and follow the applicable ODbL terms; see [OpenStreetMap copyright and attribution](https://www.openstreetmap.org/copyright). Keep the source snapshot and attribution with derived outputs.

The catalogue covers nodes only, not `place` ways or relations. The broad extent is a plausibility check, not a country polygon. Place node position may differ from a locally accepted centre. OSM names, population values, road access and map coverage can be incomplete or stale. No lodging inventory or hotel availability is present. Before selecting an intermediate overnight, C3 must get a real C2 recommendation for a supported destination and require explicit selection/confirmation, or use a separately sourced and reviewed accommodation source. Do not infer hotel existence from a place node.
