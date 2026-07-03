from __future__ import annotations

import copy
import json
import logging
import os
import time
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from app.core.config import settings


@dataclass(frozen=True)
class Tariff:
    title: str
    price_per_m2: int | None
    min_price: int | None
    note: str = ""
    emoji: str = "▫️"
    active: bool = True
    sort_order: int = 100


@dataclass(frozen=True)
class Addon:
    title: str
    price: int
    unit: str = "шт."
    service_keys: tuple[str, ...] = ("*",)

    @property
    def is_common(self) -> bool:
        return "*" in self.service_keys or not self.service_keys


@dataclass(frozen=True)
class CleaningContent:
    title: str
    description: str = ""
    included: str = ""
    not_included: str = ""
    extra: str = ""
    note: str = ""


DEFAULT_TARIFFS: dict[str, Tariff] = {
    "maintenance": Tariff("Поддерживающая уборка", 80, 5000, emoji="🧹", sort_order=10),
    "general": Tariff("Генеральная уборка", 200, 9000, emoji="🧽", sort_order=20),
    "renovation": Tariff("Уборка после ремонта", 300, 12000, emoji="🛠", sort_order=30),
    "moving": Tariff("Уборка после переезда", 200, 9000, "Считается по тарифу генеральной уборки", emoji="🚚", sort_order=40),
    "office": Tariff("Офисная / коммерческая уборка", None, None, "Рассчитывается индивидуально", emoji="🏢", sort_order=50),
}


DEFAULT_ADDONS: dict[str, Addon] = {
    "fridge": Addon("Холодильник", 800),
    "oven": Addon("Духовой шкаф", 750),
    "hood": Addon("Вытяжка", 350),
    "hob": Addon("Варочная панель", 450),
    "stove": Addon("Плита", 1200),
    "microwave": Addon("СВЧ", 450),
    "ozone": Addon("Озонирование", 1000, "час"),
    "chair_dry": Addon("Химчистка стула", 700),
    "sofa_3": Addon("Химчистка дивана 3 места", 4000),
    "corner_sofa": Addon("Химчистка углового дивана", 4500),
    "mattress": Addon("Химчистка матраса", 3500, "сторона"),
}


DEFAULT_CLEANING_CONTENTS: dict[str, CleaningContent] = {
    "maintenance": CleaningContent(
        title="🧹 Поддерживающая уборка",
        description="Подходит для регулярного поддержания чистоты.",
        included=(
            "• влажная уборка полов;\n"
            "• удаление пыли с доступных поверхностей;\n"
            "• уборка кухни снаружи;\n"
            "• уборка санузла;\n"
            "• протирка зеркал;\n"
            "• вынос мусора;\n"
            "• аккуратная расстановка вещей на видимых местах."
        ),
        not_included=(
            "• сильные загрязнения;\n"
            "• уборка после ремонта;\n"
            "• мытьё окон;\n"
            "• химчистка мебели;\n"
            "• уборка внутри шкафов, духовки, холодильника — по согласованию."
        ),
    ),
    "general": CleaningContent(
        title="🧽 Генеральная уборка",
        description="Подходит, если нужна глубокая уборка квартиры, дома или помещения.",
        included=(
            "• влажная уборка полов и плинтусов;\n"
            "• удаление пыли со всех доступных поверхностей;\n"
            "• уборка кухни снаружи;\n"
            "• удаление загрязнений с фасадов кухни;\n"
            "• уборка санузлов;\n"
            "• чистка сантехники;\n"
            "• протирка зеркал и стеклянных поверхностей;\n"
            "• уборка труднодоступных мест;\n"
            "• вынос мусора."
        ),
        extra=(
            "• мытьё окон;\n"
            "• мытьё холодильника;\n"
            "• мытьё духовки;\n"
            "• химчистку мебели;\n"
            "• озонирование."
        ),
    ),
    "renovation": CleaningContent(
        title="🛠 Уборка после ремонта",
        description="Подходит после строительных, отделочных и ремонтных работ.",
        included=(
            "• сбор и удаление строительной пыли;\n"
            "• влажная уборка полов;\n"
            "• очистка плинтусов;\n"
            "• удаление пыли с доступных поверхностей;\n"
            "• уборка кухни и санузлов;\n"
            "• очистка дверей, выключателей, розеток;\n"
            "• протирка стеклянных и зеркальных поверхностей;\n"
            "• удаление локальных строительных загрязнений."
        ),
        note="Сложные загрязнения, следы краски, клея, затирки, герметика и монтажных составов оцениваются отдельно.",
    ),
    "moving": CleaningContent(
        title="🚚 Уборка после переезда",
        description="Подходит перед заселением или после выезда жильцов.",
        included=(
            "• влажная уборка полов;\n"
            "• удаление пыли;\n"
            "• уборка кухни;\n"
            "• уборка санузлов;\n"
            "• протирка шкафов снаружи;\n"
            "• уборка пустых помещений;\n"
            "• вынос бытового мусора."
        ),
        extra="Если нужно убрать внутри шкафов, холодильника, духовки или сделать химчистку — добавляется отдельно.",
    ),
    "office": CleaningContent(
        title="🏢 Офисная / коммерческая уборка",
        description="Состав работ зависит от объекта и согласовывается индивидуально.",
        included=(
            "• уборка рабочих зон;\n"
            "• влажная уборка полов;\n"
            "• удаление пыли;\n"
            "• уборка санузлов;\n"
            "• уборка кухни / зоны персонала;\n"
            "• вынос мусора;\n"
            "• регулярное обслуживание по графику."
        ),
        note="Для точного расчёта менеджер уточнит площадь, график, количество помещений и особенности объекта.",
    ),
}


