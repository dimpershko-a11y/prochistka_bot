from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InputMediaDocument, InputMediaPhoto, InputMediaVideo, Message, User

from app.core.calculator import (
    ADDONS,
    TARIFFS,
    calculate_addons_for_service,
    calculate_cleaning,
    calculate_travel,
    format_money,
)
from app.core.catalog import CLEANING_CONTENTS, get_active_tariffs, get_addons_for_service, get_bot_text, get_extra_questions, get_info_page
from app.core.config import settings
from app.db.database import (
    close_chat_session,
    create_chat_session,
    get_active_chat_for_client,
    get_active_chat_for_manager,
    get_chat_session,
    get_latest_lead_phone,
    get_lead,
    is_manager_active,
    register_manager,
    save_chat_message,
    save_lead,
    take_chat_session,
    update_chat_last_message,
    update_lead_status,
)
from app.telegram_bot import keyboards as kb
from app.telegram_bot.states import ChatForm, OrderForm, ReviewForm

router = Router()

PAYMENTS_TEXT = """
💳 Способы оплаты PRO-CHISTKA:

• Наличные
• Перевод
• QR-код СБП
• Ссылка СБП
• Карта VISA / MasterCard / МИР
• Долями от Т-Банка
• Безналичный платёж для юридических лиц
""".strip()

TEMP_KEY = "_temp_bot_message_ids"


def price_text(value: int | None) -> str:
    if value is None:
        return "индивидуальный расчёт"
    return f"от {format_money(value)}"


def services_text() -> str:
    lines = [f"📋 Основные услуги {settings.company_name}:", ""]
    for tariff in get_active_tariffs().values():
        if tariff.price_per_m2 is None:
            lines.append(f"• {tariff.emoji} {tariff.title} — {tariff.note or 'индивидуальный расчёт'}")
        else:
            lines.append(
                f"• {tariff.emoji} {tariff.title} — от {tariff.price_per_m2} ₽/м², минимум {format_money(tariff.min_price)}"
            )
    footer = get_bot_text("services_footer")
    if footer:
        lines.extend(["", footer])
    return "\n".join(lines)


def hello_text() -> str:
    return get_bot_text("hello")


async def remember_temp(state: FSMContext, msg: Message | None) -> None:
    if not msg:
        return
    data = await state.get_data()
    ids = list(data.get(TEMP_KEY, []))
    ids.append(msg.message_id)
    await state.update_data(**{TEMP_KEY: ids[-30:]})


async def cleanup_temp(bot: Bot, chat_id: int, state: FSMContext) -> None:
    data = await state.get_data()
    ids = list(data.get(TEMP_KEY, []))
    for message_id in ids:
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramBadRequest:
            pass
    if ids:
        await state.update_data(**{TEMP_KEY: []})


async def answer_temp(message: Message, state: FSMContext, text: str, **kwargs) -> Message:
    msg = await message.answer(text, **kwargs)
    await remember_temp(state, msg)
    return msg


async def callback_answer_temp(callback: CallbackQuery, state: FSMContext, text: str, **kwargs) -> Message:
    msg = await callback.message.answer(text, **kwargs)
    await remember_temp(state, msg)
    return msg


def format_cleaning_content(service_key: str) -> str:
    content = CLEANING_CONTENTS[service_key]
    lines: list[str] = [content.title]

    if content.description:
        lines.extend(["", content.description])
    if content.included:
        lines.extend(["", "Что входит:", content.included])
    if content.not_included:
        lines.extend(["", "Не входит:", content.not_included])
    if content.extra:
        lines.extend(["", "Дополнительно можно добавить:", content.extra])
    if content.note:
        lines.extend(["", "Важно:", content.note])

    return "\n".join(lines)


def addons_text_from_keys(service_key: str, selected_addons: list[str]) -> str:
    addon_lines = []
    available = get_addons_for_service(service_key)
    for key in selected_addons:
        if key in available:
            addon = available[key]
            addon_lines.append(f"• {addon.title} — {addon.price} ₽/{addon.unit}")
    return "\n".join(addon_lines) if addon_lines else "Без дополнительных услуг"


def attachments_text(attachments: list[dict]) -> str:
    if not attachments:
        return "Не прикреплены"
    photos = sum(1 for item in attachments if item.get("type") == "photo")
    videos = sum(1 for item in attachments if item.get("type") == "video")
    docs = sum(1 for item in attachments if item.get("type") == "document")
    parts = []
    if photos:
        parts.append(f"фото: {photos}")
    if videos:
        parts.append(f"видео: {videos}")
    if docs:
        parts.append(f"файлы: {docs}")
    return ", ".join(parts) or f"{len(attachments)} файл(ов)"


def format_additional_answers(answers: list[dict] | None) -> str:
    if not answers:
        return "Нет"
    lines = []
    for item in answers:
        question = str(item.get("question", "")).strip()
        answer = str(item.get("answer", "")).strip() or "—"
        if question:
            lines.append(f"• {question}: {answer}")
    return "\n".join(lines) if lines else "Нет"


def question_options(question: dict) -> list[str]:
    return [item.strip() for item in str(question.get("options", "")).replace(";", "\n").split("\n") if item.strip()]


def user_to_fields(user: User | None) -> tuple[str, str, int | None]:
    if not user:
        return "", "не указан", None
    username = f"@{user.username}" if user.username else "не указан"
    return user.full_name, username, user.id


