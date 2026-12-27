-- Analytical views for DE-15. All distance calculations use EPSG:32652 (metres).
-- The study boundary is the configured Vladivostok/Russky Island bbox.

DROP VIEW IF EXISTS v_gaps CASCADE;
DROP VIEW IF EXISTS v_service_gaps CASCADE;
DROP VIEW IF EXISTS v_grid_density CASCADE;
DROP VIEW IF EXISTS v_grid_coverage CASCADE;
DROP VIEW IF EXISTS v_grid_statistics CASCADE;
DROP VIEW IF EXISTS v_grid_500m CASCADE;
DROP VIEW IF EXISTS v_coverage_summary CASCADE;
DROP VIEW IF EXISTS v_coverage CASCADE;
DROP VIEW IF EXISTS v_nearest CASCADE;
DROP VIEW IF EXISTS v_nearest_objects CASCADE;
DROP VIEW IF EXISTS v_building_types CASCADE;
DROP VIEW IF EXISTS nearest CASCADE;
DROP VIEW IF EXISTS coverage CASCADE;
DROP VIEW IF EXISTS grid_density CASCADE;
DROP VIEW IF EXISTS gaps CASCADE;
DROP VIEW IF EXISTS v_layer_statistics CASCADE;

CREATE TABLE IF NOT EXISTS analysis_grid_500m (
    grid_id  TEXT PRIMARY KEY,
    grid_i   INTEGER NOT NULL,
    grid_j   INTEGER NOT NULL,
    geom_utm geometry(Polygon, 32652) NOT NULL
);

TRUNCATE TABLE analysis_grid_500m;

INSERT INTO analysis_grid_500m (grid_id, grid_i, grid_j, geom_utm)
SELECT
    format('%s:%s', sq.i, sq.j),
    sq.i,
    sq.j,
    sq.geom::geometry(Polygon, 32652)
FROM ST_SquareGrid(
    __GRID_SIZE_M__,
    ST_Transform(ST_MakeEnvelope(__WEST__, __SOUTH__, __EAST__, __NORTH__, 4326), 32652)
) AS sq
WHERE ST_Intersects(
    sq.geom,
    ST_Transform(ST_MakeEnvelope(__WEST__, __SOUTH__, __EAST__, __NORTH__, 4326), 32652)
);

CREATE INDEX IF NOT EXISTS idx_analysis_grid_500m_geom_gist
    ON analysis_grid_500m USING GIST (geom_utm);
ANALYZE analysis_grid_500m;
ANALYZE osm_features;

-- Counts for the raw source table and the cleaned analytical table.
CREATE OR REPLACE VIEW v_layer_statistics AS
SELECT
    layers.layer,
    COALESCE(raw.raw_count, 0) AS raw_count,
    COALESCE(clean.clean_count, 0) AS clean_count,
    COALESCE(clean.named_count, 0) AS named_count
FROM (
    SELECT layer FROM osm_features_raw
    UNION
    SELECT layer FROM osm_features
) AS layers
LEFT JOIN (
    SELECT layer, COUNT(*) AS raw_count
    FROM osm_features_raw GROUP BY layer
) AS raw USING (layer)
LEFT JOIN (
    SELECT layer, COUNT(*) AS clean_count,
           COUNT(*) FILTER (WHERE name IS NOT NULL AND btrim(name) <> '') AS named_count
    FROM osm_features GROUP BY layer
) AS clean USING (layer);

CREATE OR REPLACE VIEW v_building_types AS
SELECT COALESCE(tags ->> 'building', 'unknown') AS building_type,
       COUNT(*) AS feature_count
FROM osm_features
WHERE layer = 'buildings'
GROUP BY COALESCE(tags ->> 'building', 'unknown');

-- For every cleaned residential building, find the nearest object in each of
-- the four service categories. The GiST KNN operator <-> returns planar metres.
CREATE OR REPLACE VIEW v_nearest_objects AS
SELECT
    b.id AS building_feature_id,
    b.osm_type AS building_osm_type,
    b.osm_id AS building_osm_id,
    b.name AS building_name,
    ST_X(b.geom) AS building_lon,
    ST_Y(b.geom) AS building_lat,
    targets.target_layer,
    targets.coverage_radius_m,
    nearest.id AS nearest_feature_id,
    nearest.osm_type AS nearest_osm_type,
    nearest.osm_id AS nearest_osm_id,
    nearest.name AS nearest_name,
    nearest.lon AS nearest_lon,
    nearest.lat AS nearest_lat,
    nearest.distance_m
