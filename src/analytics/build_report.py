"""Generate a concise, data-driven 1–2 page project report and validation files."""

from __future__ import annotations

import csv
from pathlib import Path

import yaml

from src.database import BASE_DIR, get_connection

OUTPUT_DIR = BASE_DIR / "output"
REPORT = OUTPUT_DIR / "metrics_report.md"
MAP_FILE = OUTPUT_DIR / "map.html"
RAW_DIR = BASE_DIR / "raw"
EXPECTED_LAYERS = ["bus_stops", "pharmacies", "schools", "shops", "buildings"]
RAW_FILES = [f"{layer}.geojson" for layer in EXPECTED_LAYERS]
CATEGORIES = ["bus_stops", "pharmacies", "schools", "shops"]


def write_csv(path: Path, header, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def create_gap_csv():
    path = OUTPUT_DIR / "gaps_top20.csv"
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT gap_rank, grid_id, buildings_in_cell,
                       bus_coverage_percent, bus_average_distance_m,
                       pharmacy_coverage_percent, pharmacy_average_distance_m,
                       gap_priority_score,
                       array_to_string(gap_types, ', '),
                       ST_X(ST_Centroid(geom)), ST_Y(ST_Centroid(geom))
                FROM v_gaps
                ORDER BY gap_rank;
            """)
            rows = cur.fetchall()
    write_csv(
        path,
        [
            "rank", "grid_id", "buildings_count", "bus_coverage_percent",
            "bus_average_distance_m", "pharmacy_coverage_percent",
            "pharmacy_average_distance_m", "gap_priority_score", "gap_types", "centroid_lon", "centroid_lat",
        ],
        rows,
    )
    return rows


def create_manual_check_csv(force: bool = False):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / "manual_distance_check.csv"
    # Keep the same five sample buildings for the map and the final report.
    # Pipeline passes force=True once per full rebuild to sample current data.
    if path.is_file() and not force:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            existing_rows = list(csv.DictReader(stream))
        if len(existing_rows) == 5:
            return existing_rows
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                WITH sampled_buildings AS (
                    SELECT id, osm_type, osm_id, name, ST_X(geom) AS lon, ST_Y(geom) AS lat
                    FROM osm_features
                    WHERE layer = 'buildings'
                    ORDER BY random()
                    LIMIT 5
                )
                SELECT
                    b.osm_id, b.name, b.lon, b.lat,
                    MAX(n.nearest_name) FILTER (WHERE n.target_layer = 'bus_stops'),
                    MAX(n.nearest_osm_id) FILTER (WHERE n.target_layer = 'bus_stops'),
                    MAX(n.distance_m) FILTER (WHERE n.target_layer = 'bus_stops'),
                    MAX(n.nearest_lon) FILTER (WHERE n.target_layer = 'bus_stops'),
                    MAX(n.nearest_lat) FILTER (WHERE n.target_layer = 'bus_stops'),
                    MAX(n.nearest_name) FILTER (WHERE n.target_layer = 'pharmacies'),
                    MAX(n.nearest_osm_id) FILTER (WHERE n.target_layer = 'pharmacies'),
                    MAX(n.distance_m) FILTER (WHERE n.target_layer = 'pharmacies'),
                    MAX(n.nearest_lon) FILTER (WHERE n.target_layer = 'pharmacies'),
                    MAX(n.nearest_lat) FILTER (WHERE n.target_layer = 'pharmacies'),
                    MAX(n.nearest_name) FILTER (WHERE n.target_layer = 'schools'),
                    MAX(n.nearest_osm_id) FILTER (WHERE n.target_layer = 'schools'),
                    MAX(n.distance_m) FILTER (WHERE n.target_layer = 'schools'),
                    MAX(n.nearest_lon) FILTER (WHERE n.target_layer = 'schools'),
                    MAX(n.nearest_lat) FILTER (WHERE n.target_layer = 'schools'),
                    MAX(n.nearest_name) FILTER (WHERE n.target_layer = 'shops'),
                    MAX(n.nearest_osm_id) FILTER (WHERE n.target_layer = 'shops'),
                    MAX(n.distance_m) FILTER (WHERE n.target_layer = 'shops'),
                    MAX(n.nearest_lon) FILTER (WHERE n.target_layer = 'shops'),
                    MAX(n.nearest_lat) FILTER (WHERE n.target_layer = 'shops')
                FROM sampled_buildings b
                LEFT JOIN v_nearest n ON n.building_feature_id = b.id
                GROUP BY b.id, b.osm_type, b.osm_id, b.name, b.lon, b.lat
                ORDER BY b.osm_id;
            """)
            rows = cur.fetchall()

    header = ["building_osm_id", "building_name", "building_lon", "building_lat"]
    for category, label in [
        ("bus_stops", "bus_stop"),
        ("pharmacies", "pharmacy"),
        ("schools", "school"),
        ("shops", "shop"),
    ]:
        header.extend([
            f"{label}_name", f"{label}_osm_id", f"{label}_distance_m",
            f"{label}_lon", f"{label}_lat",
        ])
    header.append("manual_map_check")
    csv_rows = [tuple(row) + ("НЕ ПРОВЕРЕНО",) for row in rows]
    write_csv(path, header, csv_rows)
    return rows


