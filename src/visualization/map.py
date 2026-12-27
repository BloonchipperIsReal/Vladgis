"""Build a compact Folium HTML map with one toggle per thematic dataset."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import folium
from folium.features import GeoJsonTooltip

from src.database import BASE_DIR, get_connection

OUTPUT_DIR = BASE_DIR / "output"
MANUAL_CHECK_CSV = OUTPUT_DIR / "manual_distance_check.csv"
OUTPUT = OUTPUT_DIR / "map.html"
ROOT_MAP = BASE_DIR / "map.html"
BOUNDS = [[42.95, 131.70], [43.30, 132.20]]

LAYER_CONFIG = {
    "bus_stops": {"label": "Остановки", "color": "#2563eb", "radius": 3},
    "pharmacies": {"label": "Аптеки", "color": "#dc2626", "radius": 4},
    "schools": {"label": "Школы", "color": "#7c3aed", "radius": 4},
    "shops": {"label": "Продуктовые магазины", "color": "#d97706", "radius": 4},
    "buildings": {"label": "Жилые дома (центры)", "color": "#475569", "radius": 2},
}


def read_layer_feature_collection(layer):
    features = []
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT osm_type, osm_id, name, ST_AsGeoJSON(geom, 5, 0)
                FROM osm_features
                WHERE layer = %s
                ORDER BY id;
                """,
                (layer,),
            )
            for osm_type, osm_id, name, geometry_text in cur.fetchall():
                if not geometry_text:
                    continue
                features.append({
                    "type": "Feature",
                    "geometry": json.loads(geometry_text),
                    "properties": {
                        "name": name,
                        "osm_type": osm_type,
                        "osm_id": str(osm_id),
                    },
                })
    return {"type": "FeatureCollection", "features": features}