DEFAULT_BOT_TEXTS: dict[str, str] = {
    "hello": "Здравствуйте! Я бот клининговой компании {company_name}.\n\nПомогу рассчитать предварительную стоимость уборки, оставить заявку или связаться с менеджером.\n\nГрафик работы: {working_hours}\nСайт: {company_site}",
    "payments": "💳 Способы оплаты {company_name}:\n\n• Наличные\n• Перевод\n• QR-код СБП\n• Ссылка СБП\n• Карта VISA / MasterCard / МИР\n• Долями от Т-Банка\n• Безналичный платёж для юридических лиц",
    "business": "🏢 Для бизнеса\n\nУбираем офисы, коммерческие помещения, объекты после ремонта и после переезда. Стоимость рассчитывается индивидуально после уточнения площади, графика и состава работ.\n\nСвязаться с менеджером: {manager_phone}",
    "contact": "📞 Менеджер {company_name}: {manager_phone}\nГрафик: {working_hours}\nСайт: {company_site}",
    "services_footer": "Дополнительные услуги показываются в расчёте с учётом выбранного типа уборки.",
    "chat_start": "💬 Чат с менеджером\n\nНапишите ваш вопрос одним сообщением. Менеджер {company_name} ответит здесь в чате.\n\nМожно отправить текст, фото, видео или файл.",
    "chat_wait": "Спасибо! Ваше сообщение передано менеджерам.\n\nКак только свободный менеджер подключится, он ответит здесь.",
    "order_sent": "Менеджер {company_name} свяжется с вами для уточнения деталей и подтверждения стоимости.",
    "order_cancelled": "Хорошо, заявка не отправлена.\n\nВы можете изменить параметры расчёта, вернуться в главное меню или связаться с менеджером.",
    "review_request": "Спасибо, что выбрали {company_name}!\n\nБудем благодарны, если вы оставите отзыв о нашей работе. Ваш отзыв помогает нам становиться лучше.",
    "review_thanks": "Спасибо за отзыв! Нам очень приятно получать обратную связь.",
}


DEFAULT_MENU_BUTTONS: list[dict] = [
    {"id": "calc", "text": "🧼 Рассчитать уборку", "action": "calc", "target": "", "active": True, "sort_order": 10},
    {"id": "contents", "text": "📋 Что входит в уборку", "action": "contents", "target": "", "active": True, "sort_order": 20},
    {"id": "services", "text": "📋 Наши услуги", "action": "services", "target": "", "active": True, "sort_order": 30},
    {"id": "business", "text": "🏢 Для бизнеса", "action": "business", "target": "", "active": True, "sort_order": 40},
    {"id": "chat", "text": "💬 Чат с менеджером", "action": "chat", "target": "", "active": True, "sort_order": 50},
    {"id": "payments", "text": "💳 Способы оплаты", "action": "payments", "target": "", "active": True, "sort_order": 60},
    {"id": "contact", "text": "📞 Связаться с менеджером", "action": "contact", "target": "", "active": True, "sort_order": 70},
]