def build_lead_from_state(data: dict, user: User | None) -> tuple[dict, str, str]:
    service_key = data["service_key"]
    selected_addons = list(data.get("selected_addons", []))
    base_price, calc_note = calculate_cleaning(service_key, int(data["area_m2"]))
    addons_price = calculate_addons_for_service(service_key, selected_addons)
    travel_fee = int(data.get("travel_fee", 0))
    total_price = None if base_price is None else base_price + addons_price + travel_fee
    addons_text = addons_text_from_keys(service_key, selected_addons)
    attachments = list(data.get("attachments", []))

    full_name, username, user_id = user_to_fields(user)
    lead = {
        "messenger": "Telegram",
        "user_id": user_id,
        "username": username,
        "full_name": full_name,
        "phone": data.get("phone"),
        "object_type": data.get("object_type"),
        "service_key": service_key,
        "service_type": data.get("service_type"),
        "area_m2": data.get("area_m2"),
        "addons": addons_text,
        "desired_date": data.get("desired_date"),
        "address": data.get("address"),
        "travel": data.get("travel_label"),
        "comment": data.get("comment"),
        "total_price": total_price,
        "attachments": attachments,
        "extra_answers": list(data.get("extra_answers", [])),
        "status": "new",
    }
    return lead, calc_note, addons_text


def format_preliminary_text(lead: dict, addons_text: str) -> str:
    return (
        f"✅ Предварительный расчёт {settings.company_name}\n\n"
        f"Объект: {lead['object_type']}\n"
        f"Тип уборки: {lead['service_type']}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Доп. услуги:\n{addons_text}\n"
        f"Дата: {lead['desired_date']}\n"
        f"Адрес / район: {lead['address']}\n"
        f"Выезд: {lead['travel']}\n"
        f"Телефон: {lead['phone']}\n"
        f"Доп. вопросы:\n{format_additional_answers(lead.get('extra_answers'))}\n"
        f"Фото/видео: {attachments_text(lead.get('attachments', []))}\n\n"
        f"Предварительная стоимость: {price_text(lead['total_price'])}\n\n"
        "Итоговая стоимость может измениться после уточнения загрязнений, состава работ и особенностей объекта.\n\n"
        "Отправить заявку менеджеру?"
    )


def format_client_accepted_text(lead: dict, addons_text: str) -> str:
    return (
        "Спасибо! Заявка отправлена.\n\n"
        f"Ваш расчёт:\n"
        f"Объект: {lead['object_type']}\n"
        f"Тип уборки: {lead['service_type']}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Доп. услуги:\n{addons_text}\n"
        f"Дата: {lead['desired_date']}\n"
        f"Адрес / район: {lead['address']}\n"
        f"Выезд: {lead['travel']}\n"
        f"Доп. вопросы:\n{format_additional_answers(lead.get('extra_answers'))}\n"
        f"Фото/видео: {attachments_text(lead.get('attachments', []))}\n\n"
        f"Предварительная стоимость: {price_text(lead['total_price'])}\n\n"
        f"{get_bot_text('order_sent')}"
    )


def format_manager_text(lead_id: int, lead: dict, calc_note: str, addons_text: str) -> str:
    return (
        f"🆕 Новая заявка {settings.company_name} №{lead_id}\n\n"
        f"Клиент: {lead['full_name']}\n"
        f"Username: {lead['username']}\n"
        f"Телефон: {lead['phone']}\n"
        f"Telegram ID клиента: {lead.get('user_id') or 'не указан'}\n"
        f"Мессенджер: Telegram\n\n"
        f"Объект: {lead['object_type']}\n"
        f"Тип уборки: {lead['service_type']}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Расчёт: {calc_note}\n"
        f"Дата: {lead['desired_date']}\n"
        f"Адрес / район: {lead['address']}\n"
        f"Выезд: {lead['travel']}\n\n"
        f"Дополнительные услуги:\n{addons_text}\n\n"
        f"Фото/видео: {attachments_text(lead.get('attachments', []))}\n\n"
        f"Предварительная стоимость: {price_text(lead['total_price'])}\n\n"
        f"Комментарий клиента:\n{lead['comment'] or 'Нет'}"
    )


def manager_send_kwargs() -> dict:
    send_kwargs: dict = {}
    if settings.manager_thread_id:
        send_kwargs["message_thread_id"] = settings.manager_thread_id
    return send_kwargs


def message_file_info(message: Message) -> tuple[str | None, str | None]:
    if message.photo:
        return "photo", message.photo[-1].file_id
    if message.video:
        return "video", message.video.file_id
    if message.document:
        return "document", message.document.file_id
    return None, None


def chat_message_summary(message: Message) -> str:
    text = (message.text or message.caption or "").strip()
    if message.photo:
        return text or "[фото]"
    if message.video:
        return text or "[видео]"
    if message.document:
        filename = message.document.file_name or "файл"
        return text or f"[файл: {filename}]"
    return text or "[сообщение без текста]"


def format_new_chat_for_managers(chat_id: int, session: dict, first_message: str) -> str:
    return (
        f"💬 Новый чат с клиентом №{chat_id}\n\n"
        f"Клиент: {session.get('client_full_name') or 'не указан'}\n"
        f"Username: {session.get('client_username') or 'не указан'}\n"
        f"Телефон: {session.get('client_phone') or 'не указан'}\n"
        f"Telegram ID клиента: {session.get('client_user_id')}\n\n"
        f"Сообщение:\n{first_message}"
    )


def format_chat_for_manager_private(chat_id: int, session: dict) -> str:
    return (
        f"Вы подключились к чату №{chat_id}.\n\n"
        f"Клиент: {session.get('client_full_name') or 'не указан'}\n"
        f"Username: {session.get('client_username') or 'не указан'}\n"
        f"Телефон: {session.get('client_phone') or 'не указан'}\n\n"
        f"Первое сообщение:\n{session.get('first_message') or 'не указано'}\n\n"
        "Напишите ответ в этот чат — бот отправит его клиенту."
    )


