"""Build and refresh analytical views using config/settings.yaml parameters."""

from pathlib import Path

import yaml

from src.database import BASE_DIR, get_connection


def main():
    settings_path = BASE_DIR / "config" / "settings.yaml"
    with settings_path.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}

    source = settings.get("source", {})
    analysis = settings.get("analysis", {})
    west, south, east, north = [float(v) for v in source.get("bbox", [])]
    replacements = {
        "__WEST__": west,
        "__SOUTH__": south,
        "__EAST__": east,
        "__NORTH__": north,
        "__GRID_SIZE_M__": float(analysis.get("grid_size_m", 500)),
        "__COVERAGE_RADIUS_M__": float(analysis.get("coverage_radius_m", 500)),
        "__MIN_BUILDINGS_PER_GAP_CELL__": int(analysis.get("minimum_buildings_per_gap_cell", 5)),
        "__GAPS_LIMIT__": int(analysis.get("gaps_limit", 20)),
        "__GAP_COVERAGE_THRESHOLD__": float(analysis.get("gap_coverage_threshold_percent", 80)),
    }
    sql_path = BASE_DIR / "sql" / "02_analytics.sql"
    sql_text = sql_path.read_text(encoding="utf-8")
    for token, value in replacements.items():
        sql_text = sql_text.replace(token, str(value))
    if "__" in sql_text:
        raise ValueError("Not all SQL configuration placeholders were replaced")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)
            cur.execute("SELECT COUNT(*) FROM v_nearest")
            nearest_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM v_coverage_summary")
            coverage_categories = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM v_grid_density")
            grid_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM v_gaps")
            gaps_count = cur.fetchone()[0]

    print(
        "Analytics ready: "
        f"nearest rows={nearest_count:,}; coverage categories={coverage_categories}; "
        f"grid cells={grid_count:,}; selected gap cells={gaps_count}."
    )


if __name__ == "__main__":
    main()
