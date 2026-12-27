"""Quick verification of the raw/clean PostGIS layers and analytical results."""

from src.database import get_connection


def main():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), PostGIS_Full_Version()")
            db_name, postgis_version = cur.fetchone()
            print(f"Database: {db_name}; {postgis_version}")

            for table in ("osm_features_raw", "osm_features"):
                cur.execute(f"SELECT layer, COUNT(*) FROM {table} GROUP BY layer ORDER BY layer")
                print(f"{table}:")
                for layer, count in cur.fetchall():
                    print(f"  {layer}: {count:,}")

            cur.execute("""
                SELECT COUNT(*) FROM (
                    SELECT layer, osm_type, osm_id
                    FROM osm_features
                    GROUP BY layer, osm_type, osm_id
                    HAVING COUNT(*) > 1
                ) duplicates
            """)
            print(f"Duplicate clean identities: {cur.fetchone()[0]}")

            cur.execute("SELECT COUNT(*) FROM v_gaps")
            print(f"Selected gaps: {cur.fetchone()[0]} (maximum 20)")


if __name__ == "__main__":
    main()
