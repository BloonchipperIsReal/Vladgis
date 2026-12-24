
from pathlib import Path
from pyrosm import OSM

BASE_DIR = Path(__file__).resolve().parents[2]

PBF_FILE = (
    BASE_DIR
    / "data"
    / "source"
    / "far-eastern-fed-district-261223.osm.pbf"
)

OUTPUT_DIR = BASE_DIR / "raw"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Владивосток вместе с Русским островом
BBOX = [131.70, 42.95, 132.20, 43.30]

def main():
    if not PBF_FILE.exists():
        raise FileNotFoundError(f"Не найден файл: {PBF_FILE}")

    print("Чтение PBF-файла...")
    osm = OSM(str(PBF_FILE), bounding_box=BBOX)

    layers = {
        "bus_stops": {"highway": ["bus_stop"]},
        "pharmacies": {"amenity": ["pharmacy"]},
        "schools": {"amenity": ["school"]},
        "shops": {"shop": ["supermarket", "convenience"]},
        "buildings": {
            "building": ["apartments", "residential", "house"]
        },
    }

    for layer, filters in layers.items():
        print(f"Обработка {layer}...")

        if layer == "bus_stops":
            data = osm.get_data_by_custom_criteria(
                custom_filter=filters,
                filter_type="keep",
                keep_nodes=True,
                keep_ways=False,
                keep_relations=False,
            )
        else:
            data = osm.get_data_by_custom_criteria(
                custom_filter=filters,
                filter_type="keep",
                keep_nodes=True,
                keep_ways=True,
                keep_relations=True,
            )

        if data is None or data.empty:
            print(f"{layer}: объекты не найдены")
            continue

        output = OUTPUT_DIR / f"{layer}.geojson"
        data.to_file(output, driver="GeoJSON")

        print(f"{layer}: сохранено {len(data)} объектов")

    print("Извлечение завершено!")


if __name__ == "__main__":
    main()
