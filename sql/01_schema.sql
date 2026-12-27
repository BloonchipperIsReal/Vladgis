-- VladGis schema. Source/raw and cleaned data are stored separately.
CREATE EXTENSION IF NOT EXISTS postgis;

-- Remove old analytical views before the legacy-table migration.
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
DROP VIEW IF EXISTS v_layer_statistics CASCADE;
DROP VIEW IF EXISTS nearest CASCADE;
DROP VIEW IF EXISTS coverage CASCADE;
DROP VIEW IF EXISTS grid_density CASCADE;
DROP VIEW IF EXISTS gaps CASCADE;

-- Preserve the previous one-table implementation instead of silently
-- changing its geometry type or deleting its contents.
DO $$
BEGIN
    IF to_regclass('public.osm_features') IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'osm_features'
             AND column_name = 'raw_feature_id'
       ) THEN
        IF to_regclass('public.osm_features_legacy_backup') IS NULL THEN
            ALTER TABLE public.osm_features RENAME TO osm_features_legacy_backup;
        ELSE
            RAISE EXCEPTION 'Legacy table osm_features exists and osm_features_legacy_backup already exists. Back up and resolve manually.';
        END IF;
    END IF;

    IF to_regclass('public.osm_near_duplicate_audit') IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM information_schema.columns
           WHERE table_schema = 'public'
             AND table_name = 'osm_near_duplicate_audit'
             AND column_name = 'removed_osm_type'
       ) THEN
        IF to_regclass('public.osm_near_duplicate_audit_legacy_backup') IS NULL THEN
            ALTER TABLE public.osm_near_duplicate_audit
                RENAME TO osm_near_duplicate_audit_legacy_backup;
        ELSE
            RAISE EXCEPTION 'Legacy audit table exists and backup table already exists. Back up and resolve manually.';
        END IF;
    END IF;
END $$;

-- Raw import table: full source geometry and source properties are preserved.
CREATE TABLE IF NOT EXISTS osm_features_raw (
    id              BIGSERIAL PRIMARY KEY,
    layer           TEXT NOT NULL,
    osm_type        TEXT NOT NULL CHECK (osm_type IN ('node', 'way', 'relation')),
    osm_id          BIGINT NOT NULL,
    name            TEXT,
    tags            JSONB NOT NULL DEFAULT '{}'::jsonb,
    properties      JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom            geometry(Geometry, 4326) NOT NULL,
    source_file     TEXT NOT NULL,
    imported_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ux_osm_features_raw_identity UNIQUE (layer, osm_type, osm_id)
);

-- Cleaned analysis table. One representative Point per object is stored in
-- WGS84 and in UTM zone 52N (metres). Polygon centroids are used where they
-- lie inside the footprint; otherwise ST_PointOnSurface supplies an interior point.
CREATE TABLE IF NOT EXISTS osm_features (
    id              BIGSERIAL PRIMARY KEY,
    raw_feature_id  BIGINT NOT NULL REFERENCES osm_features_raw(id) ON DELETE CASCADE,
    layer           TEXT NOT NULL,
    osm_type        TEXT NOT NULL CHECK (osm_type IN ('node', 'way', 'relation')),
    osm_id          BIGINT NOT NULL,
    name            TEXT NOT NULL,
    tags            JSONB NOT NULL DEFAULT '{}'::jsonb,
    geom            geometry(Point, 4326) NOT NULL,
    point_utm       geometry(Point, 32652) NOT NULL,
    cleaned_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ux_osm_features_clean_identity UNIQUE (layer, osm_type, osm_id)
);

CREATE TABLE IF NOT EXISTS osm_cleaning_audit (
    id              BIGSERIAL PRIMARY KEY,
    raw_feature_id  BIGINT NOT NULL,
    layer           TEXT NOT NULL,
    osm_type        TEXT NOT NULL,
    osm_id          BIGINT NOT NULL,
    name            TEXT,
    reason          TEXT NOT NULL CHECK (reason IN ('empty_name', 'outside_study_area')),
    audited_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS osm_near_duplicate_audit (
    id                  BIGSERIAL PRIMARY KEY,
    removed_feature_id  BIGINT NOT NULL,
    kept_feature_id     BIGINT NOT NULL,
    layer               TEXT NOT NULL,
    removed_osm_type    TEXT NOT NULL,
    removed_osm_id      BIGINT NOT NULL,
    kept_osm_type       TEXT NOT NULL,
    kept_osm_id         BIGINT NOT NULL,
    removed_name        TEXT NOT NULL,
    kept_name           TEXT NOT NULL,
    distance_m          DOUBLE PRECISION NOT NULL,
    audited_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Identity and attribute indexes. Spatial GiST indexes are intentionally
-- created by capture_query_plans.py after it records the no-GiST plan.
CREATE INDEX IF NOT EXISTS idx_osm_features_raw_layer
    ON osm_features_raw (layer);
CREATE INDEX IF NOT EXISTS idx_osm_features_raw_geom_gist
    ON osm_features_raw USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_osm_clean_features_layer
    ON osm_features (layer);
CREATE INDEX IF NOT EXISTS idx_osm_clean_features_tags_gin
    ON osm_features USING GIN (tags);
CREATE INDEX IF NOT EXISTS idx_osm_cleaning_audit_reason
    ON osm_cleaning_audit (reason);
CREATE INDEX IF NOT EXISTS idx_osm_near_duplicate_audit_layer
    ON osm_near_duplicate_audit (layer);
