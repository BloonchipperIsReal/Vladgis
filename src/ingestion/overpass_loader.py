import json
import time
import logging
from pathlib import Path

import requests
import yaml


# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = BASE_DIR / "raw"
CONFIG_PATH = BASE_DIR / "config" / "settings.yaml"

# Владивосток: юг, запад, север, восток
BBOX = (43.05, 131.80, 43.25, 132.05)

# Четыре участка
PAUSE_BETWEEN_REQUESTS = 20
MAX_RETRIES = 2

LAYERS = {
    "bus_stops": 'node["highway"="bus_stop"]',
    "pharmacies": 'nwr["amenity"="pharmacy"]',
    "schools": 'nwr["amenity"="school"]',
    "shops": 'nwr["shop"~"^(supermarket|convenience)$"]',
    "buildings": 'nwr["building"~"^(apartments|residential|house)$"]',
}


class OverpassError(Exception):
    pass


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as file:
        return yaml.safe_load(file)


def split_bbox(bbox):
    south, west, north, east = bbox

    middle_lat = (south + north) / 2
    middle_lon = (west + east) / 2

    return [
        (south, west, middle_lat, middle_lon),
        (south, middle_lon, middle_lat, east),
        (middle_lat, west, north, middle_lon),
        (middle_lat, middle_lon, north, east),
    ]


def build_query(selector, bbox):
    south, west, north, east = bbox

    return f"""
    [out:json][timeout:90];
    (
      {selector}({south},{west},{north},{east});
    );
    out center;
    """


def request_overpass(url, query, part_number):
    for attempt in range(1, MAX_RETRIES + 2):
        try:
            logger.info(
                "Участок %s, попытка %s",
                part_number,
                attempt
            )
            print(url)

            response = requests.post(
                url,
                data={"data": query},
                timeout=120
            )

            logger.info("HTTP статус: %s", response.status_code)

            if response.status_code in (429, 502, 503, 504):
                raise requests.HTTPError(
                    f"Временная ошибка сервера: {response.status_code}"
                )

            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "").lower()

            if "html" in content_type or response.text.lstrip().startswith("<"):
                raise OverpassError("Сервер вернул HTML/XML вместо JSON")

            try:
                data = response.json()
            except ValueError:
                raise OverpassError("Ответ сервера не является JSON")

            if not isinstance(data, dict):
                raise OverpassError("Некорректная структура JSON")

            if data.get("remark"):
                raise OverpassError(
                    f"Overpass сообщил об ошибке: {data['remark']}"
                )

            if not isinstance(data.get("elements"), list):
                raise OverpassError("В ответе отсутствует массив elements")

            return data["elements"]

        except OverpassError:
            raise

        except requests.RequestException as error:
            logger.warning("Ошибка запроса: %s", error)

            if attempt > MAX_RETRIES:
                raise OverpassError(
                    f"Не удалось загрузить участок {part_number}"
                )

            wait_time = 60 * attempt
            logger.warning("Повтор через %s секунд", wait_time)
            time.sleep(wait_time)

    raise OverpassError("Исчерпаны попытки загрузки")


def load_layer(url, layer_name, selector):
    output_path = RAW_DIR / f"{layer_name}.json"

    # Не перезаписываем уже существующий корректный файл
    if output_path.exists():
        try:
            with open(output_path, "r", encoding="utf-8") as file:
                existing = json.load(file)

            if isinstance(existing, dict) and isinstance(
                existing.get("elements"), list
            ):
                logger.info("%s уже существует, пропускаем", layer_name)
                return True
        except (json.JSONDecodeError, OSError):
            logger.warning("Существующий файл повреждён, загружаем заново")

    all_elements = {}
    parts = split_bbox(BBOX)

    for index, part in enumerate(parts, start=1):
        logger.info(
            "Загрузка %s: участок %s из %s",
            layer_name,
            index,
            len(parts)
        )

        query = build_query(selector, part)

        try:
            elements = request_overpass(url, query, index)

            for element in elements:
                key = (element.get("type"), element.get("id"))
                all_elements[key] = element

            logger.info(
                "Получено объектов: %s; уникальных всего: %s",
                len(elements),
                len(all_elements)
            )

        except OverpassError as error:
            logger.error("%s: %s", layer_name, error)
            return False

        if index < len(parts):
            logger.info(
                "Пауза %s секунд",
                PAUSE_BETWEEN_REQUESTS
            )
            time.sleep(PAUSE_BETWEEN_REQUESTS)

    result = {
        "elements": list(all_elements.values())
    }

    RAW_DIR.mkdir(parents=True, exist_ok=True)

    temp_path = output_path.with_suffix(".json.tmp")

    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    temp_path.replace(output_path)

    logger.info(
        "%s сохранён. Всего объектов: %s",
        output_path.name,
        len(all_elements)
    )

    return True


def main():
    config = load_config()
    url = config["overpass_url"]

    RAW_DIR.mkdir(parents=True, exist_ok=True)

    logger.info("Начало загрузки данных Владивостока")

    for layer_name, selector in LAYERS.items():
        success = load_layer(url, layer_name, selector)

        if not success:
            logger.warning("Загрузка остановлена")
            break

        # Дополнительная пауза между слоями
        time.sleep(PAUSE_BETWEEN_REQUESTS)

    logger.info("========== ЗАВЕРШЕНИЕ ==========")


if __name__ == "__main__":
    main()