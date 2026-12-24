import json
from pathlib import Path

from psycopg2.extras import Json
from shapely.errors import ShapelyError
from shapely.geometry import shape

from src.database import get_connection, create_tables


BASE_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = BASE_DIR / "raw"

FILES = {
    "bus_stops": "bus_stops.geojson",
    "pharmacies": "pharmacies.geojson",
    "schools": "schools.geojson",
    "shops": "shops.geojson",
    "buildings": "buildings.geojson",
}

UNIQUE_INDEX = "idx_osm_features_layer_type_id"


def ensure_unique_index():
    """Оставляет одну запись на OSM-объект и включает защиту от дублей."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM osm_features a
                USING osm_features b
                WHERE a.layer = b.layer
                  AND a.osm_type = b.osm_type
                  AND a.osm_id = b.osm_id
                  AND a.ctid < b.ctid;
                """
            )
            cur.execute(
                f"""
                CREATE UNIQUE INDEX IF NOT EXISTS {UNIQUE_INDEX}
                ON osm_features (layer, osm_type, osm_id);
                """
            )
        conn.commit()


def build_tags(properties):
    """Собирает OSM-теги из GeoJSON properties в один словарь."""
    raw_tags = properties.get("tags")

    if isinstance(raw_tags, dict):
        tags = dict(raw_tags)
    elif isinstance(raw_tags, str) and raw_tags.strip():
        try:
            parsed = json.loads(raw_tags)
            tags = parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            tags = {}
    else:
        tags = {}

    # Pyrosm переносит часть стандартных OSM-тегов в отдельные столбцы.
    metadata_fields = {
        "id", "osm_type", "timestamp", "version", "changeset",
        "uid", "user", "tags",
    }
    for key, value in properties.items():
        if key not in metadata_fields and value is not None:
            tags[key] = value

    return tags


def load_file(layer, filename):
    path = RAW_DIR / filename

    if not path.exists():
        print(f"Файл не найден: {path}")
        return False

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"Не удалось прочитать {path}: {error}")
        return False

    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        print(f"Ожидался GeoJSON FeatureCollection: {path}")
        return False

    features = data.get("features")
    if not isinstance(features, list):
        print(f"В файле отсутствует массив features: {path}")
        return False

    inserted = 0
    skipped = 0
    errors = 0

    with get_connection() as conn:
        with conn.cursor() as cur:
            for feature in features:
                properties = feature.get("properties") or {}
                osm_type = properties.get("osm_type")
                osm_id = properties.get("id")
                geometry_data = feature.get("geometry")

                if not osm_type or osm_id is None or not geometry_data:
                    skipped += 1
                    continue

                try:
                    geom = shape(geometry_data)
                    if geom.is_empty:
                        skipped += 1
                        continue
                    if not geom.is_valid:
                        geom = geom.buffer(0)
                    if geom.is_empty:
                        skipped += 1
                        continue

                    tags = build_tags(properties)
                    name = properties.get("name") or tags.get("name")

                    cur.execute(
                        """
                        INSERT INTO osm_features
                            (layer, osm_type, osm_id, name, tags, geom)
                        VALUES (
                            %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_GeomFromText(%s), 4326)
                        )
                        ON CONFLICT (layer, osm_type, osm_id)
                        DO NOTHING;
                        """,
                        (
                            layer,
                            str(osm_type),
                            int(osm_id),
                            name,
                            Json(tags),
                            geom.wkt,
                        ),
                    )

                    if cur.rowcount == 1:
                        inserted += 1
                    else:
                        skipped += 1

                except (KeyError, TypeError, ValueError, ShapelyError) as error:
                    errors += 1
                    print(f"Ошибка геометрии/атрибутов OSM {osm_type}/{osm_id}: {error}")
                except Exception as error:
                    errors += 1
                    print(f"Ошибка записи OSM {osm_type}/{osm_id}: {error}")

        conn.commit()

    print(
        f"{layer}: добавлено {inserted}, "
        f"пропущено {skipped}, ошибок {errors}, "
        f"в GeoJSON-файле {len(features)}"
    )
    return errors == 0


def main():
    create_tables()
    ensure_unique_index()

    failed_layers = []
    for layer, filename in FILES.items():
        print(f"\nЗагрузка слоя: {layer}")
        if not load_file(layer, filename):
            failed_layers.append(layer)

    if failed_layers:
        print("\nЕсть слои с ошибками:", ", ".join(failed_layers))
        raise SystemExit(1)

    print("\nЗагрузка GeoJSON в PostGIS завершена.")


if __name__ == "__main__":
    main()
