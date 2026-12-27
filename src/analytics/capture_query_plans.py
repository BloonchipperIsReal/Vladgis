"""Save EXPLAIN ANALYZE plans before and after creating the spatial GiST index."""

from pathlib import Path

import yaml

from src.database import BASE_DIR, get_connection

OUTPUT = BASE_DIR / "output" / "explain_before_after.txt"
INDEXES = {
    "idx_osm_features_point_utm_gist": """
        CREATE INDEX idx_osm_features_point_utm_gist
        ON osm_features USING GIST (point_utm)
    """,
    "idx_osm_bus_stops_point_gist": """
        CREATE INDEX idx_osm_bus_stops_point_gist
        ON osm_features USING GIST (point_utm) WHERE layer = 'bus_stops'
    """,
    "idx_osm_pharmacies_point_gist": """
        CREATE INDEX idx_osm_pharmacies_point_gist
        ON osm_features USING GIST (point_utm) WHERE layer = 'pharmacies'
    """,
    "idx_osm_schools_point_gist": """
        CREATE INDEX idx_osm_schools_point_gist
        ON osm_features USING GIST (point_utm) WHERE layer = 'schools'
    """,
    "idx_osm_shops_point_gist": """
        CREATE INDEX idx_osm_shops_point_gist
        ON osm_features USING GIST (point_utm) WHERE layer = 'shops'
    """,
}

QUERY_TEMPLATE = """
EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT TEXT)
SELECT id, name,
       ST_Distance(
           point_utm,
           ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652)
       ) AS distance_m
FROM osm_features
WHERE layer = 'pharmacies'
  AND ST_DWithin(
      point_utm,
      ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652),
      __RADIUS_M__
  )
ORDER BY point_utm <->
    ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652)
LIMIT 10;
"""


def fetch_plan(cur, title, query):
    cur.execute(query)
    rows = [row[0] for row in cur.fetchall()]
    return [title, "=" * len(title), *rows, ""]


def main():
    settings_path = BASE_DIR / "config" / "settings.yaml"
    with settings_path.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}
    radius_m = float(settings.get("analysis", {}).get("coverage_radius_m", 500))
    query = QUERY_TEMPLATE.replace("__RADIUS_M__", str(radius_m))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    report_lines = [
        "VladGis — comparison of spatial query plans",
        "Query: nearest pharmacies within the configured radius of a fixed study point.",
        f"Distance units: metres in EPSG:32652. Radius: {radius_m:g} m.",
        "",
    ]

    with get_connection() as conn:
        with conn.cursor() as cur:
            # This captures the actual no-spatial-GiST baseline. Unique and
            # ordinary btree indexes remain available.
            for index_name in INDEXES:
                cur.execute(f"DROP INDEX IF EXISTS {index_name}")
            cur.execute("ANALYZE osm_features")
            report_lines.extend(fetch_plan(cur, "BEFORE: spatial GiST indexes absent", query))

            for create_sql in INDEXES.values():
                cur.execute(create_sql)
            cur.execute("ANALYZE osm_features")
            report_lines.extend(fetch_plan(cur, "AFTER: normal planner with GiST indexes", query))

            # Small datasets may legitimately favour a sequential scan. This
            # diagnostic plan proves the GiST index path exists and is usable.
            cur.execute("SET LOCAL enable_seqscan = off")
            report_lines.extend(fetch_plan(cur, "AFTER: GiST index path (sequential scan disabled for demonstration)", query))
            cur.execute("RESET enable_seqscan")

    OUTPUT.write_text("\n".join(report_lines), encoding="utf-8")
    print(f"Before/after query plans saved: {OUTPUT}")


if __name__ == "__main__":
    main()