FROM osm_features AS b
CROSS JOIN (VALUES
    ('bus_stops'::TEXT, __COVERAGE_RADIUS_M__::DOUBLE PRECISION),
    ('pharmacies'::TEXT, __COVERAGE_RADIUS_M__::DOUBLE PRECISION),
    ('schools'::TEXT, __COVERAGE_RADIUS_M__::DOUBLE PRECISION),
    ('shops'::TEXT, __COVERAGE_RADIUS_M__::DOUBLE PRECISION)
) AS targets(target_layer, coverage_radius_m)
LEFT JOIN LATERAL (
    SELECT
        f.id,
        f.osm_type,
        f.osm_id,
        f.name,
        ST_X(f.geom) AS lon,
        ST_Y(f.geom) AS lat,
        ST_Distance(f.point_utm, b.point_utm) AS distance_m
    FROM osm_features AS f
    WHERE f.layer = targets.target_layer
    ORDER BY f.point_utm <-> b.point_utm, f.id
    LIMIT 1
) AS nearest ON TRUE
WHERE b.layer = 'buildings';

CREATE OR REPLACE VIEW v_nearest AS
SELECT * FROM v_nearest_objects;
CREATE OR REPLACE VIEW nearest AS
SELECT * FROM v_nearest_objects;

CREATE OR REPLACE VIEW v_coverage AS
SELECT
    building_feature_id,
    building_osm_type,
    building_osm_id,
    building_name,
    building_lon,
    building_lat,
    target_layer,
    coverage_radius_m,
    nearest_feature_id,
    nearest_osm_type,
    nearest_osm_id,
    nearest_name,
    nearest_lon,
    nearest_lat,
    distance_m,
    (distance_m IS NOT NULL AND distance_m <= coverage_radius_m) AS is_covered
FROM v_nearest_objects;

CREATE OR REPLACE VIEW coverage AS
SELECT * FROM v_coverage;

CREATE OR REPLACE VIEW v_coverage_summary AS
SELECT
    target_layer,
    COUNT(*) AS buildings_total,
    COUNT(*) FILTER (WHERE is_covered) AS buildings_covered,
    COUNT(*) FILTER (WHERE NOT is_covered) AS buildings_uncovered,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE is_covered) / NULLIF(COUNT(*), 0),
        2
    ) AS coverage_percent,
    ROUND(AVG(distance_m)::NUMERIC, 1) AS average_nearest_distance_m,
    ROUND((percentile_cont(0.95) WITHIN GROUP (ORDER BY distance_m))::NUMERIC, 1)
        AS p95_nearest_distance_m
FROM v_coverage
GROUP BY target_layer;

-- Coverage by grid cell and service class.
CREATE OR REPLACE VIEW v_grid_coverage AS
SELECT
    g.grid_id,
    c.target_layer,
    c.coverage_radius_m,
    COUNT(*) AS buildings_total,
    COUNT(*) FILTER (WHERE c.is_covered) AS buildings_covered,
    COUNT(*) FILTER (WHERE NOT c.is_covered) AS buildings_uncovered,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE c.is_covered) / NULLIF(COUNT(*), 0),
        2
    ) AS coverage_percent,
    ROUND(AVG(c.distance_m)::NUMERIC, 1) AS average_nearest_distance_m
FROM analysis_grid_500m AS g
JOIN osm_features AS b
  ON b.layer = 'buildings'
 AND g.geom_utm && b.point_utm
 AND ST_Contains(g.geom_utm, b.point_utm)
JOIN v_coverage AS c ON c.building_feature_id = b.id
GROUP BY g.grid_id, c.target_layer, c.coverage_radius_m;

-- House and service object counts for each 500 x 500 metre cell.
CREATE OR REPLACE VIEW v_grid_density AS
SELECT
    g.grid_id,
    g.grid_i,
    g.grid_j,
    ST_Transform(g.geom_utm, 4326) AS geom,
    COUNT(f.id) FILTER (WHERE f.layer = 'buildings') AS buildings_count,
    COUNT(f.id) FILTER (WHERE f.layer = 'bus_stops') AS bus_stops_count,
    COUNT(f.id) FILTER (WHERE f.layer = 'pharmacies') AS pharmacies_count,
    COUNT(f.id) FILTER (WHERE f.layer = 'schools') AS schools_count,
    COUNT(f.id) FILTER (WHERE f.layer = 'shops') AS shops_count
FROM analysis_grid_500m g
LEFT JOIN osm_features f
  ON g.geom_utm && f.point_utm
 AND ST_Contains(g.geom_utm, f.point_utm)
GROUP BY g.grid_id, g.grid_i, g.grid_j, g.geom_utm;