DEFAULT_INFO_PAGES: dict[str, dict] = {}
DEFAULT_EXTRA_QUESTIONS: list[dict] = []


def _catalog_path() -> Path:
    return Path(settings.catalog_path)


def _default_catalog() -> dict:
    return {
        "tariffs": {key: asdict(value) for key, value in DEFAULT_TARIFFS.items()},
        "addons": {key: {**asdict(value), "service_keys": list(value.service_keys)} for key, value in DEFAULT_ADDONS.items()},
        "cleaning_contents": {key: asdict(value) for key, value in DEFAULT_CLEANING_CONTENTS.items()},
        "bot_texts": dict(DEFAULT_BOT_TEXTS),
        "menu_buttons": list(DEFAULT_MENU_BUTTONS),
        "info_pages": dict(DEFAULT_INFO_PAGES),
        "extra_questions": list(DEFAULT_EXTRA_QUESTIONS),
    }


def ensure_catalog_file() -> None:
    path = _catalog_path()
    if path.exists():
        data = load_catalog()
        save_catalog(data)
        return
    save_catalog(_default_catalog())


# Кэш каталога: файл перечитывается только если изменился на диске.
# Без кэша каждый рендер клавиатуры читал и парсил JSON заново.
_cache: dict | None = None
_cache_mtime: float | None = None


def _invalidate_cache() -> None:
    global _cache, _cache_mtime
    _cache = None
    _cache_mtime = None


def load_catalog() -> dict:
    global _cache, _cache_mtime
    path = _catalog_path()
    if not path.exists():
        data = _default_catalog()
        save_catalog(data)
        return data

    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if _cache is not None and mtime is not None and mtime == _cache_mtime:
        return copy.deepcopy(_cache)

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # Не затираем пользовательские данные дефолтами: битый файл сохраняем рядом,
        # чтобы можно было восстановить тарифы и тексты вручную.
        broken_path = path.with_name(path.name + f".broken.{int(time.time())}")
        try:
            path.replace(broken_path)
            logging.error("catalog.json повреждён, сохранён как %s; создан каталог по умолчанию", broken_path)
        except OSError:
            logging.exception("catalog.json повреждён и не удалось сделать резервную копию")
        data = _default_catalog()
        save_catalog(data)

    data.setdefault("tariffs", {})
    data.setdefault("addons", {})
    data.setdefault("cleaning_contents", {})
    data.setdefault("bot_texts", {})
    data.setdefault("menu_buttons", [])
    data.setdefault("info_pages", {})
    data.setdefault("extra_questions", [])

    defaults = _default_catalog()
    for key, value in defaults["tariffs"].items():
        data["tariffs"].setdefault(key, value)
    for key, value in defaults["addons"].items():
        data["addons"].setdefault(key, value)
    for key, value in defaults["cleaning_contents"].items():
        data["cleaning_contents"].setdefault(key, value)
    for key, value in defaults["bot_texts"].items():
        data["bot_texts"].setdefault(key, value)
    if not data["menu_buttons"]:
        data["menu_buttons"] = list(DEFAULT_MENU_BUTTONS)

    # Миграция старого catalog.json: добавляем новые поля, не затирая пользовательские данные.
    for index, (key, value) in enumerate(list(data["tariffs"].items()), start=1):
        default = defaults["tariffs"].get(key, {})
        value.setdefault("emoji", default.get("emoji", "▫️"))
        value.setdefault("active", True)
        value.setdefault("sort_order", default.get("sort_order", index * 10))
        value.setdefault("note", "")
        value.setdefault("title", key)
        value.setdefault("price_per_m2", None)
        value.setdefault("min_price", None)
    for key, value in list(data["addons"].items()):
        value.setdefault("title", key)
        value.setdefault("price", 0)
        value.setdefault("unit", "шт.")
        value.setdefault("service_keys", ["*"])
    for key in list(data["tariffs"].keys()):
        data["cleaning_contents"].setdefault(
            key,
            {
                "title": data["tariffs"][key].get("emoji", "▫️") + " " + data["tariffs"][key].get("title", key),
                "description": "",
                "included": "",
                "not_included": "",
                "extra": "",
                "note": "",
            },
        )
    # Новые управляемые разделы.
    normalized_buttons = []
    for index, button in enumerate(data.get("menu_buttons", []), start=1):
        if not isinstance(button, dict):
            continue
        button.setdefault("id", normalize_key(button.get("text", f"button_{index}"), f"button_{index}"))
        button.setdefault("text", "Кнопка")
        button.setdefault("action", "text")
        button.setdefault("target", "")
        button.setdefault("active", True)
        button.setdefault("sort_order", index * 10)
        normalized_buttons.append(button)
    data["menu_buttons"] = normalized_buttons or list(DEFAULT_MENU_BUTTONS)

    for key, page in list(data.get("info_pages", {}).items()):
        if not isinstance(page, dict):
            data["info_pages"].pop(key, None)
            continue
        page.setdefault("title", key)
        page.setdefault("button_text", page.get("title", key))
        page.setdefault("text", "")
        page.setdefault("active", True)
        page.setdefault("show_in_menu", False)
        page.setdefault("sort_order", 100)
        page.setdefault("url", "")
        page.setdefault("files", [])
    normalized_questions = []
    for index, question in enumerate(data.get("extra_questions", []), start=1):
        if not isinstance(question, dict):
            continue
        question.setdefault("id", normalize_key(question.get("question", f"question_{index}"), f"question_{index}"))
        question.setdefault("question", "")
        question.setdefault("answer_type", "text")
        question.setdefault("options", "")
        question.setdefault("active", True)
        question.setdefault("required", False)
        question.setdefault("sort_order", index * 10)
        normalized_questions.append(question)
    data["extra_questions"] = normalized_questions

    _cache = copy.deepcopy(data)
    _cache_mtime = mtime
    return data