async def copy_message_to_manager_group(bot: Bot, message: Message) -> None:
    if not settings.manager_chat_id:
        return
    try:
        await bot.copy_message(
            chat_id=settings.manager_chat_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
            **manager_send_kwargs(),
        )
    except TelegramBadRequest:
        pass


async def send_client_message_to_manager(bot: Bot, session: dict, message: Message) -> None:
    chat_id = int(session['id'])
    summary = chat_message_summary(message)
    attachment_type, file_id = message_file_info(message)
    await save_chat_message(chat_id, "client", message.from_user.id if message.from_user else None, summary, attachment_type, file_id)
    await update_chat_last_message(chat_id, summary)

    manager_user_id = session.get("manager_user_id")
    if session.get("status") == "in_work" and manager_user_id:
        header = f"💬 Сообщение от клиента по чату №{chat_id}:"
        try:
            if message.text:
                await bot.send_message(manager_user_id, f"{header}\n\n{message.text}", reply_markup=kb.manager_private_chat_actions(chat_id))
            elif message.photo:
                await bot.send_photo(manager_user_id, message.photo[-1].file_id, caption=f"{header}\n\n{message.caption or ''}".strip(), reply_markup=kb.manager_private_chat_actions(chat_id))
            elif message.video:
                await bot.send_video(manager_user_id, message.video.file_id, caption=f"{header}\n\n{message.caption or ''}".strip(), reply_markup=kb.manager_private_chat_actions(chat_id))
            elif message.document:
                await bot.send_document(manager_user_id, message.document.file_id, caption=f"{header}\n\n{message.caption or ''}".strip(), reply_markup=kb.manager_private_chat_actions(chat_id))
            else:
                await bot.send_message(manager_user_id, f"{header}\n\n{summary}", reply_markup=kb.manager_private_chat_actions(chat_id))
        except TelegramBadRequest:
            if settings.manager_chat_id:
                await bot.send_message(settings.manager_chat_id, f"⚠️ Не удалось отправить сообщение назначенному менеджеру по чату №{chat_id}.\n\n{summary}", **manager_send_kwargs())
    else:
        if settings.manager_chat_id:
            text = (
                f"💬 Новое сообщение в непринятом чате №{chat_id}\n\n"
                f"Клиент: {session.get('client_full_name') or 'не указан'}\n"
                f"Username: {session.get('client_username') or 'не указан'}\n\n"
                f"Сообщение:\n{summary}"
            )
            await bot.send_message(settings.manager_chat_id, text, reply_markup=kb.manager_chat_actions(chat_id), **manager_send_kwargs())
            if not message.text:
                await copy_message_to_manager_group(bot, message)


async def send_manager_message_to_client(bot: Bot, session: dict, message: Message) -> None:
    chat_id = int(session['id'])
    client_user_id = int(session['client_user_id'])
    summary = chat_message_summary(message)
    attachment_type, file_id = message_file_info(message)
    await save_chat_message(chat_id, "manager", message.from_user.id if message.from_user else None, summary, attachment_type, file_id)
    await update_chat_last_message(chat_id, summary)

    prefix = "Менеджер PRO-CHISTKA:"
    if message.text:
        await bot.send_message(client_user_id, f"{prefix}\n{message.text}", reply_markup=kb.client_chat_actions(chat_id))
    elif message.photo:
        await bot.send_photo(client_user_id, message.photo[-1].file_id, caption=f"{prefix}\n{message.caption or ''}".strip(), reply_markup=kb.client_chat_actions(chat_id))
    elif message.video:
        await bot.send_video(client_user_id, message.video.file_id, caption=f"{prefix}\n{message.caption or ''}".strip(), reply_markup=kb.client_chat_actions(chat_id))
    elif message.document:
        await bot.send_document(client_user_id, message.document.file_id, caption=f"{prefix}\n{message.caption or ''}".strip(), reply_markup=kb.client_chat_actions(chat_id))
    else:
        await bot.send_message(client_user_id, f"{prefix}\n{summary}", reply_markup=kb.client_chat_actions(chat_id))


CAPTION_LIMIT = 1024


def _media_group_item(item: dict, caption: str | None = None):
    item_type = item.get("type")
    file_id = item.get("file_id")
    if item_type == "photo":
        return InputMediaPhoto(media=file_id, caption=caption)
    if item_type == "video":
        return InputMediaVideo(media=file_id, caption=caption)
    if item_type == "document":
        return InputMediaDocument(media=file_id, caption=caption)
    return None


async def send_single_attachment(bot: Bot, item: dict, caption: str, lead_id: int, with_actions: bool = False) -> bool:
    if not settings.manager_chat_id:
        return False
    kwargs = manager_send_kwargs()
    reply_markup = kb.manager_lead_actions(lead_id) if with_actions else None
    try:
        if item.get("type") == "photo":
            await bot.send_photo(settings.manager_chat_id, item["file_id"], caption=caption, reply_markup=reply_markup, **kwargs)
            return True
        if item.get("type") == "video":
            await bot.send_video(settings.manager_chat_id, item["file_id"], caption=caption, reply_markup=reply_markup, **kwargs)
            return True
        if item.get("type") == "document":
            await bot.send_document(settings.manager_chat_id, item["file_id"], caption=caption, reply_markup=reply_markup, **kwargs)
            return True
    except TelegramBadRequest:
        return False
    return False


