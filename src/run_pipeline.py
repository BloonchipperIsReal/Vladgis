"""One-command processing from raw GeoJSON files to map and report."""

from pathlib import Path

from src.database import BASE_DIR
from src.ingestion.load_to_postgis import main as load_data
from src.analytics.run_analytics import main as build_analytics
from src.analytics.capture_query_plans import main as capture_plans
from src.visualization.map import main as build_map
from src.analytics.build_report import main as build_report
from src.analytics.build_report import create_manual_check_csv

EXPECTED_RAW = [
    "bus_stops.geojson",
    "pharmacies.geojson",
    "schools.geojson",
    "shops.geojson",
    "buildings.geojson",
]


def validate_raw_inputs():
    raw_dir = BASE_DIR / "raw"
    missing = [name for name in EXPECTED_RAW if not (raw_dir / name).is_file()]
    empty = [
        name for name in EXPECTED_RAW
        if (raw_dir / name).is_file() and (raw_dir / name).stat().st_size == 0
    ]
    if missing or empty:
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if empty:
            details.append("empty: " + ", ".join(empty))
        raise FileNotFoundError("Raw input check failed — " + "; ".join(details))


def main():
    validate_raw_inputs()
    print("[1/6] Importing source GeoJSON, building raw/clean layers, and cleaning...")
    load_data()
    print("[2/6] Capturing EXPLAIN ANALYZE before/after spatial GiST...")
    capture_plans()
    print("[3/6] Building SQL analytical views using the spatial indexes...")
    build_analytics()
    print("[4/6] Creating five reproducible distance samples for visual inspection...")
    create_manual_check_csv(force=True)
    print("[5/6] Building grouped HTML map with the five validation connections...")
    build_map()
    print("[6/6] Generating numeric report and validation CSV files...")
    build_report()
    print("Pipeline completed. Deliverables: map.html, output/map.html, output/metrics_report.md.")


if __name__ == "__main__":
    main()