def save_catalog(data: dict) -> None:
    # Атомарная запись: сначала во временный файл, затем rename.
    # Падение процесса посреди записи не оставит битый catalog.json.
    path = _catalog_path()
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    _invalidate_cache()


def _to_int_or_none(value: str | int | None) -> int | None:
    if value in (None, "", "None", "none", "null"):
        return None
    return int(float(str(value).replace(",", ".")))


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).lower() in {"1", "true", "yes", "on", "да"}


def _to_service_keys(value: object) -> tuple[str, ...]:
    if value in (None, "", []):
        return ("*",)
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return tuple(parts or ["*"])
    if isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value if str(p).strip()]
        return tuple(parts or ["*"])
    return ("*",)


def _to_int(value: object, default: int = 100) -> int:
    try:
        return int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError):
        return default


def get_tariffs(include_hidden: bool = True) -> dict[str, Tariff]:
    data = load_catalog()["tariffs"]
    result: dict[str, Tariff] = {}
    for key, value in data.items():
        tariff = Tariff(
            title=str(value.get("title", key)),
            price_per_m2=_to_int_or_none(value.get("price_per_m2")),
            min_price=_to_int_or_none(value.get("min_price")),
            note=str(value.get("note", "")),
            emoji=str(value.get("emoji", "▫️")),
            active=_to_bool(value.get("active", True)),
            sort_order=_to_int(value.get("sort_order", 100)),
        )
        if include_hidden or tariff.active:
            result[key] = tariff
    return dict(sorted(result.items(), key=lambda item: (item[1].sort_order, item[1].title)))


def get_active_tariffs() -> dict[str, Tariff]:
    return get_tariffs(include_hidden=False)


def get_addons() -> dict[str, Addon]:
    data = load_catalog()["addons"]
    result: dict[str, Addon] = {}
    for key, value in data.items():
        result[key] = Addon(
            title=str(value.get("title", key)),
            price=_to_int(value.get("price", 0), 0),
            unit=str(value.get("unit", "шт.")),
            service_keys=_to_service_keys(value.get("service_keys", ["*"])),
        )
    return dict(sorted(result.items(), key=lambda item: item[1].title))


def get_addons_for_service(service_key: str) -> dict[str, Addon]:
    return {
        key: addon
        for key, addon in get_addons().items()
        if addon.is_common or service_key in addon.service_keys
    }


def get_cleaning_contents() -> dict[str, CleaningContent]:
    data = load_catalog()["cleaning_contents"]
    return {
        key: CleaningContent(
            title=str(value.get("title", key)),
            description=str(value.get("description", "")),
            included=str(value.get("included", "")),
            not_included=str(value.get("not_included", "")),
            extra=str(value.get("extra", "")),
            note=str(value.get("note", "")),
        )
        for key, value in data.items()
    }