def read_gaps_feature_collection():
    features = []
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT gap_rank, grid_id, buildings_in_cell, gap_types,
                       bus_average_distance_m, pharmacy_average_distance_m,
                       ST_AsGeoJSON(geom, 5, 0)
                FROM v_gaps
                ORDER BY gap_rank;
            """)
            for rank, grid_id, buildings, gap_types, bus_m, pharmacy_m, geometry_text in cur.fetchall():
                if not geometry_text:
                    continue
                features.append({
                    "type": "Feature",
                    "geometry": json.loads(geometry_text),
                    "properties": {
                        "rank": rank,
                        "grid_id": grid_id,
                        "buildings": buildings,
                        "gap_types": ", ".join(gap_types or []),
                        "bus_distance_m": "—" if bus_m is None else round(float(bus_m), 1),
                        "pharmacy_distance_m": "—" if pharmacy_m is None else round(float(pharmacy_m), 1),
                    },
                })
    return {"type": "FeatureCollection", "features": features}



def read_manual_check_feature_collection():
    """Build up to 20 line features (5 houses × 4 service types) from the CSV."""
    features = []
    if not MANUAL_CHECK_CSV.is_file():
        return {"type": "FeatureCollection", "features": features}

    category_fields = {
        "bus_stops": ("bus_stop", "Остановка"),
        "pharmacies": ("pharmacy", "Аптека"),
        "schools": ("school", "Школа"),
        "shops": ("shop", "Магазин"),
    }
    with MANUAL_CHECK_CSV.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                building = [float(row["building_lon"]), float(row["building_lat"])]
            except (KeyError, TypeError, ValueError):
                continue
            for layer, (prefix, label) in category_fields.items():
                try:
                    target = [float(row[f"{prefix}_lon"]), float(row[f"{prefix}_lat"])]
                    distance = float(row[f"{prefix}_distance_m"])
                except (KeyError, TypeError, ValueError):
                    continue
                features.append({
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": [building, target]},
                    "properties": {
                        "building_osm_id": str(row.get("building_osm_id", "")),
                        "target_label": label,
                        "nearest_osm_id": str(row.get(f"{prefix}_osm_id", "")),
                        "distance_m": round(distance, 1),
                    },
                })
    return {"type": "FeatureCollection", "features": features}


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    map_object = folium.Map(
        location=[43.12, 131.90],
        zoom_start=11,
        tiles="OpenStreetMap",
        control_scale=True,
        prefer_canvas=True,
    )
    map_object.fit_bounds(BOUNDS)

    total_features = 0
    summary = []
    for layer, config in LAYER_CONFIG.items():
        collection = read_layer_feature_collection(layer)
        count = len(collection["features"])
        total_features += count
        summary.append((config["label"], count))
        if count == 0:
            print(f"{layer}: no cleaned features; empty toggle will remain visible")

        # One layer control entry per theme, not per feature. Empty themes are
        # represented by an empty FeatureGroup (GeoJsonTooltip needs features).
        if count:
            folium.GeoJson(
                collection,
                name=f"{config['label']} ({count:,})",
                marker=folium.CircleMarker(
                    radius=config["radius"],
                    color=config["color"],
                    weight=1,
                    fill=True,
                    fill_color=config["color"],
                    fill_opacity=0.8,
                ),
                tooltip=GeoJsonTooltip(
                    fields=["name", "osm_type", "osm_id"],
                    aliases=["Название:", "Тип OSM:", "OSM ID:"],
                    sticky=False,
                ),
                show=True,
                control=True,
            ).add_to(map_object)
        else:
            folium.FeatureGroup(name=f"{config['label']} (0)", show=True).add_to(map_object)

    gaps = read_gaps_feature_collection()
    gap_count = len(gaps["features"])
    if gap_count:
        folium.GeoJson(
            gaps,
            name=f"Проблемные зоны ({gap_count})",
            style_function=lambda _feature: {
                "color": "#b91c1c",
                "weight": 1,
                "fillColor": "#ef4444",
                "fillOpacity": 0.28,
            },
            tooltip=GeoJsonTooltip(
                fields=["rank", "grid_id", "buildings", "gap_types", "bus_distance_m", "pharmacy_distance_m"],
                aliases=["Ранг:", "Ячейка:", "Домов:", "Пробелы:", "До остановки, м:", "До аптеки, м:"],
                sticky=False,
            ),
            show=True,
            control=True,
        ).add_to(map_object)
    else:
        folium.FeatureGroup(name="Проблемные зоны (0)", show=True).add_to(map_object)

    manual_checks = read_manual_check_feature_collection()
    manual_count = len(manual_checks["features"])
    if MANUAL_CHECK_CSV.is_file() and manual_count:
        folium.GeoJson(
            manual_checks,
            name=f"Пять проверочных расстояний ({manual_count} линий)",
            style_function=lambda feature: {
                "color": {
                    "Остановка": "#0f766e",
                    "Аптека": "#be123c",
                    "Школа": "#6d28d9",
                    "Магазин": "#b45309",
                }.get(feature["properties"].get("target_label"), "#111827"),
                "weight": 3,
                "opacity": 0.9,
            },
            tooltip=GeoJsonTooltip(
                fields=["building_osm_id", "target_label", "nearest_osm_id", "distance_m"],
                aliases=["OSM ID дома:", "Ближайший объект:", "OSM ID объекта:", "Расстояние, м:"],
                sticky=False,
            ),
            show=False,
            control=True,
        ).add_to(map_object)
    elif MANUAL_CHECK_CSV.is_file():
        folium.FeatureGroup(name="Пять проверочных расстояний (0 линий)", show=False).add_to(map_object)

    folium.LayerControl(collapsed=False).add_to(map_object)
    map_object.get_root().html.add_child(folium.Element(
        '<div style="position:fixed;bottom:8px;left:8px;z-index:9999;'
        'background:rgba(255,255,255,.94);padding:5px 8px;font-size:11px;'
        'border:1px solid #aaa;border-radius:3px">'
        'Источник данных: <a href="https://www.openstreetmap.org/copyright">'
        '© Участники OpenStreetMap</a></div>'
    ))

    map_object.save(OUTPUT)
    shutil.copy2(OUTPUT, ROOT_MAP)
    size_mb = OUTPUT.stat().st_size / (1024 * 1024)

    print("Map layers:")
    for label, count in summary:
        print(f"  {label}: {count:,} features in one toggle")
    print(f"  Проблемные зоны: {gap_count}")
    print(f"  Проверочные расстояния: {manual_count} lines")
    print(f"Total cleaned features: {total_features:,}")
    print(f"Map saved: {OUTPUT} and {ROOT_MAP} ({size_mb:.2f} MB)")
    if size_mb > 10:
        print("WARNING: map exceeds 10 MB; consider reducing feature count or coordinate precision.")


if __name__ == "__main__":
    main()
