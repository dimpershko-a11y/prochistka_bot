from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove

from app.core.catalog import TARIFFS, action_to_callback, get_active_tariffs, get_addons_for_service, get_info_pages, get_menu_buttons
from app.core.config import settings


def main_menu() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for button in get_menu_buttons(include_hidden=False):
        action = button.get("action", "")
        target = button.get("target", "")
        text = button.get("text", "Кнопка")
        if action == "url" and target:
            rows.append([InlineKeyboardButton(text=text, url=target)])
            continue
        callback_data = action_to_callback(action, target)
        if callback_data:
            rows.append([InlineKeyboardButton(text=text, callback_data=callback_data)])
    for key, page in get_info_pages(include_hidden=False).items():
        if page.get("show_in_menu"):
            rows.append([InlineKeyboardButton(text=page.get("button_text") or page.get("title") or key, callback_data=f"page:{key}")])
    if not rows:
        rows = [[InlineKeyboardButton(text="🧼 Рассчитать уборку", callback_data="menu:calc")]]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def object_types() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Квартира", callback_data="obj:Квартира")],
        [InlineKeyboardButton(text="🏡 Дом / коттедж", callback_data="obj:Дом / коттедж")],
        [InlineKeyboardButton(text="🏢 Офис", callback_data="obj:Офис")],
        [InlineKeyboardButton(text="🏬 Коммерческое помещение", callback_data="obj:Коммерческое помещение")],
    ])


def services(prefix: str = "srv") -> InlineKeyboardMarkup:
    rows = []
    for key, tariff in get_active_tariffs().items():
        rows.append([InlineKeyboardButton(
            text=f"{tariff.emoji} {tariff.title}",
            callback_data=f"{prefix}:{key}",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cleaning_content_menu() -> InlineKeyboardMarkup:
    rows = []
    for key, tariff in get_active_tariffs().items():
        rows.append([InlineKeyboardButton(
            text=f"{tariff.emoji} {tariff.title}",
            callback_data=f"content:{key}:menu",
        )])
    rows.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:start")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def after_service_selected(service_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Что входит", callback_data=f"content:{service_key}:calc")],
        [InlineKeyboardButton(text="➡️ Продолжить расчёт", callback_data="calc:ask_area")],
    ])


def after_calc_content() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Продолжить расчёт", callback_data="calc:ask_area")],
    ])


def addons(service_key: str, selected: list[str] | None = None) -> InlineKeyboardMarkup:
    selected = selected or []
    rows: list[list[InlineKeyboardButton]] = []
    available = get_addons_for_service(service_key)
    for key, addon in available.items():
        mark = "✅" if key in selected else "▫️"
        rows.append([InlineKeyboardButton(
            text=f"{mark} {addon.title} — {addon.price} ₽/{addon.unit}",
            callback_data=f"add:{key}",
        )])
    rows.append([InlineKeyboardButton(text="✅ Продолжить", callback_data="add:done")])
    rows.append([InlineKeyboardButton(text="Без доп. услуг", callback_data="add:none")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def dates() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Сегодня", callback_data="date:Сегодня")],
        [InlineKeyboardButton(text="Завтра", callback_data="date:Завтра")],
        [InlineKeyboardButton(text="На этой неделе", callback_data="date:На этой неделе")],
        [InlineKeyboardButton(text="Выбрать дату вручную", callback_data="date:custom")],
    ])


def travel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="В пределах КАД — бесплатно", callback_data="travel:kad")],
        [InlineKeyboardButton(text="До 15 км от КАД — 1500 ₽", callback_data="travel:up15")],
        [InlineKeyboardButton(text="Дальше 15 км от КАД — 15 ₽/км", callback_data="travel:far")],
    ])


def attachments_menu(count: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Готово, файлов: {count}", callback_data="attach:done")],
        [InlineKeyboardButton(text="⏭ Пропустить", callback_data="attach:skip")],
    ])


def confirm_order() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Отправить заявку", callback_data="order:send")],
        [InlineKeyboardButton(text="❌ Не отправлять заявку", callback_data="order:cancel")],
    ])


def after_cancel_order() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧼 Рассчитать заново", callback_data="menu:calc")],
        [InlineKeyboardButton(text="📞 Связаться с менеджером", callback_data="menu:contact")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu:start")],
    ])


