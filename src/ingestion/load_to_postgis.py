"""Import GeoJSON into a raw PostGIS table and build a cleaned point layer."""

from __future__ import annotations

import ast
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from shapely import make_valid
from shapely.errors import ShapelyError
from shapely.geometry import shape
from psycopg2.extras import Json, execute_values
import yaml

from src.database import BASE_DIR, create_tables, get_connection

RAW_DIR = BASE_DIR / "raw"
SETTINGS_FILE = BASE_DIR / "config" / "settings.yaml"
FILES = {
    "bus_stops": "bus_stops.geojson",
    "pharmacies": "pharmacies.geojson",
    "schools": "schools.geojson",
    "shops": "shops.geojson",
    "buildings": "buildings.geojson",
}
INTERNAL_PROPERTIES = {
    "id", "osm_id", "osm_type", "type", "geometry", "timestamp",
    "version", "changeset", "uid", "user", "user_id", "visible", "tags",
}


def load_settings():
    with SETTINGS_FILE.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}
    source = settings.get("source", {})
    bbox = source.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise ValueError("source.bbox must be [west, south, east, north]")
    west, south, east, north = map(float, bbox)
    if not (west < east and south < north):
        raise ValueError(f"Invalid study bbox: {bbox}")
    radius = float(settings.get("analysis", {}).get("deduplication_radius_m", 20))
    return (west, south, east, north), radius


def parse_osm_identity(feature, properties):
    raw_id = properties.get("osm_id", properties.get("id", feature.get("id")))
    raw_type = properties.get("osm_type")
    property_type = properties.get("type")

    if raw_type is None and isinstance(property_type, str):
        if property_type.lower() in {"node", "way", "relation"}:
            raw_type = property_type.lower()

    if isinstance(raw_id, str):
        match = re.fullmatch(r"\s*(node|way|relation)/?(\d+)\s*", raw_id, re.I)
        if match:
            raw_type = raw_type or match.group(1).lower()
            raw_id = match.group(2)
        else:
            match = re.fullmatch(r"\s*([nwr])(\d+)\s*", raw_id, re.I)
            if match:
                raw_type = raw_type or {
                    "n": "node", "w": "way", "r": "relation"
                }[match.group(1).lower()]
                raw_id = match.group(2)

    if raw_id is None:
        raise ValueError("Feature has no OSM id property")

    osm_id = int(raw_id)
    if raw_type is None:
        geom_type = (feature.get("geometry") or {}).get("type", "")
        raw_type = "node" if geom_type in {"Point", "MultiPoint"} else "way"

    raw_type = str(raw_type).lower()
    raw_type = {"n": "node", "w": "way", "r": "relation"}.get(raw_type, raw_type)
    if raw_type not in {"node", "way", "relation"}:
        raise ValueError(f"Unsupported OSM type: {raw_type}")
    return raw_type, osm_id


def parse_tags(properties):
    tags = properties.get("tags")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except json.JSONDecodeError:
            try:
                parsed = ast.literal_eval(tags)
                tags = parsed if isinstance(parsed, dict) else {}
            except (ValueError, SyntaxError):
                tags = {}
    if isinstance(tags, dict):
        return tags
    return {
        key: value for key, value in properties.items()
        if key not in INTERNAL_PROPERTIES and value is not None
    }


def read_feature_collection(path: Path):
    with path.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise ValueError(f"{path} is not a GeoJSON FeatureCollection")
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError(f"{path} contains no features")
    return features


def load_raw_layer(layer: str, filename: str):
    path = RAW_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Missing raw layer: {path}")

    features = read_feature_collection(path)
    inserted = 0
    errors = 0

    with get_connection() as conn:
        with conn.cursor() as cur:
            # Replace only this source layer so deleted upstream features do not
            # remain forever in the raw table. Other layers are untouched.
            cur.execute("DELETE FROM osm_features_raw WHERE layer = %s", (layer,))
            for feature in features:
                try:
                    properties = feature.get("properties") or {}
                    osm_type, osm_id = parse_osm_identity(feature, properties)
                    geometry_json = feature.get("geometry")
                    if not geometry_json:
                        errors += 1
                        print(f"{layer}: feature {osm_id} has no geometry; skipped")
                        continue

                    geom = shape(geometry_json)
                    if geom.is_empty:
                        errors += 1
                        continue
                    if not geom.is_valid:
                        geom = make_valid(geom)
                    if geom.is_empty:
                        errors += 1
                        continue

                    tags = parse_tags(properties)
                    name = properties.get("name")
                    if name is None:
                        name = tags.get("name")
                    geom_json = json.dumps(geom.__geo_interface__, separators=(",", ":"))

                    cur.execute(
                        """
                        INSERT INTO osm_features_raw
                            (layer, osm_type, osm_id, name, tags, properties, geom, source_file)
                        VALUES (
                            %s, %s, %s, %s, %s, %s,
                            ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)), %s
                        )
                        ON CONFLICT (layer, osm_type, osm_id)
                        DO UPDATE SET
                            name = EXCLUDED.name,
                            tags = EXCLUDED.tags,
                            properties = EXCLUDED.properties,
                            geom = EXCLUDED.geom,
                            source_file = EXCLUDED.source_file,
                            imported_at = now();
                        """,
                        (
                            layer, osm_type, osm_id, name, Json(tags), Json(properties),
                            geom_json, filename,
                        ),
                    )
                    inserted += 1
                except (KeyError, TypeError, ValueError, ShapelyError) as error:
                    errors += 1
                    print(f"{layer}: invalid feature {feature.get('id')}: {error}")
        conn.commit()

    print(
        f"RAW {layer}: {inserted:,} stored from {len(features):,} source features; "
        f"invalid/skipped={errors:,}"
    )
    if inserted == 0:
        raise RuntimeError(f"No valid raw objects imported for {layer}")