async def send_manager_lead(bot: Bot, lead_id: int, lead: dict, manager_text: str) -> None:
    """Отправляет заявку менеджеру: один файл — вместе с анкетой, несколько — альбомом + анкета."""
    if not settings.manager_chat_id:
        return

    attachments = list(lead.get("attachments", []))
    kwargs = manager_send_kwargs()

    if not attachments:
        await bot.send_message(settings.manager_chat_id, manager_text, reply_markup=kb.manager_lead_actions(lead_id), **kwargs)
        return

    # Если файл один и текст анкеты помещается в caption, отправляем всё одним сообщением: файл + анкета + кнопки.
    if len(attachments) == 1 and len(manager_text) <= CAPTION_LIMIT:
        sent = await send_single_attachment(bot, attachments[0], manager_text, lead_id, with_actions=True)
        if sent:
            return

    # Если файлов несколько, сначала отправляем файлы рядом с заявкой.
    media_items = []
    for index, item in enumerate(attachments, start=1):
        caption = f"Фото/видео к заявке №{lead_id}" if index == 1 else None
        media = _media_group_item(item, caption=caption)
        if media is not None:
            media_items.append(media)

    if len(media_items) >= 2:
        try:
            await bot.send_media_group(settings.manager_chat_id, media_items[:10], **kwargs)
        except TelegramBadRequest:
            for index, item in enumerate(attachments, start=1):
                await send_single_attachment(bot, item, f"Файл {index} к заявке №{lead_id}", lead_id, with_actions=False)
    else:
        for index, item in enumerate(attachments, start=1):
            await send_single_attachment(bot, item, f"Файл {index} к заявке №{lead_id}", lead_id, with_actions=False)

    # Анкета с кнопками всегда отправляется отдельным сообщением, если не удалось отправить один файл с полной анкетой.
    await bot.send_message(settings.manager_chat_id, manager_text, reply_markup=kb.manager_lead_actions(lead_id), **kwargs)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot) -> None:
    await cleanup_temp(bot, message.chat.id, state)
    await state.clear()
    await message.answer(hello_text(), reply_markup=kb.main_menu())


def format_chat_id_message(message: Message) -> str:
    thread_id = getattr(message, "message_thread_id", None)
    chat_title = message.chat.title or message.chat.full_name or "без названия"
    lines = [
        "✅ Бот видит этот чат.",
        "",
        f"chat_id: <code>{message.chat.id}</code>",
        f"тип чата: <code>{message.chat.type}</code>",
        f"название: <code>{chat_title}</code>",
    ]
    if thread_id is not None:
        lines.append(f"message_thread_id: <code>{thread_id}</code>")
    lines.extend([
        "",
        "Для .env используй:",
        f"<code>MANAGER_CHAT_ID={message.chat.id}</code>",
    ])
    if thread_id is not None:
        lines.append(f"<code>MANAGER_THREAD_ID={thread_id}</code>")
    return "\n".join(lines)


@router.message(Command("ping"))
async def cmd_ping(message: Message) -> None:
    await message.answer("pong ✅ Бот работает и получает сообщения.")


@router.message(Command("chatid", "id", "chat_id"))
async def cmd_chat_id(message: Message) -> None:
    await message.answer(format_chat_id_message(message))


@router.message(Command("myid"))
async def cmd_myid(message: Message) -> None:
    full_name, username, user_id = user_to_fields(message.from_user)
    await message.answer(
        "Ваш Telegram ID для раздела менеджеров:\n\n"
        f"<code>{user_id}</code>\n\n"
        f"Имя: {full_name}\n"
        f"Username: {username}"
    )


@router.message(lambda message: (message.text or "").strip().lower() in {"chatid", "id", "chat_id", "чатid", "чат id", "айди"})
async def text_chat_id(message: Message) -> None:
    await message.answer(format_chat_id_message(message))