def update_tariff(
    key: str,
    title: str,
    price_per_m2: str | None,
    min_price: str | None,
    note: str = "",
    emoji: str = "▫️",
    active: bool = True,
    sort_order: str | int = 100,
) -> None:
    data = load_catalog()
    data["tariffs"][key] = {
        "title": title.strip() or key,
        "price_per_m2": _to_int_or_none(price_per_m2),
        "min_price": _to_int_or_none(min_price),
        "note": note.strip(),
        "emoji": emoji.strip() or "▫️",
        "active": bool(active),
        "sort_order": _to_int(sort_order, 100),
    }
    data["cleaning_contents"].setdefault(
        key,
        {
            "title": f"{emoji.strip() or '▫️'} {title.strip() or key}",
            "description": "",
            "included": "",
            "not_included": "",
            "extra": "",
            "note": "",
        },
    )
    save_catalog(data)


def update_addon(key: str, title: str, price: str | int, unit: str = "шт.", service_keys: list[str] | tuple[str, ...] | None = None) -> None:
    data = load_catalog()
    keys = list(service_keys or ["*"])
    if not keys:
        keys = ["*"]
    data["addons"][key] = {
        "title": title.strip() or key,
        "price": _to_int(price, 0),
        "unit": unit.strip() or "шт.",
        "service_keys": keys,
    }
    save_catalog(data)


def update_cleaning_content(
    key: str,
    title: str,
    description: str = "",
    included: str = "",
    not_included: str = "",
    extra: str = "",
    note: str = "",
) -> None:
    data = load_catalog()
    if key not in data["cleaning_contents"]:
        raise KeyError(f"Unknown cleaning content: {key}")
    data["cleaning_contents"][key] = {
        "title": title.strip() or key,
        "description": description.strip(),
        "included": included.strip(),
        "not_included": not_included.strip(),
        "extra": extra.strip(),
        "note": note.strip(),
    }
    save_catalog(data)


def delete_addon(key: str) -> None:
    data = load_catalog()
    data["addons"].pop(key, None)
    save_catalog(data)


def delete_tariff(key: str) -> None:
    data = load_catalog()
    data["tariffs"].pop(key, None)
    data["cleaning_contents"].pop(key, None)
    for addon in data.get("addons", {}).values():
        service_keys = addon.get("service_keys", ["*"])
        if isinstance(service_keys, list) and key in service_keys:
            addon["service_keys"] = [item for item in service_keys if item != key] or ["*"]
    save_catalog(data)


def get_bot_texts() -> dict[str, str]:
    return dict(load_catalog().get("bot_texts", {}))


def get_bot_text(key: str, default: str | None = None) -> str:
    texts = get_bot_texts()
    value = texts.get(key, default if default is not None else DEFAULT_BOT_TEXTS.get(key, ""))
    values = {
        "company_name": settings.company_name,
        "company_site": settings.company_site,
        "manager_phone": settings.manager_phone,
        "working_hours": settings.working_hours,
    }
    try:
        return str(value).format_map(values)
    except Exception:
        return str(value)


def update_bot_text(key: str, value: str) -> None:
    data = load_catalog()
    data.setdefault("bot_texts", {})[key] = value
    save_catalog(data)


def get_menu_buttons(include_hidden: bool = False) -> list[dict]:
    buttons = []
    for button in load_catalog().get("menu_buttons", []):
        if not include_hidden and not _to_bool(button.get("active", True)):
            continue
        buttons.append({
            "id": str(button.get("id", "")),
            "text": str(button.get("text", "Кнопка")),
            "action": str(button.get("action", "text")),
            "target": str(button.get("target", "")),
            "active": _to_bool(button.get("active", True)),
            "sort_order": _to_int(button.get("sort_order", 100)),
        })
    return sorted(buttons, key=lambda item: (item["sort_order"], item["text"]))


def save_menu_buttons(buttons: list[dict]) -> None:
    data = load_catalog()
    data["menu_buttons"] = buttons
    save_catalog(data)


def action_to_callback(action: str, target: str = "") -> str | None:
    mapping = {
        "calc": "menu:calc",
        "contents": "menu:contents",
        "services": "menu:services",
        "business": "menu:business",
        "chat": "menu:chat",
        "payments": "menu:payments",
        "contact": "menu:contact",
        "start": "menu:start",
    }
    if action in mapping:
        return mapping[action]
    if action == "page" and target:
        return f"page:{target}"
    return None