def rebuild_clean_layer(bbox):
    """Apply name/boundary cleanup and represent polygonal objects by a point."""
    west, south, east, north = bbox
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE osm_features RESTART IDENTITY;")
            cur.execute("TRUNCATE osm_cleaning_audit RESTART IDENTITY;")
            cur.execute("TRUNCATE osm_near_duplicate_audit RESTART IDENTITY;")

            cur.execute(
                """
                WITH bounds AS (
                    SELECT ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), 32652) AS geom_utm
                ), projected_raw AS MATERIALIZED (
                    SELECT r.*, ST_Transform(r.geom, 32652) AS projected_geom
                    FROM osm_features_raw r
                ), raw_points AS MATERIALIZED (
                    SELECT
                        r.id AS raw_feature_id,
                        r.layer, r.osm_type, r.osm_id, r.name, r.tags,
                        NULLIF(BTRIM(COALESCE(NULLIF(BTRIM(r.name), ''), r.tags ->> 'name')), '') AS clean_name,
                        CASE
                            WHEN GeometryType(r.projected_geom) IN ('POLYGON', 'MULTIPOLYGON')
                             AND NOT ST_Covers(r.projected_geom, ST_Centroid(r.projected_geom))
                            THEN ST_PointOnSurface(r.projected_geom)
                            ELSE ST_Centroid(r.projected_geom)
                        END AS point_utm
                    FROM projected_raw r
                )
                INSERT INTO osm_cleaning_audit
                    (raw_feature_id, layer, osm_type, osm_id, name, reason)
                SELECT
                    p.raw_feature_id, p.layer, p.osm_type, p.osm_id, p.clean_name,
                    'empty_name'
                FROM raw_points p
                WHERE p.clean_name IS NULL
                UNION ALL
                SELECT
                    p.raw_feature_id, p.layer, p.osm_type, p.osm_id, p.clean_name,
                    'outside_study_area'
                FROM raw_points p
                CROSS JOIN bounds b
                WHERE NOT ST_Covers(b.geom_utm, p.point_utm);
                """,
                (west, south, east, north),
            )

            cur.execute(
                """
                WITH bounds AS (
                    SELECT ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), 32652) AS geom_utm
                ), projected_raw AS MATERIALIZED (
                    SELECT r.*, ST_Transform(r.geom, 32652) AS projected_geom
                    FROM osm_features_raw r
                ), raw_points AS MATERIALIZED (
                    SELECT
                        r.id AS raw_feature_id,
                        r.layer, r.osm_type, r.osm_id, r.tags,
                        NULLIF(BTRIM(COALESCE(NULLIF(BTRIM(r.name), ''), r.tags ->> 'name')), '') AS clean_name,
                        CASE
                            WHEN GeometryType(r.projected_geom) IN ('POLYGON', 'MULTIPOLYGON')
                             AND NOT ST_Covers(r.projected_geom, ST_Centroid(r.projected_geom))
                            THEN ST_PointOnSurface(r.projected_geom)
                            ELSE ST_Centroid(r.projected_geom)
                        END AS point_utm
                    FROM projected_raw r
                )
                INSERT INTO osm_features
                    (raw_feature_id, layer, osm_type, osm_id, name, tags, geom, point_utm)
                SELECT
                    p.raw_feature_id, p.layer, p.osm_type, p.osm_id, p.clean_name, p.tags,
                    ST_Transform(p.point_utm, 4326)::geometry(Point, 4326),
                    p.point_utm::geometry(Point, 32652)
                FROM raw_points p
                CROSS JOIN bounds b
                WHERE p.clean_name IS NOT NULL
                  AND ST_Covers(b.geom_utm, p.point_utm)
                ON CONFLICT (layer, osm_type, osm_id) DO UPDATE SET
                    raw_feature_id = EXCLUDED.raw_feature_id,
                    name = EXCLUDED.name,
                    tags = EXCLUDED.tags,
                    geom = EXCLUDED.geom,
                    point_utm = EXCLUDED.point_utm,
                    cleaned_at = now();
                """,
                (west, south, east, north),
            )

            cur.execute("""
                SELECT reason, layer, COUNT(*)
                FROM osm_cleaning_audit
                GROUP BY reason, layer
                ORDER BY reason, layer;
            """)
            excluded = cur.fetchall()
            cur.execute("SELECT layer, COUNT(*) FROM osm_features GROUP BY layer ORDER BY layer")
            included = cur.fetchall()
        conn.commit()

    print("Clean layer built. Included objects by layer:")
    for layer, count in included:
        print(f"  {layer}: {count:,}")
    print("Excluded objects by reason and layer:")
    for reason, layer, count in excluded:
        print(f"  {reason} / {layer}: {count:,}")