-- Compatibility names used in earlier project drafts.
CREATE OR REPLACE VIEW v_grid_statistics AS SELECT * FROM v_grid_density;
CREATE OR REPLACE VIEW grid_density AS SELECT * FROM v_grid_density;
CREATE OR REPLACE VIEW v_grid_500m AS SELECT * FROM v_grid_density;

-- Up to 20 populated grid cells where coverage of stops or pharmacies is poor.
-- The score combines mean nearest distances (metres) with the number of homes.
CREATE OR REPLACE VIEW v_gaps AS
WITH cell_metrics AS (
    SELECT
        d.grid_id,
        d.grid_i,
        d.grid_j,
        d.geom,
        d.buildings_count,
        d.bus_stops_count,
        d.pharmacies_count,
        MAX(gc.coverage_percent) FILTER (WHERE gc.target_layer = 'bus_stops') AS bus_coverage_percent,
        MAX(gc.average_nearest_distance_m) FILTER (WHERE gc.target_layer = 'bus_stops') AS bus_average_distance_m,
        MAX(gc.coverage_percent) FILTER (WHERE gc.target_layer = 'pharmacies') AS pharmacy_coverage_percent,
        MAX(gc.average_nearest_distance_m) FILTER (WHERE gc.target_layer = 'pharmacies') AS pharmacy_average_distance_m
    FROM v_grid_density d
    LEFT JOIN v_grid_coverage gc ON gc.grid_id = d.grid_id
    WHERE d.buildings_count > 0
    GROUP BY d.grid_id, d.grid_i, d.grid_j, d.geom,
             d.buildings_count, d.bus_stops_count, d.pharmacies_count
), gap_candidates AS (
    SELECT m.*
    FROM cell_metrics m
    WHERE COALESCE(m.bus_coverage_percent, 0) < __GAP_COVERAGE_THRESHOLD__
       OR COALESCE(m.bus_average_distance_m, 1000000.0) > __COVERAGE_RADIUS_M__
       OR COALESCE(m.pharmacy_coverage_percent, 0) < __GAP_COVERAGE_THRESHOLD__
       OR COALESCE(m.pharmacy_average_distance_m, 1000000.0) > __COVERAGE_RADIUS_M__
), dense_count AS (
    SELECT COUNT(*) AS cnt
    FROM gap_candidates
    WHERE buildings_count >= __MIN_BUILDINGS_PER_GAP_CELL__
), eligible AS (
    SELECT m.*
    FROM gap_candidates m
    CROSS JOIN dense_count dc
    WHERE (dc.cnt >= __GAPS_LIMIT__ AND m.buildings_count >= __MIN_BUILDINGS_PER_GAP_CELL__)
       OR (dc.cnt < __GAPS_LIMIT__)
), ranked AS (
    SELECT
        e.*,
        (COALESCE(e.bus_average_distance_m, 1000000.0)
         + COALESCE(e.pharmacy_average_distance_m, 1000000.0))
         * SQRT(GREATEST(e.buildings_count, 1)) AS gap_priority_score,
        ROW_NUMBER() OVER (
            ORDER BY
                (COALESCE(e.bus_average_distance_m, 1000000.0)
                 + COALESCE(e.pharmacy_average_distance_m, 1000000.0))
                 * SQRT(GREATEST(e.buildings_count, 1)) DESC,
                e.buildings_count DESC,
                e.grid_id
        ) AS gap_rank
    FROM eligible e
)
SELECT
    gap_rank,
    grid_id,
    geom,
    buildings_count AS buildings_in_cell,
    bus_coverage_percent,
    bus_average_distance_m,
    pharmacy_coverage_percent,
    pharmacy_average_distance_m,
    gap_priority_score,
    ARRAY_REMOVE(ARRAY[
        CASE WHEN COALESCE(bus_coverage_percent, 0) < __GAP_COVERAGE_THRESHOLD__
                   OR COALESCE(bus_average_distance_m, 1000000.0) > __COVERAGE_RADIUS_M__
             THEN 'bus_stops' END,
        CASE WHEN COALESCE(pharmacy_coverage_percent, 0) < __GAP_COVERAGE_THRESHOLD__
                   OR COALESCE(pharmacy_average_distance_m, 1000000.0) > __COVERAGE_RADIUS_M__
             THEN 'pharmacies' END
    ], NULL) AS gap_types
FROM ranked
WHERE gap_rank <= __GAPS_LIMIT__;

CREATE OR REPLACE VIEW v_service_gaps AS SELECT * FROM v_gaps;
CREATE OR REPLACE VIEW gaps AS SELECT * FROM v_gaps;