def get_info_pages(include_hidden: bool = False) -> dict[str, dict]:
    pages = {}
    for key, page in load_catalog().get("info_pages", {}).items():
        active = _to_bool(page.get("active", True))
        if not include_hidden and not active:
            continue
        normalized = {
            "key": key,
            "title": str(page.get("title", key)),
            "button_text": str(page.get("button_text", page.get("title", key))),
            "text": str(page.get("text", "")),
            "url": str(page.get("url", "")),
            "active": active,
            "show_in_menu": _to_bool(page.get("show_in_menu", False)),
            "sort_order": _to_int(page.get("sort_order", 100)),
            "files": list(page.get("files", [])) if isinstance(page.get("files", []), list) else [],
        }
        pages[key] = normalized
    return dict(sorted(pages.items(), key=lambda item: (item[1]["sort_order"], item[1]["title"])))


def get_info_page(key: str) -> dict | None:
    return get_info_pages(include_hidden=False).get(key)


def save_info_page(key: str, page: dict) -> None:
    data = load_catalog()
    data.setdefault("info_pages", {})[key] = page
    save_catalog(data)


def delete_info_page(key: str) -> None:
    data = load_catalog()
    data.setdefault("info_pages", {}).pop(key, None)
    data["menu_buttons"] = [b for b in data.get("menu_buttons", []) if not (b.get("action") == "page" and b.get("target") == key)]
    save_catalog(data)


def add_info_page_file(page_key: str, file_data: dict) -> None:
    data = load_catalog()
    page = data.setdefault("info_pages", {}).setdefault(page_key, {
        "title": page_key,
        "button_text": page_key,
        "text": "",
        "active": True,
        "show_in_menu": False,
        "sort_order": 100,
        "files": [],
    })
    files = page.setdefault("files", [])
    files.append(file_data)
    save_catalog(data)


def delete_info_page_file(page_key: str, index: int) -> None:
    data = load_catalog()
    page = data.setdefault("info_pages", {}).get(page_key)
    if not page:
        return
    files = page.setdefault("files", [])
    if 0 <= index < len(files):
        files.pop(index)
    save_catalog(data)


def get_extra_questions(include_hidden: bool = False) -> list[dict]:
    questions = []
    for q in load_catalog().get("extra_questions", []):
        active = _to_bool(q.get("active", True))
        if not include_hidden and not active:
            continue
        question = {
            "id": str(q.get("id", "")),
            "question": str(q.get("question", "")),
            "answer_type": str(q.get("answer_type", "text")),
            "options": str(q.get("options", "")),
            "active": active,
            "required": _to_bool(q.get("required", False)),
            "sort_order": _to_int(q.get("sort_order", 100)),
        }
        if question["question"]:
            questions.append(question)
    return sorted(questions, key=lambda item: (item["sort_order"], item["question"]))


def save_extra_questions(questions: list[dict]) -> None:
    data = load_catalog()
    data["extra_questions"] = questions
    save_catalog(data)


def normalize_key(value: str, fallback: str = "item") -> str:
    replacements = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
        "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    normalized = []
    for char in str(value).lower().strip().replace(" ", "_"):
        if char.isascii() and (char.isalnum() or char == "_"):
            normalized.append(char)
        elif char in replacements:
            normalized.append(replacements[char])
        elif char in {"-", "/"}:
            normalized.append("_")
    key = "".join(normalized).strip("_")
    return key or fallback


class CatalogMapping(Mapping[str, Tariff | Addon | CleaningContent]):
    """Динамическая мапа: бот видит изменения админки без перезапуска."""

    def __init__(self, kind: Literal["tariffs", "addons", "cleaning_contents"]):
        self.kind = kind

    def _current(self) -> dict[str, Tariff | Addon | CleaningContent]:
        if self.kind == "tariffs":
            return get_active_tariffs()
        if self.kind == "addons":
            return get_addons()
        return get_cleaning_contents()

    def __getitem__(self, key: str) -> Tariff | Addon | CleaningContent:
        return self._current()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._current())

    def __len__(self) -> int:
        return len(self._current())

    def items(self):  # type: ignore[override]
        return self._current().items()

    def values(self):  # type: ignore[override]
        return self._current().values()

    def keys(self):  # type: ignore[override]
        return self._current().keys()


TARIFFS = CatalogMapping("tariffs")
ADDONS = CatalogMapping("addons")
CLEANING_CONTENTS = CatalogMapping("cleaning_contents")