def manager_lead_actions(lead_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Взять в работу", callback_data=f"lead:{lead_id}:work")],
        [InlineKeyboardButton(text="🏁 Заказ выполнен", callback_data=f"lead:{lead_id}:done")],
        [InlineKeyboardButton(text="❌ Отменён", callback_data=f"lead:{lead_id}:cancel")],
    ])


def review_buttons(lead_id: int | None = None) -> InlineKeyboardMarkup:
    lead_part = lead_id if lead_id is not None else 0
    rows: list[list[InlineKeyboardButton]] = []
    if settings.review_yandex_url:
        rows.append([InlineKeyboardButton(text="⭐ Я.Карты", url=settings.review_yandex_url)])
    else:
        rows.append([InlineKeyboardButton(text="⭐ Я.Карты", callback_data="review:no_yandex")])
    if settings.review_2gis_url:
        rows.append([InlineKeyboardButton(text="⭐ 2ГИС", url=settings.review_2gis_url)])
    else:
        rows.append([InlineKeyboardButton(text="⭐ 2ГИС", callback_data="review:no_2gis")])
    rows.append([InlineKeyboardButton(text="✍️ Оставить отзыв в чате", callback_data=f"review:chat:{lead_part}")])
    rows.append([InlineKeyboardButton(text="⚠️ Сообщить о проблеме", callback_data=f"problem:report:{lead_part}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def phone_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить номер телефона", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def remove_keyboard() -> ReplyKeyboardRemove:
    return ReplyKeyboardRemove()


def manager_done_only(lead_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏁 Заказ выполнен", callback_data=f"lead:{lead_id}:done")],
    ])


def manager_chat_actions(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Взять чат", callback_data=f"chat:{chat_id}:take")],
        [InlineKeyboardButton(text="❌ Закрыть чат", callback_data=f"chat:{chat_id}:close")],
    ])


# Тексты кнопок постоянного меню (reply-клавиатуры) в активном чате.
# Кнопки показываются один раз внизу экрана, а не под каждым сообщением.
CLIENT_CLOSE_CHAT_TEXT = "✅ Завершить чат"
CLIENT_MAIN_MENU_TEXT = "🏠 Главное меню"
MANAGER_MY_CHATS_TEXT = "📋 Мои чаты"
MANAGER_CLOSE_CHAT_TEXT = "✅ Закрыть текущий чат"


def client_chat_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=CLIENT_CLOSE_CHAT_TEXT), KeyboardButton(text=CLIENT_MAIN_MENU_TEXT)]],
        resize_keyboard=True,
        is_persistent=True,
    )


def manager_chat_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=MANAGER_MY_CHATS_TEXT), KeyboardButton(text=MANAGER_CLOSE_CHAT_TEXT)]],
        resize_keyboard=True,
        is_persistent=True,
    )


def manager_chat_switcher(chats: list[dict], current_chat_id: int | None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for chat in chats:
        chat_id = int(chat["id"])
        mark = "▶️" if chat_id == current_chat_id else "▫️"
        name = chat.get("client_full_name") or chat.get("client_username") or "клиент"
        rows.append([InlineKeyboardButton(text=f"{mark} Чат №{chat_id} — {name}", callback_data=f"chat:{chat_id}:switch")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def switch_to_chat_button(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"↩️ Ответить в чат №{chat_id}", callback_data=f"chat:{chat_id}:switch")],
    ])


def manager_problem_actions(problem_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Взять в работу", callback_data=f"problem:{problem_id}:take")],
        [InlineKeyboardButton(text="💬 Открыть чат с клиентом", callback_data=f"problem:{problem_id}:chat")],
        [InlineKeyboardButton(text="✅ Решено", callback_data=f"problem:{problem_id}:resolve")],
    ])


def extra_question_options(question_id: str, options_text: str, required: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    options = [item.strip() for item in options_text.replace(";", "\n").split("\n") if item.strip()]
    for index, option in enumerate(options):
        rows.append([InlineKeyboardButton(text=option, callback_data=f"q:{question_id}:{index}")])
    if not required:
        rows.append([InlineKeyboardButton(text="⏭ Пропустить", callback_data=f"q:{question_id}:skip")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
