"""Check the DE-15 deliverables after the full pipeline has completed."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import yaml

from src.database import BASE_DIR, get_connection

LAYERS = ["bus_stops", "pharmacies", "schools", "shops", "buildings"]
RAW_FILES = [f"{layer}.geojson" for layer in LAYERS]


def check(label, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {label}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def main():
    failures = []
    warnings = []

    raw_dir = BASE_DIR / "raw"
    for filename in RAW_FILES:
        path = raw_dir / filename
        valid = False
        feature_count = 0
        if path.is_file() and path.stat().st_size > 0:
            try:
                with path.open("r", encoding="utf-8") as stream:
                    payload = json.load(stream)
                valid = payload.get("type") == "FeatureCollection" and isinstance(payload.get("features"), list)
                feature_count = len(payload.get("features", [])) if valid else 0
                valid = valid and feature_count > 0
            except (OSError, json.JSONDecodeError, AttributeError):
                valid = False
        if not check(f"raw/{filename} valid FeatureCollection", valid, f"features={feature_count}"):
            failures.append(filename)

    report_path = BASE_DIR / "output" / "metrics_report.md"
    map_path = BASE_DIR / "map.html"
    output_map = BASE_DIR / "output" / "map.html"
    plan_path = BASE_DIR / "output" / "explain_before_after.txt"
    gaps_csv = BASE_DIR / "output" / "gaps_top20.csv"
    manual_csv = BASE_DIR / "output" / "manual_distance_check.csv"

    for label, path in [
        ("root map.html", map_path),
        ("output/map.html", output_map),
        ("output/metrics_report.md", report_path),
        ("output/explain_before_after.txt", plan_path),
        ("output/gaps_top20.csv", gaps_csv),
        ("output/manual_distance_check.csv", manual_csv),
    ]:
        if not check(label, path.is_file() and path.stat().st_size > 0):
            failures.append(label)

    if map_path.is_file():
        map_size_mb = map_path.stat().st_size / (1024 * 1024)
        ok_size = map_size_mb <= 10
        print(f"[{'PASS' if ok_size else 'WARN'}] HTML map size — {map_size_mb:.2f} MB")
        if not ok_size:
            warnings.append("Map exceeds 10 MB; consider reducing the feature payload")
        map_text = map_path.read_text(encoding="utf-8", errors="replace")
        attribution_ok = "© Участники OpenStreetMap" in map_text
        if not check("OSM attribution in map", attribution_ok):
            failures.append("Map attribution missing")
        def map_contains_label(label):
            # Folium JSON-escapes non-ASCII strings as \uXXXX sequences.
            escaped = json.dumps(label, ensure_ascii=True)[1:-1]
            return label in map_text or escaped in map_text

        thematic_labels = ["Остановки", "Аптеки", "Школы", "Продуктовые магазины", "Жилые дома"]
        missing_labels = [label for label in thematic_labels if not map_contains_label(label)]
        if not check("five thematic map toggles", not missing_labels, ", ".join(missing_labels)):
            failures.append("One or more thematic map toggles are missing")
        if not check("visual distance-validation layer", map_contains_label("Пять проверочных расстояний")):
            failures.append("Map does not contain the five distance-validation connections")

    if report_path.is_file():
        report_text = report_path.read_text(encoding="utf-8", errors="replace")
        report_attribution_ok = "© Участники OpenStreetMap" in report_text
        completeness_note_ok = "может отсутствовать" in report_text or "может не содержать" in report_text
        if not check("OSM attribution in report", report_attribution_ok):
            failures.append("Report attribution missing")
        if not check("OSM completeness limitation in report", completeness_note_ok):
            failures.append("OSM completeness limitation missing from report")

    if plan_path.is_file():
        plan_text = plan_path.read_text(encoding="utf-8", errors="replace")
        before_section = plan_text.split("BEFORE:", 1)[-1].split("AFTER:", 1)[0]
        has_before = "BEFORE:" in plan_text and any(
            scan in before_section for scan in ("Seq Scan", "Index Scan", "Bitmap Heap Scan")
        )
        after_section = plan_text.split("AFTER: GiST index path", 1)[-1]
        has_index = any(
            index_name in after_section
            for index_name in ("idx_osm_pharmacies_point_gist", "idx_osm_features_point_utm_gist")
        )
        if not check("EXPLAIN before/after", has_before and has_index):
            failures.append("EXPLAIN before/after does not show both seq and GiST index paths")

    if manual_csv.is_file():
        with manual_csv.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        has_five = len(rows) == 5
        if not check("five random distance samples", has_five, f"rows={len(rows)}"):
            failures.append("Expected five distance samples; check that at least five cleaned houses exist")
        manual_done = has_five and all(
            row.get("manual_map_check", "").strip().upper() in {"ПРОВЕРЕНО", "CHECKED", "YES"}
            for row in rows
        )
        if not check("five manual distance checks", manual_done, f"rows={len(rows)}"):
            warnings.append("Manually verify all five distance samples using the validation lines on map.html and mark ПРОВЕРЕНО in the CSV")

    settings_path = BASE_DIR / "config" / "settings.yaml"
    with settings_path.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}
    west, south, east, north = [float(v) for v in settings.get("source", {}).get("bbox", [])]
    analysis = settings.get("analysis", {})
    expected_radius = float(analysis.get("coverage_radius_m", 500))
    expected_dedup = float(analysis.get("deduplication_radius_m", 20))

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database(), PostGIS_Full_Version()")
                db_name, postgis_version = cur.fetchone()
                if not check("PostGIS database", db_name == "vladivostok", f"database={db_name}; {postgis_version}"):
                    failures.append("Wrong database name")

                cur.execute("""
                    SELECT layer, COUNT(*) FROM osm_features_raw
                    GROUP BY layer ORDER BY layer
                """)
                raw_counts = dict(cur.fetchall())
                raw_layers_ok = all(raw_counts.get(layer, 0) > 0 for layer in LAYERS)
                if not check("five raw layers in PostGIS", raw_layers_ok, str(raw_counts)):
                    failures.append("One or more raw PostGIS layers are empty")

                cur.execute("""
                    SELECT layer, COUNT(*) FROM osm_features
                    GROUP BY layer ORDER BY layer
                """)
                clean_counts = dict(cur.fetchall())
                print(f"[INFO] Cleaned layers: {clean_counts}")
                missing_clean = [layer for layer in LAYERS if clean_counts.get(layer, 0) == 0]
                if missing_clean:
                    if not check("five non-empty cleaned layers", False, ", ".join(missing_clean)):
                        failures.append("One or more cleaned thematic layers are empty")
                else:
                    check("five non-empty cleaned layers", True, str(clean_counts))

                cur.execute("""
                    SELECT COUNT(*) FROM (
                        SELECT layer, osm_type, osm_id
                        FROM osm_features
                        GROUP BY layer, osm_type, osm_id
                        HAVING COUNT(*) > 1
                    ) d
                """)
                duplicate_count = cur.fetchone()[0]
                if not check("no duplicate clean OSM identities", duplicate_count == 0, f"duplicates={duplicate_count}"):
                    failures.append("Duplicate OSM identities remain")

                cur.execute("""
                    SELECT COUNT(*) FROM osm_features
                    WHERE name IS NULL OR btrim(name) = ''
                       OR ST_SRID(geom) <> 4326
                       OR ST_SRID(point_utm) <> 32652
                """)
                invalid_clean = cur.fetchone()[0]
                if not check("clean features have names and correct SRIDs", invalid_clean == 0, f"invalid={invalid_clean}"):
                    failures.append("Invalid cleaned rows")

                cur.execute("""
                    SELECT COUNT(*) FROM osm_features
                    WHERE NOT ST_Covers(
                        ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), 32652),
                        point_utm
                    )
                """, (west, south, east, north))
                outside_clean = cur.fetchone()[0]
                if not check("clean features inside configured study frame", outside_clean == 0, f"outside={outside_clean}"):
                    failures.append("Cleaned features outside study boundary")

                cur.execute("SELECT COUNT(*) FROM osm_near_duplicate_audit WHERE distance_m > %s", (expected_dedup,))
                invalid_audit_distances = cur.fetchone()[0]
                if not check("near-duplicate audit distances within configured radius", invalid_audit_distances == 0, f"over_limit={invalid_audit_distances}"):
                    failures.append("Near-duplicate audit contains distances over the configured threshold")

                cur.execute("""
                    SELECT COUNT(*) FROM (
                        SELECT a.id
                        FROM osm_features a
                        JOIN osm_features b
                          ON a.id < b.id
                         AND a.layer = b.layer
                         AND lower(regexp_replace(btrim(a.name), '[[:space:]]+', ' ', 'g')) =
                             lower(regexp_replace(btrim(b.name), '[[:space:]]+', ' ', 'g'))
                         AND COALESCE(a.tags ->> 'building', a.tags ->> 'shop',
                                      a.tags ->> 'amenity', a.tags ->> 'highway', '') =
                             COALESCE(b.tags ->> 'building', b.tags ->> 'shop',
                                      b.tags ->> 'amenity', b.tags ->> 'highway', '')
                         AND ST_DWithin(a.point_utm, b.point_utm, %s)
                        LIMIT 1
                    ) close_pairs
                """, (expected_dedup,))
                remaining_close_pairs = cur.fetchone()[0]
                if not check("no same-name/same-category clean objects within 20 m", remaining_close_pairs == 0,
                             f"remaining_pairs={remaining_close_pairs}"):
                    failures.append("Near duplicates remain within the configured radius")

                cur.execute("""
                    SELECT COUNT(*) FROM information_schema.columns
                    WHERE table_schema='public' AND table_name='osm_features_raw'
                      AND column_name='tags' AND udt_name='jsonb'
                """)
                raw_tags_jsonb = cur.fetchone()[0] == 1
                if not check("raw tags stored as JSONB", raw_tags_jsonb):
                    failures.append("Raw OSM tags are not stored as JSONB")

                cur.execute("""
                    SELECT COUNT(*) FROM information_schema.views
                    WHERE table_schema='public'
                      AND table_name IN ('nearest','coverage','grid_density','gaps')
                """)
                view_count = cur.fetchone()[0]
                if not check("four required analytics views", view_count == 4, f"found={view_count}/4"):
                    failures.append("Required analytics views missing")

                cur.execute("""
                    SELECT COUNT(*) FROM pg_indexes
                    WHERE schemaname='public' AND tablename='osm_features'
                      AND indexdef ILIKE '%USING gist%'
                """)
                gist_count = cur.fetchone()[0]
                if not check("spatial GiST index", gist_count > 0, f"GiST indexes={gist_count}"):
                    failures.append("No spatial GiST index on cleaned table")

                cur.execute("SELECT COUNT(*) FROM v_gaps")
                gap_count = cur.fetchone()[0]
                if not check("gap cells limited to 20", 0 <= gap_count <= 20, f"selected={gap_count}"):
                    failures.append("Gap view exceeds 20 cells")

                cur.execute("""
                    SELECT COUNT(DISTINCT target_layer),
                           COUNT(DISTINCT coverage_radius_m),
                           MIN(coverage_radius_m), MAX(coverage_radius_m)
                    FROM v_coverage
                """)
                coverage_count, radius_count, radius_min, radius_max = cur.fetchone()
                coverage_ok = (
                    coverage_count == 4
                    and radius_count == 1
                    and radius_min is not None
                    and abs(float(radius_min) - expected_radius) < 0.001
                    and abs(float(radius_max) - expected_radius) < 0.001
                )
                if not check("coverage for four categories at 500 m", coverage_ok,
                             f"categories={coverage_count}; radius={radius_min}..{radius_max} m"):
                    failures.append("Coverage does not match the 500 m requirement")

                cur.execute("""
                    SELECT (SELECT COUNT(*) FROM osm_features WHERE layer='buildings') * 4,
                           (SELECT COUNT(*) FROM v_nearest)
                """)
                expected_nearest_rows, actual_nearest_rows = cur.fetchone()
                nearest_ok = expected_nearest_rows == actual_nearest_rows
                if not check("nearest rows for every house and service category", nearest_ok,
                             f"expected={expected_nearest_rows}; actual={actual_nearest_rows}"):
                    failures.append("Nearest view is incomplete")

                cur.execute("""
                    SELECT COUNT(*) FROM analysis_grid_500m
                    WHERE ABS(ST_Area(geom_utm) - 250000.0) > 0.01
                """)
                invalid_grid_cells = cur.fetchone()[0]
                if not check("500 x 500 m grid cells", invalid_grid_cells == 0,
                             f"wrong_area_cells={invalid_grid_cells}"):
                    failures.append("Grid includes cells that are not 500 x 500 metres")

    except Exception as exc:
        failures.append(f"Database verification failed: {exc}")
        print(f"[FAIL] Database verification — {exc}")

    print("\nVERIFICATION SUMMARY")
    print(f"Failures: {len(failures)}")
    print(f"Warnings: {len(warnings)}")
    for item in failures:
        print(f"  FAIL: {item}")
    for item in warnings:
        print(f"  WARN: {item}")

    if failures:
        raise SystemExit(1)

    if warnings:
        print("Technical checks passed, but complete the warnings before submission.")
    else:
        print("All automated checks passed. Manual checks were also marked complete.")


if __name__ == "__main__":
    main()