def remove_near_duplicates(radius_m: float):
    """Greedy spatial deduplication: no retained same-name peer is within radius.

    Objects are processed in stable ID order. Only same layer, normalized name,
    and primary OSM category are compared. Each removed object is no farther
    than radius_m from the retained representative recorded in the audit table.
    """
    bucket_size = float(radius_m)
    if bucket_size <= 0:
        raise ValueError("Deduplication radius must be positive")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, layer, osm_type, osm_id, name, tags,
                       ST_X(point_utm), ST_Y(point_utm)
                FROM osm_features
                ORDER BY layer, lower(regexp_replace(btrim(name), '\\s+', ' ', 'g')), id;
            """)
            rows = cur.fetchall()

            # Spatial hash keeps comparisons local: only 3x3 adjacent buckets
            # need to be checked for a 20 m threshold.
            kept_buckets = defaultdict(lambda: defaultdict(list))
            duplicates = []
            radius_sq = bucket_size * bucket_size

            for feature_id, layer, osm_type, osm_id, name, tags, x, y in rows:
                name_key = re.sub(r"\s+", " ", (name or "").strip()).casefold()
                category_key = (
                    (tags or {}).get("building")
                    or (tags or {}).get("shop")
                    or (tags or {}).get("amenity")
                    or (tags or {}).get("highway")
                    or ""
                )
                group_key = (layer, name_key, str(category_key).casefold())
                cell_x = math.floor(float(x) / bucket_size)
                cell_y = math.floor(float(y) / bucket_size)

                close_matches = []
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for kept in kept_buckets[group_key].get((cell_x + dx, cell_y + dy), []):
                            dist_sq = (float(x) - kept["x"]) ** 2 + (float(y) - kept["y"]) ** 2
                            if dist_sq <= radius_sq:
                                close_matches.append((dist_sq, kept["id"], kept))

                if close_matches:
                    dist_sq, _keep_id, kept = min(close_matches, key=lambda item: (item[0], item[1]))
                    duplicates.append((
                        feature_id, kept["id"], layer, osm_type, osm_id,
                        kept["osm_type"], kept["osm_id"], name, kept["name"],
                        math.sqrt(dist_sq),
                    ))
                else:
                    kept_buckets[group_key][(cell_x, cell_y)].append({
                        "id": feature_id,
                        "osm_type": osm_type,
                        "osm_id": osm_id,
                        "name": name,
                        "x": float(x),
                        "y": float(y),
                    })

            if duplicates:
                execute_values(
                    cur,
                    """
                    INSERT INTO osm_near_duplicate_audit
                        (removed_feature_id, kept_feature_id, layer,
                         removed_osm_type, removed_osm_id, kept_osm_type,
                         kept_osm_id, removed_name, kept_name, distance_m)
                    VALUES %s
                    """,
                    duplicates,
                    page_size=1000,
                )
                remove_ids = [row[0] for row in duplicates]
                cur.execute("DELETE FROM osm_features WHERE id = ANY(%s)", (remove_ids,))

            cur.execute("ANALYZE osm_features")
        conn.commit()

    print(
        f"20 m deduplication: removed {len(duplicates):,} close duplicate features; "
        "audit saved in osm_near_duplicate_audit."
    )


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    bbox, dedup_radius = load_settings()
    missing = [filename for filename in FILES.values() if not (RAW_DIR / filename).is_file()]
    if missing:
        raise FileNotFoundError("Missing GeoJSON files in raw/: " + ", ".join(missing))

    create_tables()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT PostGIS_Full_Version()")
            print(cur.fetchone()[0])

    for layer, filename in FILES.items():
        load_raw_layer(layer, filename)

    rebuild_clean_layer(bbox)
    remove_near_duplicates(dedup_radius)
    print("Raw import and cleaning complete.")


if __name__ == "__main__":
    main()
