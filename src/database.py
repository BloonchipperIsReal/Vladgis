
import os
import psycopg2


def get_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        database=os.getenv("DB_NAME", "vladgis"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD", "postgres")
    )


def create_tables():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE EXTENSION IF NOT EXISTS postgis;

                CREATE TABLE IF NOT EXISTS osm_features (
                    id BIGSERIAL PRIMARY KEY,
                    layer TEXT NOT NULL,
                    osm_type TEXT,
                    osm_id BIGINT,
                    name TEXT,
                    tags JSONB,
                    geom GEOMETRY(Geometry, 4326)
                );

                CREATE INDEX IF NOT EXISTS
                osm_features_geom_idx
                ON osm_features USING GIST (geom);
            """)
        conn.commit()