@router.callback_query(F.data == "menu:start")
async def show_start_menu(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await cleanup_temp(bot, callback.message.chat.id, state)
    await state.clear()
    await callback.message.answer(hello_text(), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:services")
async def show_services(callback: CallbackQuery) -> None:
    await callback.message.answer(services_text(), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:contents")
async def show_contents_menu(callback: CallbackQuery) -> None:
    await callback.message.answer("Выберите тип уборки:", reply_markup=kb.cleaning_content_menu())
    await callback.answer()


@router.callback_query(F.data.startswith("content:"))
async def show_cleaning_content(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    service_key = parts[1]
    source = parts[2] if len(parts) > 2 else "menu"
    if service_key not in CLEANING_CONTENTS:
        await callback.answer("Состав работ не найден", show_alert=True)
        return

    if source == "calc":
        await state.set_state(OrderForm.area)
        await callback_answer_temp(callback, state, format_cleaning_content(service_key), reply_markup=kb.after_calc_content())
    else:
        await callback.message.answer(format_cleaning_content(service_key), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:payments")
async def show_payments(callback: CallbackQuery) -> None:
    await callback.message.answer(get_bot_text("payments"), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:business")
async def show_business(callback: CallbackQuery) -> None:
    await callback.message.answer(get_bot_text("business"), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:contact")
async def show_contact(callback: CallbackQuery) -> None:
    await callback.message.answer(get_bot_text("contact"), reply_markup=kb.main_menu())
    await callback.answer()


@router.callback_query(F.data == "menu:chat")
async def start_manager_chat(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user:
        await callback.answer("Не удалось определить пользователя", show_alert=True)
        return
    active = await get_active_chat_for_client(callback.from_user.id)
    if active:
        await callback.message.answer(
            f"У вас уже открыт чат №{active['id']}. Напишите сообщение сюда — мы передадим его менеджеру.",
            reply_markup=kb.client_chat_actions(int(active['id'])),
        )
        await callback.answer()
        return
    await state.clear()
    await state.set_state(ChatForm.first_message)
    await callback.message.answer(get_bot_text("chat_start"))
    await callback.answer()


@router.message(ChatForm.first_message)
async def receive_first_chat_message(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.from_user:
        await message.answer("Не удалось определить пользователя. Нажмите /start и попробуйте снова.")
        await state.clear()
        return
    summary = chat_message_summary(message)
    full_name, username, user_id = user_to_fields(message.from_user)
    phone = await get_latest_lead_phone(user_id)
    chat_id = await create_chat_session(user_id, full_name, username, phone, summary)
    attachment_type, file_id = message_file_info(message)
    await save_chat_message(chat_id, "client", user_id, summary, attachment_type, file_id)
    session = await get_chat_session(chat_id)

    if settings.manager_chat_id and session:
        await bot.send_message(
            settings.manager_chat_id,
            format_new_chat_for_managers(chat_id, session, summary),
            reply_markup=kb.manager_chat_actions(chat_id),
            **manager_send_kwargs(),
        )
        if not message.text:
            await copy_message_to_manager_group(bot, message)

    await message.answer(get_bot_text("chat_wait"), reply_markup=kb.client_chat_actions(chat_id))
    await state.clear()


@router.callback_query(F.data.startswith("page:"))
async def show_info_page(callback: CallbackQuery, bot: Bot) -> None:
    page_key = callback.data.split(":", 1)[1]
    page = get_info_page(page_key)
    if not page:
        await callback.answer("Страница не найдена", show_alert=True)
        return
    text = page.get("text") or page.get("title") or "Информация"
    await callback.message.answer(text, reply_markup=kb.main_menu())
    for file_item in page.get("files", []):
        path = file_item.get("path")
        filename = file_item.get("filename") or "file"
        if not path:
            continue
        try:
            await bot.send_document(callback.message.chat.id, FSInputFile(path, filename=filename))
        except TelegramBadRequest:
            await callback.message.answer(f"Не удалось отправить файл: {filename}")
    await callback.answer()


@router.callback_query(F.data == "menu:calc")
async def start_calc(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await cleanup_temp(bot, callback.message.chat.id, state)
    await state.clear()
    await state.set_state(OrderForm.object_type)
    await callback_answer_temp(callback, state, "Что нужно убрать?", reply_markup=kb.object_types())
    await callback.answer()


@router.callback_query(OrderForm.object_type, F.data.startswith("obj:"))
async def choose_object(callback: CallbackQuery, state: FSMContext) -> None:
    object_type = callback.data.split(":", 1)[1]
    await state.update_data(object_type=object_type)
    await state.set_state(OrderForm.service_type)
    await callback_answer_temp(callback, state, "Выберите тип уборки:", reply_markup=kb.services())
    await callback.answer()


@router.callback_query(OrderForm.service_type, F.data.startswith("srv:"))
async def choose_service(callback: CallbackQuery, state: FSMContext) -> None:
    service_key = callback.data.split(":", 1)[1]
    if service_key not in TARIFFS:
        await callback.answer("Этот вид уборки сейчас недоступен", show_alert=True)
        return
    tariff = TARIFFS[service_key]
    await state.update_data(service_key=service_key, service_type=tariff.title)
    await state.set_state(OrderForm.area)
    await callback_answer_temp(
        callback,
        state,
        f"Вы выбрали: {tariff.title}\n\n"
        "Можно посмотреть, что входит в этот тип уборки, или сразу продолжить расчёт.",
        reply_markup=kb.after_service_selected(service_key),
    )
    await callback.answer()


@router.callback_query(OrderForm.area, F.data == "calc:ask_area")
async def ask_area(callback: CallbackQuery, state: FSMContext) -> None:
    await callback_answer_temp(callback, state, "Укажите площадь помещения в м². Например: 65")
    await callback.answer()


@router.message(OrderForm.area)
async def enter_area(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip().replace(",", ".")
    try:
        area = int(float(text))
        if area <= 0 or area > 100000:
            raise ValueError
    except ValueError:
        await answer_temp(message, state, "Введите площадь числом. Например: 65")
        return

    data = await state.get_data()
    service_key = data.get("service_key")
    await state.update_data(area_m2=area, selected_addons=[])
    await state.set_state(OrderForm.addons)
    await answer_temp(message, state, "Нужны дополнительные услуги? Можно выбрать несколько вариантов.", reply_markup=kb.addons(service_key, []))


@router.callback_query(OrderForm.addons, F.data.startswith("add:"))
async def choose_addons(callback: CallbackQuery, state: FSMContext) -> None:
    action = callback.data.split(":", 1)[1]
    data = await state.get_data()
    service_key = data.get("service_key")
    selected = list(data.get("selected_addons", []))
    available = get_addons_for_service(service_key)

    if action == "done":
        await state.set_state(OrderForm.date)
        await callback_answer_temp(callback, state, "Когда нужна уборка?", reply_markup=kb.dates())
        await callback.answer()
        return

    if action == "none":
        selected = []
        await state.update_data(selected_addons=selected)
        await state.set_state(OrderForm.date)
        await callback_answer_temp(callback, state, "Когда нужна уборка?", reply_markup=kb.dates())
        await callback.answer()
        return

    if action in selected:
        selected.remove(action)
    elif action in available:
        selected.append(action)

    await state.update_data(selected_addons=selected)
    await callback.message.edit_reply_markup(reply_markup=kb.addons(service_key, selected))
    await callback.answer("Выбор обновлён")


@router.callback_query(OrderForm.date, F.data.startswith("date:"))
async def choose_date(callback: CallbackQuery, state: FSMContext) -> None:
    date_value = callback.data.split(":", 1)[1]
    if date_value == "custom":
        await state.set_state(OrderForm.custom_date)
        await callback_answer_temp(callback, state, "Введите желаемую дату уборки. Например: 12 июня после 10:00")
    else:
        await state.update_data(desired_date=date_value)
        await state.set_state(OrderForm.address)
        await callback_answer_temp(callback, state, "Укажите адрес или район уборки. Например: Приморский район, Комендантский проспект.")
    await callback.answer()


@router.message(OrderForm.custom_date)
async def enter_custom_date(message: Message, state: FSMContext) -> None:
    await state.update_data(desired_date=(message.text or "").strip())
    await state.set_state(OrderForm.address)
    await answer_temp(message, state, "Укажите адрес или район уборки. Например: Приморский район, Комендантский проспект.")


@router.message(OrderForm.address)
async def enter_address(message: Message, state: FSMContext) -> None:
    await state.update_data(address=(message.text or "").strip())
    await state.set_state(OrderForm.travel)
    await answer_temp(message, state, "Объект находится:", reply_markup=kb.travel())


@router.callback_query(OrderForm.travel, F.data.startswith("travel:"))
async def choose_travel(callback: CallbackQuery, state: FSMContext) -> None:
    travel_key = callback.data.split(":", 1)[1]
    if travel_key == "far":
        await state.update_data(travel_key=travel_key)
        await state.set_state(OrderForm.travel_km)
        await callback_answer_temp(callback, state, "Сколько километров от КАД? Например: 25")
    else:
        travel_fee, travel_label = calculate_travel(travel_key)
        await state.update_data(travel_key=travel_key, travel_fee=travel_fee, travel_label=travel_label)
        await state.set_state(OrderForm.contact)
        await callback_answer_temp(callback, state, "Оставьте номер телефона для расчёта и подготовки заявки.", reply_markup=kb.phone_keyboard())
    await callback.answer()


@router.message(OrderForm.travel_km)
async def enter_travel_km(message: Message, state: FSMContext) -> None:
    try:
        km = int(float((message.text or "").strip().replace(",", ".")))
        if km <= 15:
            raise ValueError
    except ValueError:
        await answer_temp(message, state, "Введите расстояние числом больше 15. Например: 25")
        return

    travel_fee, travel_label = calculate_travel("far", km)
    await state.update_data(travel_km=km, travel_fee=travel_fee, travel_label=travel_label)
    await state.set_state(OrderForm.contact)
    await answer_temp(message, state, "Оставьте номер телефона для расчёта и подготовки заявки.", reply_markup=kb.phone_keyboard())


@router.message(OrderForm.contact)
async def enter_contact(message: Message, state: FSMContext) -> None:
    phone = None
    if message.contact and message.contact.phone_number:
        phone = message.contact.phone_number
    elif message.text:
        phone = message.text.strip()

    if not phone:
        await answer_temp(message, state, "Отправьте контакт кнопкой или введите номер телефона текстом.")
        return

    await state.update_data(phone=phone)
    await state.set_state(OrderForm.comment)
    await answer_temp(
        message,
        state,
        "Добавьте комментарий к заявке: что важно учесть, особенности объекта, пожелания.\n\n"
        "Если комментария нет, напишите: нет",
        reply_markup=kb.remove_keyboard(),
    )


@router.message(OrderForm.comment)
async def enter_comment(message: Message, state: FSMContext) -> None:
    comment = (message.text or "").strip()
    await state.update_data(comment="" if comment.lower() == "нет" else comment, attachments=[], extra_answers=[], extra_question_index=0)
    await ask_next_extra_question_or_attachments(message, state)


async def start_attachments_step(message: Message, state: FSMContext) -> None:
    await state.set_state(OrderForm.attachments)
    await answer_temp(
        message,
        state,
        "Хотите прикрепить фото или видео объекта?\n\n"
        "Можно отправить до 5 файлов: фото, видео или документ. Если файлов нет — нажмите “Пропустить”.",
        reply_markup=kb.attachments_menu(0),
    )


async def ask_next_extra_question_or_attachments(message: Message, state: FSMContext) -> None:
    questions = get_extra_questions(include_hidden=False)
    data = await state.get_data()
    index = int(data.get("extra_question_index", 0))
    if index >= len(questions):
        await start_attachments_step(message, state)
        return
    question = questions[index]
    await state.set_state(OrderForm.extra_question)
    await state.update_data(current_extra_question=question)
    text = question["question"]
    if question.get("answer_type") == "buttons" and question.get("options"):
        await answer_temp(message, state, text, reply_markup=kb.extra_question_options(question["id"], question.get("options", ""), bool(question.get("required"))))
    else:
        suffix = "" if question.get("required") else "\n\nЕсли хотите пропустить, напишите: пропустить"
        await answer_temp(message, state, text + suffix)


async def save_extra_answer_and_continue(message: Message, state: FSMContext, answer: str) -> None:
    data = await state.get_data()
    question = data.get("current_extra_question") or {}
    answers = list(data.get("extra_answers", []))
    if answer != "__skip__":
        answers.append({"id": question.get("id"), "question": question.get("question"), "answer": answer})
    await state.update_data(extra_answers=answers, extra_question_index=int(data.get("extra_question_index", 0)) + 1)
    await ask_next_extra_question_or_attachments(message, state)


@router.message(OrderForm.extra_question)
async def answer_extra_question_text(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    question = data.get("current_extra_question") or {}
    text = (message.text or "").strip()
    if not text:
        await answer_temp(message, state, "Ответьте текстом.")
        return
    if not question.get("required") and text.lower() in {"пропустить", "нет", "-", "далее"}:
        await save_extra_answer_and_continue(message, state, "__skip__")
        return
    await save_extra_answer_and_continue(message, state, text)


@router.callback_query(OrderForm.extra_question, F.data.startswith("q:"))
async def answer_extra_question_button(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    question = data.get("current_extra_question") or {}
    parts = callback.data.split(":", 2)
    value = parts[2] if len(parts) > 2 else "skip"
    if value == "skip":
        await save_extra_answer_and_continue(callback.message, state, "__skip__")
        await callback.answer("Пропущено")
        return
    options = question_options(question)
    try:
        answer = options[int(value)]
    except (ValueError, IndexError):
        answer = value
    await save_extra_answer_and_continue(callback.message, state, answer)
    await callback.answer("Ответ сохранён")


@router.message(OrderForm.attachments, F.photo | F.video | F.document)
async def receive_attachment(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    attachments = list(data.get("attachments", []))
    if len(attachments) >= 5:
        await answer_temp(message, state, "Можно прикрепить максимум 5 файлов. Нажмите “Готово” или “Пропустить”.", reply_markup=kb.attachments_menu(len(attachments)))
        return

    item: dict = {"type": "document", "file_id": ""}
    if message.photo:
        item = {"type": "photo", "file_id": message.photo[-1].file_id}
    elif message.video:
        item = {"type": "video", "file_id": message.video.file_id}
    elif message.document:
        item = {"type": "document", "file_id": message.document.file_id, "filename": message.document.file_name or "file"}
    attachments.append(item)
    await state.update_data(attachments=attachments)
    await answer_temp(message, state, f"Файл добавлен. Сейчас прикреплено: {len(attachments)} из 5.", reply_markup=kb.attachments_menu(len(attachments)))


@router.message(OrderForm.attachments)
async def attachment_text_fallback(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip().lower()
    if text in {"нет", "пропустить", "готово", "далее"}:
        await finalize_preliminary(message, state, bot, message.from_user)
        return
    data = await state.get_data()
    count = len(data.get("attachments", []))
    await answer_temp(message, state, "Отправьте фото/видео файлом или нажмите “Готово” / “Пропустить”.", reply_markup=kb.attachments_menu(count))


@router.callback_query(OrderForm.attachments, F.data.startswith("attach:"))
async def attachments_done(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await finalize_preliminary(callback.message, state, bot, callback.from_user)
    await callback.answer()


async def finalize_preliminary(message: Message, state: FSMContext, bot: Bot, user: User | None) -> None:
    data = await state.get_data()
    lead, calc_note, addons_text = build_lead_from_state(data, user)
    await state.update_data(pending_lead=lead, pending_calc_note=calc_note, pending_addons_text=addons_text)
    await state.set_state(OrderForm.confirm)
    await cleanup_temp(bot, message.chat.id, state)
    # Предварительный расчёт не удаляем — это финальное полезное сообщение для клиента.
    await message.answer(format_preliminary_text(lead, addons_text), reply_markup=kb.confirm_order())


@router.callback_query(OrderForm.confirm, F.data == "order:send")
async def confirm_order(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    lead = data.get("pending_lead")
    calc_note = data.get("pending_calc_note", "")
    addons_text = data.get("pending_addons_text", lead.get("addons", "") if lead else "")

    if not lead:
        await callback.message.answer("Не удалось найти данные заявки. Пожалуйста, рассчитайте уборку заново.", reply_markup=kb.main_menu())
        await state.clear()
        await callback.answer()
        return

    lead_id = await save_lead(lead)
    manager_text = format_manager_text(lead_id, lead, calc_note, addons_text)

    if settings.manager_chat_id:
        await send_manager_lead(bot, lead_id, lead, manager_text)
    else:
        await callback.message.answer("⚠️ MANAGER_CHAT_ID не настроен, заявка сохранена только в базе.")

    await callback.message.answer(format_client_accepted_text(lead, addons_text), reply_markup=kb.main_menu())
    await state.clear()
    await callback.answer("Заявка отправлена")


@router.callback_query(OrderForm.confirm, F.data == "order:cancel")
async def cancel_order(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer(get_bot_text("order_cancelled"), reply_markup=kb.after_cancel_order())
    await callback.answer("Заявка не отправлена")


@router.callback_query(F.data.startswith("lead:"))
async def manager_lead_action(callback: CallbackQuery, bot: Bot, state: FSMContext) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    lead_id = int(parts[1])
    action = parts[2]

    # Только активные менеджеры могут менять статус заявки (как и для кнопки "Взять чат").
    full_name, username, manager_user_id = user_to_fields(callback.from_user)
    if not manager_user_id:
        await callback.answer("Не удалось определить менеджера", show_alert=True)
        return
    if await is_manager_active(manager_user_id) is False:
        await callback.answer("Этот менеджер отключён в админке", show_alert=True)
        return
    await register_manager(manager_user_id, full_name, username)

    lead = await get_lead(lead_id)
    if not lead:
        await callback.answer("Заявка не найдена", show_alert=True)
        return

    if action == "work":
        await update_lead_status(lead_id, "in_work")
        await callback.message.reply(f"✅ Заявка №{lead_id} взята в работу.")
        await callback.answer("Статус обновлён")
        return

    if action == "cancel":
        await update_lead_status(lead_id, "cancelled")
        user_id = lead.get("user_id")
        if user_id:
            try:
                await bot.send_message(user_id, "Заявка отменена. Если вопрос актуален — напишите менеджеру или рассчитайте уборку заново.", reply_markup=kb.main_menu())
            except TelegramBadRequest:
                pass
        await callback.message.reply(f"❌ Заявка №{lead_id} отмечена как отменённая.")
        await callback.answer("Статус обновлён")
        return

    if action == "done":
        await update_lead_status(lead_id, "done")
        user_id = lead.get("user_id")
        if not user_id:
            await callback.answer("У заявки нет Telegram ID клиента — отзыв отправить нельзя", show_alert=True)
            return
        try:
            await bot.send_message(
                user_id,
                get_bot_text("review_request"),
                reply_markup=kb.review_buttons(),
            )
            await callback.message.reply(f"🏁 Заявка №{lead_id} отмечена как выполненная. Клиенту отправлен запрос отзыва.")
            await callback.answer("Запрос отзыва отправлен")
        except TelegramBadRequest:
            await callback.answer("Не удалось отправить клиенту запрос отзыва", show_alert=True)


@router.callback_query(F.data.startswith("chat:"))
async def manager_chat_action(callback: CallbackQuery, bot: Bot) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    chat_id = int(parts[1])
    action = parts[2]
    session = await get_chat_session(chat_id)
    if not session:
        await callback.answer("Чат не найден", show_alert=True)
        return

    if action == "take":
        full_name, username, manager_user_id = user_to_fields(callback.from_user)
        if not manager_user_id:
            await callback.answer("Не удалось определить менеджера", show_alert=True)
            return
        active = await is_manager_active(manager_user_id)
        if active is False:
            await callback.answer("Этот менеджер отключён в админке", show_alert=True)
            return
        try:
            await bot.send_message(
                manager_user_id,
                format_chat_for_manager_private(chat_id, session),
                reply_markup=kb.manager_private_chat_actions(chat_id),
            )
        except TelegramBadRequest:
            await callback.answer("Сначала откройте этого бота в личке и нажмите /start", show_alert=True)
            return
        ok = await take_chat_session(chat_id, manager_user_id, full_name, username)
        if not ok:
            current = await get_chat_session(chat_id)
            taken_by = current.get("manager_full_name") if current else "другой менеджер"
            await callback.answer(f"Чат уже взят: {taken_by}", show_alert=True)
            return
        await register_manager(manager_user_id, full_name, username)
        await callback.message.reply(f"👤 Чат №{chat_id} взял в работу: {full_name}")
        try:
            await bot.send_message(
                int(session["client_user_id"]),
                "Менеджер подключился к чату. Можете продолжать переписку здесь.",
                reply_markup=kb.client_chat_actions(chat_id),
            )
        except TelegramBadRequest:
            pass
        await callback.answer("Чат взят в работу")
        return

    if action in {"close", "client_close"}:
        closed = await close_chat_session(chat_id)
        if not closed:
            await callback.answer("Чат не найден", show_alert=True)
            return
        client_id = int(closed["client_user_id"])
        manager_id = closed.get("manager_user_id")
        if action == "client_close":
            await callback.message.answer("Чат завершён. Если появятся вопросы — напишите нам снова.", reply_markup=kb.main_menu())
        else:
            try:
                await bot.send_message(client_id, "Диалог с менеджером завершён. Если появятся дополнительные вопросы, вы можете снова написать нам в бот.", reply_markup=kb.main_menu())
            except TelegramBadRequest:
                pass
        if manager_id:
            try:
                await bot.send_message(manager_id, f"✅ Чат №{chat_id} закрыт.")
            except TelegramBadRequest:
                pass
        if settings.manager_chat_id:
            await bot.send_message(settings.manager_chat_id, f"✅ Чат №{chat_id} закрыт.", **manager_send_kwargs())
        await callback.answer("Чат закрыт")
        return

    await callback.answer("Неизвестное действие", show_alert=True)


@router.message(F.chat.type == "private")
async def route_private_chat_message(message: Message, bot: Bot, state: FSMContext) -> None:
    if not message.from_user:
        return

    manager_session = await get_active_chat_for_manager(message.from_user.id)
    if manager_session:
        try:
            await send_manager_message_to_client(bot, manager_session, message)
            await message.answer("✅ Ответ отправлен клиенту.", reply_markup=kb.manager_private_chat_actions(int(manager_session['id'])))
        except TelegramBadRequest:
            await message.answer("Не удалось отправить ответ клиенту. Возможно, клиент заблокировал бота.")
        return

    client_session = await get_active_chat_for_client(message.from_user.id)
    if client_session:
        await send_client_message_to_manager(bot, client_session, message)
        await message.answer("✅ Сообщение передано менеджеру.", reply_markup=kb.client_chat_actions(int(client_session['id'])))
        return


@router.callback_query(F.data.startswith("review:no_"))
async def review_link_missing(callback: CallbackQuery) -> None:
    await callback.answer("Ссылка на эту площадку пока не настроена в .env", show_alert=True)


@router.callback_query(F.data == "review:chat")
async def review_in_chat(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ReviewForm.text)
    await callback.message.answer("Напишите отзыв одним сообщением. Мы передадим его менеджеру PRO-CHISTKA.")
    await callback.answer()


@router.message(ReviewForm.text)
async def receive_review_text(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Отправьте отзыв текстом одним сообщением.")
        return
    full_name, username, user_id = user_to_fields(message.from_user)
    manager_text = (
        "⭐ Новый отзыв в чате\n\n"
        f"Клиент: {full_name}\n"
        f"Username: {username}\n"
        f"Telegram ID: {user_id}\n\n"
        f"Отзыв:\n{text}"
    )
    if settings.manager_chat_id:
        await bot.send_message(settings.manager_chat_id, manager_text, **manager_send_kwargs())
    await message.answer(get_bot_text("review_thanks"), reply_markup=kb.main_menu())
    await state.clear()
