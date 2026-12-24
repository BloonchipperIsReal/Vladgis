import json
import folium

from src.database import get_connection


COLORS = {
    "bus_stops": "blue",
    "pharmacies": "red",
    "schools": "green",
    "shops": "orange",
    "buildings": "gray",
}


def create_map():
    map_vlad = folium.Map(
        location=[43.1155, 131.8855],
        zoom_start=12,
        tiles="OpenStreetMap"
    )

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    layer,
                    name,
                    tags,
                    ST_AsGeoJSON(geom)
                FROM osm_features
                WHERE geom IS NOT NULL
            """)

            rows = cur.fetchall()

    for layer, name, tags, geometry in rows:
        if not geometry:
            continue

        feature = {
            "type": "Feature",
            "geometry": json.loads(geometry),
            "properties": {
                "layer": layer,
                "name": name or "Без названия",
                "tags": tags or {}
            }
        }

        folium.GeoJson(
            feature,
            name=layer,
            tooltip=folium.GeoJsonTooltip(
                fields=["name", "layer"],
                aliases=["Название:", "Категория:"]
            ),
            marker=folium.CircleMarker(
                radius=4,
                color=COLORS.get(layer, "purple"),
                fill=True
            ),
            style_function=lambda f, color=COLORS.get(layer, "purple"): {
                "color": color,
                "weight": 1,
                "fillOpacity": 0.4
            }
        ).add_to(map_vlad)

    folium.LayerControl().add_to(map_vlad)

    map_vlad.save("vladivostok_map.html")
    print("Карта сохранена: vladivostok_map.html")


if __name__ == "__main__":
    create_map()