def fmt(value, digits=1):
    return "—" if value is None else f"{float(value):,.{digits}f}"


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    settings_path = BASE_DIR / "config" / "settings.yaml"
    with settings_path.open("r", encoding="utf-8") as stream:
        settings = yaml.safe_load(stream) or {}
    analysis = settings.get("analysis", {})
    coverage_radius_m = float(analysis.get("coverage_radius_m", 500))
    grid_size_m = float(analysis.get("grid_size_m", 500))
    deduplication_radius_m = float(analysis.get("deduplication_radius_m", 20))
    minimum_buildings_per_gap_cell = int(analysis.get("minimum_buildings_per_gap_cell", 5))
    gaps_limit = int(analysis.get("gaps_limit", 20))
    gap_coverage_threshold = float(analysis.get("gap_coverage_threshold_percent", 80))

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT l.layer,
                       COALESCE(r.raw_count, 0),
                       COALESCE(c.clean_count, 0)
                FROM (SELECT unnest(%s::text[]) AS layer) l
                LEFT JOIN (SELECT layer, COUNT(*) AS raw_count FROM osm_features_raw GROUP BY layer) r USING (layer)
                LEFT JOIN (SELECT layer, COUNT(*) AS clean_count FROM osm_features GROUP BY layer) c USING (layer)
                ORDER BY l.layer;
            """, (EXPECTED_LAYERS,))
            layer_rows = cur.fetchall()

            cur.execute("""
                SELECT target_layer, buildings_total, buildings_covered,
                       buildings_uncovered, coverage_percent,
                       average_nearest_distance_m, p95_nearest_distance_m
                FROM v_coverage_summary
                ORDER BY target_layer;
            """)
            coverage_rows = cur.fetchall()

            cur.execute("SELECT COUNT(*) FROM analysis_grid_500m")
            grid_cells = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM v_gaps")
            gap_cells = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM osm_features_raw")
            raw_total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM osm_features")
            clean_total = cur.fetchone()[0]
            cur.execute("""
                SELECT reason, COUNT(*)
                FROM osm_cleaning_audit
                GROUP BY reason ORDER BY reason
            """)
            cleaning_rows = cur.fetchall()
            cur.execute("SELECT COUNT(*) FROM osm_near_duplicate_audit")
            near_duplicates = cur.fetchone()[0]
            cur.execute("""
                SELECT layer, COUNT(*) FROM osm_near_duplicate_audit
                GROUP BY layer ORDER BY layer
            """)
            duplicate_by_layer = cur.fetchall()

    gap_rows = create_gap_csv()
    samples = create_manual_check_csv()

    raw_present = [name for name in RAW_FILES if (RAW_DIR / name).is_file()]
    raw_size_mb = sum((RAW_DIR / name).stat().st_size for name in raw_present) / (1024 * 1024)
    map_size_mb = MAP_FILE.stat().st_size / (1024 * 1024) if MAP_FILE.is_file() else None
    plans_path = OUTPUT_DIR / "explain_before_after.txt"
    plans_text = plans_path.read_text(encoding="utf-8") if plans_path.is_file() else "План до/после не создан."

    lines = [
        "# VladGis — краткий отчёт по геоданным Владивостока",
        "",
        "**Источник данных:** OpenStreetMap. Атрибуция: **© Участники OpenStreetMap** — https://www.openstreetmap.org/copyright.",
        "**Метод:** расстояния по прямой, вычисленные в метрической проекции UTM 52N (EPSG:32652), единицы — метры.",
        "",
        "## 1. Полнота данных и очистка",
        "",
        f"Исходно импортировано **{raw_total:,}** объектов; после очистки осталось **{clean_total:,}**. В `raw/` присутствует **{len(raw_present)}/5** GeoJSON-файлов (суммарно {raw_size_mb:.2f} МБ).",
        "",
        "| Слой | В raw | После очистки | Близкие дубли удалены |",
        "|---|---:|---:|---:|",
    ]
    duplicate_counts = dict(duplicate_by_layer)
    for layer, raw_count, clean_count in layer_rows:
        lines.append(
            f"| {layer} | {raw_count:,} | {clean_count:,} | {duplicate_counts.get(layer, 0):,} |"
        )

    lines += [
        "",
        "Исключения по правилам очистки:",
        "",
        "| Причина | Объектов |",
        "|---|---:|",
    ]
    if cleaning_rows:
        for reason, count in cleaning_rows:
            label = "Пустое название" if reason == "empty_name" else "Вне исследуемой рамки"
            lines.append(f"| {label} | {count:,} |")
    else:
        lines.append("| Исключений по имени/рамке | 0 |")
    lines += [
        f"| Близкие дубли (одинаковый слой, имя и тип объекта; расстояние не более 20 м) | {near_duplicates:,} |",
        "",
        "Полные исходные геометрии и теги сохранены в `osm_features_raw` (JSONB). Очищенный слой `osm_features` содержит именованные объекты внутри заданной рамки; контуры жилых домов и школ представлены центроидом, а если он лежит вне контура — внутренней точкой `ST_PointOnSurface`. Удалённые близкие дубли записаны в `osm_near_duplicate_audit`, исключённые по названию/рамке — в `osm_cleaning_audit`.",
        "",
        "## 2. Доступность объектов",
        "",
        f"Порог по ТЗ — **{coverage_radius_m:g} м для всех четырёх категорий**. Процент показывает долю очищенных жилых зданий, у которых ближайший объект находится в этом радиусе.",
        "",
        "| Категория | Домов | В радиусе | Покрытие | Среднее, м | P95, м |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for layer, total, covered, _uncovered, percent, avg_m, p95_m in coverage_rows:
        lines.append(
            f"| {layer} | {total:,} | {covered:,} | {fmt(percent, 2)}% | {fmt(avg_m)} | {fmt(p95_m)} |"
        )

    lines += [
        "",
        f"Построено **{grid_cells:,}** ячеек размером {grid_size_m:g} × {grid_size_m:g} м. В `v_gaps` выбрано **{gap_cells:,}** наиболее проблемных населённых ячеек (не более {gaps_limit}): при наличии не менее {gaps_limit} ячеек с {minimum_buildings_per_gap_cell} и более домами анализ ограничен ими; иначе рассматриваются все ячейки с домами.",
        f"Детальная таблица выбранных проблемных зон (до {gaps_limit}) с координатами центров находится в `output/gaps_top20.csv`.",
        "",
        "## 3. Проверка расстояний и индексов",
        "",
        f"Сформировано **{len(samples):,}** случайных тестовых домов с ближайшими остановками, аптеками, школами и магазинами в `output/manual_distance_check.csv`. Значения рассчитаны SQL-запросом; статус ручной визуальной проверки изначально **НЕ ПРОВЕРЕНО** — его нужно заполнить после сверки точек на `map.html`.",
        "",
        f"Сравнение `EXPLAIN ANALYZE` до создания GiST и после него сохранено в `output/explain_before_after.txt`. Наличие индексного пути после создания подтверждается отдельным диагностическим планом; если обычный планировщик выбирает Seq Scan на небольшой таблице, это может быть дешевле, чем индексный доступ.",
        "",
        f"Размер итоговой интерактивной карты `map.html`: {map_size_mb:.2f} МБ." if map_size_mb is not None else "Итоговая карта ещё не построена.",
        "",
        "## 4. Ограничения",
        "",
        "- Дистанции измеряются по прямой, не по уличной сети; рельеф и сопки Владивостока могут увеличивать реальный пеший путь.",
        "- Границы анализа — заданная прямоугольная рамка исследования, а не юридическая административная граница муниципалитета.",
        "- OpenStreetMap является добровольно наполняемой базой: часть домов, остановок, аптек, школ и магазинов может отсутствовать или быть неполно размечена. Поэтому результаты характеризуют полноту имеющихся данных OSM, а не гарантированное наличие всех объектов на местности.",
        "- Близкие дубли определяются эвристически по слою, нормализованному имени, основному OSM-тегу и расстоянию до 20 м; журнал удалений доступен для аудита.",
        "",
        "**Атрибуция:** © Участники OpenStreetMap — https://www.openstreetmap.org/copyright.",
        "",
        "Подробный план запроса до/после индекса хранится отдельно: `output/explain_before_after.txt`.",
    ]

    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Report written: {REPORT}")
    print(f"Raw={raw_total:,}; clean={clean_total:,}; gaps={gap_cells}; grid={grid_cells:,}; map={map_size_mb}")
    print(f"Validation samples: {len(samples)}; manual check status: pending")


if __name__ == "__main__":
    main()
