"""Extract five OSM feature collections from the local regional PBF."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from pyrosm import OSM

BASE_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = BASE_DIR / "raw"
SETTINGS_FILE = BASE_DIR / "config" / "settings.yaml"

LAYERS = {
    "bus_stops": {
        "filter": {"highway": ["bus_stop"]},
        "nodes": True, "ways": False, "relations": False,
    },
    "pharmacies": {
        "filter": {"amenity": ["pharmacy"]},
        "nodes": True, "ways": True, "relations": True,
    },
    "schools": {
        "filter": {"amenity": ["school"]},
        "nodes": True, "ways": True, "relations": True,
    },
    "shops": {
        "filter": {"shop": ["supermarket", "convenience"]},
        "nodes": True, "ways": True, "relations": True,
    },
    "buildings": {
        "filter": {"building": ["apartments", "residential", "house"]},
        "nodes": True, "ways": True, "relations": True,
    },
}


def load_source_settings():
    with SETTINGS_FILE.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}
    source = settings.get("source", {})
    pbf_file = BASE_DIR / source.get("pbf", "")
    bbox = source.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise ValueError("source.bbox must be [west, south, east, north]")
    if not pbf_file.is_file() and pbf_file.name.endswith(".osm.pbf"):
        # The supplied download may still have the name *.osm. Detect the
        # PBF header and rename it (fast filesystem rename, no data copy).
        alternate = pbf_file.with_suffix("")
        if alternate.is_file():
            with alternate.open("rb") as stream:
                header = stream.read(256)
            if b"OSMHeader" in header:
                alternate.rename(pbf_file)
                print(f"Detected binary PBF; renamed {alternate.name} -> {pbf_file.name}")
            else:
                raise ValueError(
                    f"{alternate} is not a binary OSM PBF file. "
                    "Expected PBF header marker OSMHeader."
                )
    return pbf_file, [float(value) for value in bbox]


def is_valid_existing_geojson(path: Path) -> bool:
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        return (
            data.get("type") == "FeatureCollection"
            and isinstance(data.get("features"), list)
            and len(data["features"]) > 0
        )
    except (OSError, json.JSONDecodeError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="recreate all raw GeoJSON files")
    args = parser.parse_args()

    pbf_file, bbox = load_source_settings()
    if not pbf_file.is_file():
        raise FileNotFoundError(
            f"PBF not found: {pbf_file}\n"
            "Update config/settings.yaml so source.pbf points to your local .osm.pbf file."
        )

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    existing = {
        name: is_valid_existing_geojson(RAW_DIR / f"{name}.geojson")
        for name in LAYERS
    }
    if all(existing.values()) and not args.force:
        print("All five valid raw GeoJSON files already exist; skipping extraction.")
        print("Use --force only when you intentionally want to rebuild them.")
        return

    print(f"Reading {pbf_file.name}; bbox west/south/east/north={bbox}")
    osm = OSM(str(pbf_file), bounding_box=bbox)

    for layer_name, spec in LAYERS.items():
        output_path = RAW_DIR / f"{layer_name}.geojson"
        if existing[layer_name] and not args.force:
            print(f"{layer_name}: valid file exists, skipped")
            continue

        print(f"Extracting {layer_name}...")
        frame = osm.get_data_by_custom_criteria(
            custom_filter=spec["filter"],
            filter_type="keep",
            keep_nodes=spec["nodes"],
            keep_ways=spec["ways"],
            keep_relations=spec["relations"],
        )
        if frame is None or frame.empty:
            raise RuntimeError(
                f"No features returned for {layer_name}; no empty GeoJSON was written."
            )

        temp_path = RAW_DIR / f"{layer_name}.tmp.geojson"
        frame.to_file(temp_path, driver="GeoJSON", index=False, engine="pyogrio")
        if not is_valid_existing_geojson(temp_path):
            temp_path.unlink(missing_ok=True)
            raise RuntimeError(f"Pyrosm did not create a valid FeatureCollection for {layer_name}")
        temp_path.replace(output_path)
        print(f"{layer_name}: {len(frame):,} features -> {output_path}")

    missing = [name for name in LAYERS if not is_valid_existing_geojson(RAW_DIR / f"{name}.geojson")]
    if missing:
        raise RuntimeError("Raw extraction incomplete: " + ", ".join(missing))
    print("All five raw GeoJSON layers are ready.")


if __name__ == "__main__":
    main()
