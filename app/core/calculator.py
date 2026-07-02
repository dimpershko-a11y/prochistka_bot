from typing import Iterable

from app.core.catalog import ADDONS, TARIFFS, get_addons_for_service


TRAVEL_LABELS = {
    "kad": "В пределах КАД — бесплатно",
    "up15": "До 15 км от КАД — 1500 ₽",
    "far": "Дальше 15 км от КАД — 15 ₽/км",
}


def calculate_cleaning(service_key: str, area_m2: int) -> tuple[int | None, str]:
    tariff = TARIFFS[service_key]
    if tariff.price_per_m2 is None or tariff.min_price is None:
        return None, tariff.note or "Индивидуальный расчёт"

    raw = area_m2 * tariff.price_per_m2
    total = max(raw, tariff.min_price)
    return total, f"{area_m2} м² × {tariff.price_per_m2} ₽/м², минимум {tariff.min_price} ₽"


def calculate_addons(addon_keys: Iterable[str]) -> int:
    return sum(ADDONS[key].price for key in addon_keys if key in ADDONS)


def calculate_addons_for_service(service_key: str, addon_keys: Iterable[str]) -> int:
    available = get_addons_for_service(service_key)
    return sum(available[key].price for key in addon_keys if key in available)


def calculate_travel(travel_key: str, km_from_kad: int | None = None) -> tuple[int, str]:
    if travel_key == "kad":
        return 0, TRAVEL_LABELS["kad"]
    if travel_key == "up15":
        return 1500, TRAVEL_LABELS["up15"]
    if travel_key == "far":
        km = max(km_from_kad or 0, 16)
        fee = 1500 + max(km - 15, 0) * 15
        return fee, f"Дальше 15 км от КАД: {km} км, выезд {fee} ₽"
    return 0, "Не указан"


def format_money(value: int | None) -> str:
    if value is None:
        return "индивидуально"
    return f"{value:,}".replace(",", " ") + " ₽"
