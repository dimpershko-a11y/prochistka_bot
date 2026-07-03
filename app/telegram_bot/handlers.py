from __future__ import annotations

import html
import logging
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InputMediaDocument, InputMediaPhoto, InputMediaVideo, Message, User

from app.core.calculator import (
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
    create_problem,
    get_active_chat_for_client,
    get_active_chats_for_manager,
    get_chat_session,
    get_latest_lead_id_for_user,
    get_latest_lead_phone,
    get_lead,
    get_manager_current_chat,
    get_problem,
    is_manager_active,
    link_problem_chat,
    register_manager,
    release_chat_session,
    resolve_problem,
    save_chat_message,
    save_lead,
    save_review,
    set_manager_current_chat,
    take_chat_session,
    take_problem,
    update_chat_last_message,
    update_lead_status,
)
from app.telegram_bot import keyboards as kb
from app.telegram_bot.states import ChatForm, OrderForm, ProblemForm, ReviewForm

router = Router()

TEMP_KEY = "_temp_bot_message_ids"


def esc(value: object) -> str:
    """Экранирует пользовательский текст для parse_mode=HTML.

    Без экранирования символ «<» в комментарии или имени клиента ломает
    отправку сообщения (Telegram не может распарсить сущности).
    """
    if value is None:
        return ""
    return html.escape(str(value))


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
        question = esc(str(item.get("question", "")).strip())
        answer = esc(str(item.get("answer", "")).strip()) or "—"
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
        f"Объект: {esc(lead['object_type'])}\n"
        f"Тип уборки: {esc(lead['service_type'])}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Доп. услуги:\n{esc(addons_text)}\n"
        f"Дата: {esc(lead['desired_date'])}\n"
        f"Адрес / район: {esc(lead['address'])}\n"
        f"Выезд: {esc(lead['travel'])}\n"
        f"Телефон: {esc(lead['phone'])}\n"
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
        f"Объект: {esc(lead['object_type'])}\n"
        f"Тип уборки: {esc(lead['service_type'])}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Доп. услуги:\n{esc(addons_text)}\n"
        f"Дата: {esc(lead['desired_date'])}\n"
        f"Адрес / район: {esc(lead['address'])}\n"
        f"Выезд: {esc(lead['travel'])}\n"
        f"Доп. вопросы:\n{format_additional_answers(lead.get('extra_answers'))}\n"
        f"Фото/видео: {attachments_text(lead.get('attachments', []))}\n\n"
        f"Предварительная стоимость: {price_text(lead['total_price'])}\n\n"
        f"{get_bot_text('order_sent')}"
    )


def format_manager_text(lead_id: int, lead: dict, calc_note: str, addons_text: str) -> str:
    return (
        f"🆕 Новая заявка {settings.company_name} №{lead_id}\n\n"
        f"Клиент: {esc(lead['full_name'])}\n"
        f"Username: {esc(lead['username'])}\n"
        f"Телефон: {esc(lead['phone'])}\n"
        f"Telegram ID клиента: {lead.get('user_id') or 'не указан'}\n"
        f"Мессенджер: Telegram\n\n"
        f"Объект: {esc(lead['object_type'])}\n"
        f"Тип уборки: {esc(lead['service_type'])}\n"
        f"Площадь: {lead['area_m2']} м²\n"
        f"Расчёт: {esc(calc_note)}\n"
        f"Дата: {esc(lead['desired_date'])}\n"
        f"Адрес / район: {esc(lead['address'])}\n"
        f"Выезд: {esc(lead['travel'])}\n\n"
        f"Дополнительные услуги:\n{esc(addons_text)}\n\n"
        f"Фото/видео: {attachments_text(lead.get('attachments', []))}\n\n"
        f"Предварительная стоимость: {price_text(lead['total_price'])}\n\n"
        f"Комментарий клиента:\n{esc(lead['comment']) or 'Нет'}"
    )


def manager_send_kwargs(kind: str = "leads") -> dict:
    """Куда слать сообщение в группе менеджеров: заявки, чаты и проблемы могут жить в разных топиках."""
    thread_id = settings.manager_thread_id
    if kind == "chats" and settings.chats_thread_id:
        thread_id = settings.chats_thread_id
    elif kind == "problems" and settings.problems_thread_id:
        thread_id = settings.problems_thread_id
    if thread_id:
        return {"message_thread_id": thread_id}
    return {}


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
        f"Клиент: {esc(session.get('client_full_name')) or 'не указан'}\n"
        f"Username: {esc(session.get('client_username')) or 'не указан'}\n"
        f"Телефон: {esc(session.get('client_phone')) or 'не указан'}\n"
        f"Telegram ID клиента: {session.get('client_user_id')}\n\n"
        f"Сообщение:\n{esc(first_message)}"
    )


def format_chat_for_manager_private(chat_id: int, session: dict) -> str:
    return (
        f"Вы подключились к чату №{chat_id}.\n\n"
        f"Клиент: {esc(session.get('client_full_name')) or 'не указан'}\n"
        f"Username: {esc(session.get('client_username')) or 'не указан'}\n"
        f"Телефон: {esc(session.get('client_phone')) or 'не указан'}\n\n"
        f"Первое сообщение:\n{esc(session.get('first_message')) or 'не указано'}\n\n"
        "Напишите ответ в этот чат — бот отправит его клиенту.\n"
        "Кнопки «Мои чаты» и «Закрыть текущий чат» — в меню внизу экрана."
    )


async def copy_message_to_manager_group(bot: Bot, message: Message, kind: str = "leads") -> None:
    if not settings.manager_chat_id:
        return
    try:
        await bot.copy_message(
            chat_id=settings.manager_chat_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
            **manager_send_kwargs(kind),
        )
    except TelegramAPIError:
        logging.warning("Не удалось скопировать сообщение в группу менеджеров")


async def _send_message_copy(bot: Bot, target_id: int, header: str, message: Message, summary: str, reply_markup=None) -> None:
    """Пересылает содержимое сообщения (текст/фото/видео/файл) с заголовком."""
    if message.text:
        await bot.send_message(target_id, f"{header}\n\n{esc(message.text)}", reply_markup=reply_markup)
    elif message.photo:
        await bot.send_photo(target_id, message.photo[-1].file_id, caption=f"{header}\n\n{esc(message.caption or '')}".strip(), reply_markup=reply_markup)
    elif message.video:
        await bot.send_video(target_id, message.video.file_id, caption=f"{header}\n\n{esc(message.caption or '')}".strip(), reply_markup=reply_markup)
    elif message.document:
        await bot.send_document(target_id, message.document.file_id, caption=f"{header}\n\n{esc(message.caption or '')}".strip(), reply_markup=reply_markup)
    else:
        await bot.send_message(target_id, f"{header}\n\n{esc(summary)}", reply_markup=reply_markup)


async def send_client_message_to_manager(bot: Bot, session: dict, message: Message) -> None:
    chat_id = int(session['id'])
    summary = chat_message_summary(message)
    attachment_type, file_id = message_file_info(message)
    await save_chat_message(chat_id, "client", message.from_user.id if message.from_user else None, summary, attachment_type, file_id)
    await update_chat_last_message(chat_id, summary)

    manager_user_id = session.get("manager_user_id")
    if session.get("status") == "in_work" and manager_user_id:
        header = f"💬 Клиент (чат №{chat_id}):"
        # Если у менеджера сейчас активен другой чат, добавляем кнопку быстрого переключения.
        current = await get_manager_current_chat(int(manager_user_id))
        reply_markup = None
        if not current or int(current["id"]) != chat_id:
            header = f"💬 Клиент (чат №{chat_id} — не текущий):"
            reply_markup = kb.switch_to_chat_button(chat_id)
        try:
            await _send_message_copy(bot, int(manager_user_id), header, message, summary, reply_markup)
        except TelegramAPIError:
            if settings.manager_chat_id:
                await bot.send_message(
                    settings.manager_chat_id,
                    f"⚠️ Не удалось отправить сообщение назначенному менеджеру по чату №{chat_id}.\n\n{esc(summary)}",
                    **manager_send_kwargs("chats"),
                )
    else:
        if settings.manager_chat_id:
            text = (
                f"💬 Новое сообщение в непринятом чате №{chat_id}\n\n"
                f"Клиент: {esc(session.get('client_full_name')) or 'не указан'}\n"
                f"Username: {esc(session.get('client_username')) or 'не указан'}\n\n"
                f"Сообщение:\n{esc(summary)}"
            )
            await bot.send_message(settings.manager_chat_id, text, reply_markup=kb.manager_chat_actions(chat_id), **manager_send_kwargs("chats"))
            if not message.text:
                await copy_message_to_manager_group(bot, message, "chats")


async def send_manager_message_to_client(bot: Bot, session: dict, message: Message) -> None:
    chat_id = int(session['id'])
    client_user_id = int(session['client_user_id'])
    summary = chat_message_summary(message)
    attachment_type, file_id = message_file_info(message)
    await save_chat_message(chat_id, "manager", message.from_user.id if message.from_user else None, summary, attachment_type, file_id)
    await update_chat_last_message(chat_id, summary)
    await _send_message_copy(bot, client_user_id, f"Менеджер {settings.company_name}:", message, summary)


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
    except TelegramAPIError:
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
        except TelegramAPIError:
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


# Текстовый вариант работает только в группах (нужен для настройки топиков),
# чтобы слово «id» не перехватывалось у клиентов в личке. В личке есть /chatid.
@router.message(
    StateFilter(None),
    F.chat.type.in_({"group", "supergroup"}),
    lambda message: (message.text or "").strip().lower() in {"chatid", "id", "chat_id", "чатid", "чат id", "айди"},
)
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
            reply_markup=kb.client_chat_menu(),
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
            **manager_send_kwargs("chats"),
        )
        if not message.text:
            await copy_message_to_manager_group(bot, message, "chats")

    await message.answer(get_bot_text("chat_wait"), reply_markup=kb.client_chat_menu())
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
        except (TelegramAPIError, OSError):
            await callback.message.answer(f"Не удалось отправить файл: {esc(filename)}")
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


def looks_like_phone(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 10 <= len(digits) <= 15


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

    if not looks_like_phone(phone):
        await answer_temp(message, state, "Похоже, это не номер телефона. Введите номер в формате +7 999 123-45-67 или отправьте контакт кнопкой.")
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
    # Кнопка от уже отвеченного вопроса не должна сдвигать индекс текущего.
    if len(parts) > 1 and question.get("id") and parts[1] != str(question.get("id")):
        await callback.answer("Этот вопрос уже отвечен", show_alert=True)
        return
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
    # Убираем кнопки первым действием: повторный клик по уже отправленной заявке
    # упадёт на edit и не создаст дубль.
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        await callback.answer()
        return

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
        try:
            await send_manager_lead(bot, lead_id, lead, manager_text)
        except TelegramAPIError:
            logging.exception("Не удалось отправить заявку №%s в группу менеджеров", lead_id)
    else:
        logging.warning("MANAGER_CHAT_ID не настроен: заявка №%s сохранена только в базе", lead_id)

    await callback.message.answer(format_client_accepted_text(lead, addons_text), reply_markup=kb.main_menu())
    await state.clear()
    await callback.answer("Заявка отправлена")


@router.callback_query(OrderForm.confirm, F.data == "order:cancel")
async def cancel_order(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await state.clear()
    await callback.message.answer(get_bot_text("order_cancelled"), reply_markup=kb.after_cancel_order())
    await callback.answer("Заявка не отправлена")


@router.callback_query(F.data.startswith("lead:"))
async def manager_lead_action(callback: CallbackQuery, bot: Bot) -> None:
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
            except TelegramAPIError:
                logging.warning("Не удалось уведомить клиента об отмене заявки №%s", lead_id)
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
                reply_markup=kb.review_buttons(lead_id),
            )
            await callback.message.reply(f"🏁 Заявка №{lead_id} отмечена как выполненная. Клиенту отправлен запрос отзыва.")
            await callback.answer("Запрос отзыва отправлен")
        except TelegramAPIError:
            await callback.answer("Не удалось отправить клиенту запрос отзыва (возможно, клиент заблокировал бота)", show_alert=True)


async def connect_manager_to_chat(bot: Bot, chat_id: int, session: dict, user: User | None) -> tuple[bool, str]:
    """Берёт чат в работу для менеджера. Возвращает (успех, сообщение для алерта)."""
    full_name, username, manager_user_id = user_to_fields(user)
    if not manager_user_id:
        return False, "Не удалось определить менеджера"
    active = await is_manager_active(manager_user_id)
    if active is False:
        return False, "Этот менеджер отключён в админке"

    # Сначала атомарно берём чат, потом пишем менеджеру в личку.
    # Если личка закрыта — возвращаем чат обратно, чтобы его мог взять другой.
    ok = await take_chat_session(chat_id, manager_user_id, full_name, username)
    if not ok:
        current = await get_chat_session(chat_id)
        taken_by = (current or {}).get("manager_full_name") or "другой менеджер"
        return False, f"Чат уже взят: {taken_by}"
    try:
        await bot.send_message(
            manager_user_id,
            format_chat_for_manager_private(chat_id, session),
            reply_markup=kb.manager_chat_menu(),
        )
    except TelegramAPIError:
        await release_chat_session(chat_id)
        return False, "Сначала откройте этого бота в личке и нажмите /start"

    await register_manager(manager_user_id, full_name, username)
    await set_manager_current_chat(manager_user_id, chat_id)
    try:
        await bot.send_message(
            int(session["client_user_id"]),
            "Менеджер подключился к чату. Можете продолжать переписку здесь.",
            reply_markup=kb.client_chat_menu(),
        )
    except TelegramAPIError:
        logging.warning("Не удалось уведомить клиента о подключении менеджера к чату №%s", chat_id)
    return True, f"Чат №{chat_id} взят в работу"


async def notify_manager_after_close(bot: Bot, manager_id: int, chat_id: int) -> None:
    """Сообщает менеджеру о закрытии чата и обновляет его текущий чат."""
    remaining = await get_active_chats_for_manager(manager_id)
    try:
        if not remaining:
            await set_manager_current_chat(manager_id, None)
            await bot.send_message(manager_id, f"✅ Чат №{chat_id} закрыт. Активных чатов не осталось.", reply_markup=kb.remove_keyboard())
        elif len(remaining) == 1:
            next_chat = remaining[0]
            await set_manager_current_chat(manager_id, int(next_chat["id"]))
            name = esc(next_chat.get("client_full_name")) or "клиент"
            await bot.send_message(
                manager_id,
                f"✅ Чат №{chat_id} закрыт. Текущий чат: №{next_chat['id']} — {name}.",
                reply_markup=kb.manager_chat_menu(),
            )
        else:
            await set_manager_current_chat(manager_id, None)
            await bot.send_message(
                manager_id,
                f"✅ Чат №{chat_id} закрыт. У вас несколько активных чатов — выберите текущий:",
                reply_markup=kb.manager_chat_switcher(remaining, None),
            )
    except TelegramAPIError:
        logging.warning("Не удалось уведомить менеджера %s о закрытии чата №%s", manager_id, chat_id)


async def close_chat_flow(bot: Bot, chat_id: int, closed_by: str) -> dict | None:
    """Закрывает чат и рассылает уведомления. closed_by: 'client' или 'manager'."""
    closed = await close_chat_session(chat_id)
    if not closed:
        return None
    client_id = int(closed["client_user_id"])
    manager_id = closed.get("manager_user_id")

    if closed_by != "client":
        try:
            await bot.send_message(
                client_id,
                "Диалог с менеджером завершён. Если появятся дополнительные вопросы, вы можете снова написать нам в бот.",
                reply_markup=kb.remove_keyboard(),
            )
            await bot.send_message(client_id, "Главное меню:", reply_markup=kb.main_menu())
        except TelegramAPIError:
            logging.warning("Не удалось уведомить клиента о закрытии чата №%s", chat_id)

    if manager_id:
        await notify_manager_after_close(bot, int(manager_id), chat_id)

    if settings.manager_chat_id:
        try:
            await bot.send_message(settings.manager_chat_id, f"✅ Чат №{chat_id} закрыт.", **manager_send_kwargs("chats"))
        except TelegramAPIError:
            logging.warning("Не удалось уведомить группу о закрытии чата №%s", chat_id)
    return closed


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
        ok, note = await connect_manager_to_chat(bot, chat_id, session, callback.from_user)
        if not ok:
            await callback.answer(note, show_alert=True)
            return
        full_name, _, _ = user_to_fields(callback.from_user)
        await callback.message.reply(f"👤 Чат №{chat_id} взял в работу: {esc(full_name)}")
        await callback.answer(note)
        return

    if action == "switch":
        _, _, manager_user_id = user_to_fields(callback.from_user)
        if not manager_user_id or session.get("manager_user_id") != manager_user_id:
            await callback.answer("Этот чат ведёт другой менеджер", show_alert=True)
            return
        if session.get("status") != "in_work":
            await callback.answer("Чат уже закрыт", show_alert=True)
            return
        await set_manager_current_chat(manager_user_id, chat_id)
        name = esc(session.get("client_full_name")) or "клиент"
        await callback.message.answer(f"▶️ Текущий чат: №{chat_id} — {name}. Ваши сообщения пойдут этому клиенту.", reply_markup=kb.manager_chat_menu())
        await callback.answer(f"Текущий чат: №{chat_id}")
        return

    if action in {"close", "client_close"}:
        closed_by = "client" if action == "client_close" else "manager"
        closed = await close_chat_flow(bot, chat_id, closed_by)
        if not closed:
            await callback.answer("Чат не найден", show_alert=True)
            return
        if action == "client_close":
            await callback.message.answer("Чат завершён. Если появятся вопросы — напишите нам снова.", reply_markup=kb.remove_keyboard())
            await callback.message.answer("Главное меню:", reply_markup=kb.main_menu())
        await callback.answer("Чат закрыт")
        return

    await callback.answer("Неизвестное действие", show_alert=True)


async def show_manager_chat_list(message: Message, manager_user_id: int) -> bool:
    """Показывает менеджеру список его активных чатов. False — активных чатов нет."""
    chats = await get_active_chats_for_manager(manager_user_id)
    if not chats:
        return False
    current = await get_manager_current_chat(manager_user_id)
    current_id = int(current["id"]) if current else None
    await message.answer(
        "Ваши активные чаты. Нажмите, чтобы выбрать текущий — сообщения пойдут этому клиенту:",
        reply_markup=kb.manager_chat_switcher(chats, current_id),
    )
    return True


# StateFilter(None) обязателен: без него этот обработчик перехватывал сообщения
# у FSM-состояний, зарегистрированных ниже (например, текст отзыва терялся).
@router.message(StateFilter(None), F.chat.type == "private")
async def route_private_chat_message(message: Message, bot: Bot) -> None:
    if not message.from_user:
        return
    user_id = message.from_user.id
    text = (message.text or "").strip()

    # Кнопки постоянного меню менеджера.
    if text == kb.MANAGER_MY_CHATS_TEXT:
        if not await show_manager_chat_list(message, user_id):
            await message.answer("У вас нет активных чатов.", reply_markup=kb.remove_keyboard())
        return
    if text == kb.MANAGER_CLOSE_CHAT_TEXT:
        current = await get_manager_current_chat(user_id)
        if current:
            await close_chat_flow(bot, int(current["id"]), "manager")
        else:
            chats = await get_active_chats_for_manager(user_id)
            if chats:
                await message.answer("Выберите, какой чат закрыть — сначала сделайте его текущим:", reply_markup=kb.manager_chat_switcher(chats, None))
            else:
                await message.answer("У вас нет активных чатов.", reply_markup=kb.remove_keyboard())
        return

    # Кнопки постоянного меню клиента.
    if text == kb.CLIENT_CLOSE_CHAT_TEXT:
        client_session = await get_active_chat_for_client(user_id)
        if client_session:
            await close_chat_flow(bot, int(client_session["id"]), "client")
            await message.answer("Чат завершён. Если появятся вопросы — напишите нам снова.", reply_markup=kb.remove_keyboard())
            await message.answer("Главное меню:", reply_markup=kb.main_menu())
        else:
            await message.answer("Активного чата нет.", reply_markup=kb.remove_keyboard())
            await message.answer(hello_text(), reply_markup=kb.main_menu())
        return
    if text == kb.CLIENT_MAIN_MENU_TEXT:
        await message.answer(hello_text(), reply_markup=kb.main_menu())
        return

    # Менеджер: сообщение уходит в его текущий чат.
    manager_chats = await get_active_chats_for_manager(user_id)
    if manager_chats:
        manager_session = await get_manager_current_chat(user_id)
        if not manager_session:
            await message.answer("У вас несколько активных чатов. Выберите, кому отправить сообщение:", reply_markup=kb.manager_chat_switcher(manager_chats, None))
            return
        chat_id = int(manager_session["id"])
        try:
            await send_manager_message_to_client(bot, manager_session, message)
            name = esc(manager_session.get("client_full_name")) or "клиенту"
            await message.answer(f"✅ Отправлено: чат №{chat_id} — {name}.")
        except TelegramAPIError:
            await message.answer(f"Не удалось отправить ответ клиенту (чат №{chat_id}). Возможно, клиент заблокировал бота.")
        return

    # Клиент: сообщение уходит менеджеру.
    client_session = await get_active_chat_for_client(user_id)
    if client_session:
        await send_client_message_to_manager(bot, client_session, message)
        await message.answer("✅ Сообщение передано менеджеру.", reply_markup=kb.client_chat_menu())
        return

    # Раньше бот молчал на сообщения вне сценариев — теперь показывает меню.
    await message.answer(hello_text(), reply_markup=kb.main_menu())


@router.callback_query(F.data.startswith("review:no_"))
async def review_link_missing(callback: CallbackQuery) -> None:
    await callback.answer("Ссылка на эту площадку пока не настроена в .env", show_alert=True)


@router.callback_query(F.data.startswith("review:chat"))
async def review_in_chat(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    lead_id: int | None = None
    if len(parts) > 2:
        try:
            lead_id = int(parts[2]) or None
        except ValueError:
            lead_id = None
    await state.set_state(ReviewForm.text)
    await state.update_data(review_lead_id=lead_id)
    await callback.message.answer(f"Напишите отзыв одним сообщением. Мы передадим его менеджеру {settings.company_name}.")
    await callback.answer()


@router.message(ReviewForm.text)
async def receive_review_text(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Отправьте отзыв текстом одним сообщением.")
        return
    full_name, username, user_id = user_to_fields(message.from_user)
    data = await state.get_data()
    lead_id = data.get("review_lead_id")
    if not lead_id:
        # Кнопка из старых сообщений без lead_id — привязываем к последней заявке клиента.
        lead_id = await get_latest_lead_id_for_user(user_id)
    await save_review(lead_id, user_id, full_name, username, text)
    lead_line = f"Заявка: №{lead_id}\n" if lead_id else ""
    manager_text = (
        "⭐ Новый отзыв в чате\n\n"
        f"Клиент: {esc(full_name)}\n"
        f"Username: {esc(username)}\n"
        f"Telegram ID: {user_id}\n"
        f"{lead_line}\n"
        f"Отзыв:\n{esc(text)}"
    )
    if settings.manager_chat_id:
        try:
            await bot.send_message(settings.manager_chat_id, manager_text, **manager_send_kwargs())
        except TelegramAPIError:
            logging.warning("Не удалось отправить отзыв в группу менеджеров")
    await message.answer(get_bot_text("review_thanks"), reply_markup=kb.main_menu())
    await state.clear()


def format_problem_for_managers(problem_id: int, problem: dict) -> str:
    lead_line = f"Заявка: №{problem['lead_id']}\n" if problem.get("lead_id") else ""
    return (
        f"⚠️ Проблема №{problem_id}\n\n"
        f"Клиент: {esc(problem.get('client_full_name')) or 'не указан'}\n"
        f"Username: {esc(problem.get('client_username')) or 'не указан'}\n"
        f"Телефон: {esc(problem.get('client_phone')) or 'не указан'}\n"
        f"Telegram ID клиента: {problem.get('client_user_id')}\n"
        f"{lead_line}\n"
        f"Описание:\n{esc(problem.get('text'))}"
    )


@router.callback_query(F.data.startswith("problem:report:"))
async def problem_report_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    lead_id: int | None = None
    try:
        lead_id = int(parts[2]) or None
    except (ValueError, IndexError):
        lead_id = None
    await state.set_state(ProblemForm.text)
    await state.update_data(problem_lead_id=lead_id)
    await callback.message.answer(
        "Опишите, что случилось, одним сообщением — мы сразу передадим это менеджеру.\n\n"
        "Если понадобятся фото, менеджер свяжется с вами в чате."
    )
    await callback.answer()


@router.message(ProblemForm.text)
async def receive_problem_text(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or message.caption or "").strip()
    if not text:
        await message.answer("Опишите проблему текстом одним сообщением.")
        return
    full_name, username, user_id = user_to_fields(message.from_user)
    data = await state.get_data()
    lead_id = data.get("problem_lead_id")
    if not lead_id:
        lead_id = await get_latest_lead_id_for_user(user_id)
    phone = await get_latest_lead_phone(user_id)
    problem_id = await create_problem(lead_id, user_id, full_name, username, phone, text)
    problem = await get_problem(problem_id)

    if settings.manager_chat_id and problem:
        try:
            await bot.send_message(
                settings.manager_chat_id,
                format_problem_for_managers(problem_id, problem),
                reply_markup=kb.manager_problem_actions(problem_id),
                **manager_send_kwargs("problems"),
            )
        except TelegramAPIError:
            logging.exception("Не удалось отправить проблему №%s в группу менеджеров", problem_id)

    await message.answer(
        "Спасибо, что сообщили. Мы передали информацию менеджеру — он свяжется с вами в ближайшее время.",
        reply_markup=kb.main_menu(),
    )
    await state.clear()


@router.callback_query(F.data.startswith("problem:"))
async def manager_problem_action(callback: CallbackQuery, bot: Bot) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    try:
        problem_id = int(parts[1])
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    action = parts[2]

    full_name, username, manager_user_id = user_to_fields(callback.from_user)
    if not manager_user_id:
        await callback.answer("Не удалось определить менеджера", show_alert=True)
        return
    if await is_manager_active(manager_user_id) is False:
        await callback.answer("Этот менеджер отключён в админке", show_alert=True)
        return

    problem = await get_problem(problem_id)
    if not problem:
        await callback.answer("Проблема не найдена", show_alert=True)
        return

    if action == "take":
        ok = await take_problem(problem_id, manager_user_id, full_name)
        if not ok:
            taken_by = problem.get("manager_full_name") or "другой менеджер"
            await callback.answer(f"Проблему уже взял: {taken_by}", show_alert=True)
            return
        await register_manager(manager_user_id, full_name, username)
        await callback.message.reply(f"👤 Проблему №{problem_id} взял в работу: {esc(full_name)}")
        await callback.answer("Проблема взята в работу")
        return

    if action == "chat":
        client_user_id = problem.get("client_user_id")
        if not client_user_id:
            await callback.answer("У проблемы нет Telegram ID клиента", show_alert=True)
            return
        # Открыть чат может только менеджер, за которым закреплена проблема.
        # Свободную проблему берём атомарно; при гонке двух менеджеров второй
        # получает отказ — иначе проблема числилась бы за одним, а чат за другим.
        if problem.get("status") == "new":
            ok = await take_problem(problem_id, manager_user_id, full_name)
            if not ok:
                fresh = await get_problem(problem_id)
                taken_by = (fresh or {}).get("manager_full_name") or "другой менеджер"
                await callback.answer(f"Проблему уже взял: {taken_by}", show_alert=True)
                return
            await register_manager(manager_user_id, full_name, username)
        elif problem.get("manager_user_id") != manager_user_id:
            taken_by = problem.get("manager_full_name") or "другой менеджер"
            await callback.answer(f"Проблему ведёт: {taken_by}", show_alert=True)
            return
        session = await get_active_chat_for_client(int(client_user_id))
        if session and session.get("status") == "in_work":
            if session.get("manager_user_id") == manager_user_id:
                await set_manager_current_chat(manager_user_id, int(session["id"]))
                await callback.answer(f"Чат №{session['id']} уже открыт — он сделан текущим")
                await link_problem_chat(problem_id, int(session["id"]))
                return
            taken_by = session.get("manager_full_name") or "другой менеджер"
            await callback.answer(f"С клиентом уже общается: {taken_by}", show_alert=True)
            return
        if not session:
            chat_id = await create_chat_session(
                int(client_user_id),
                problem.get("client_full_name") or "",
                problem.get("client_username") or "",
                problem.get("client_phone"),
                f"[Проблема №{problem_id}] {problem.get('text')}",
            )
            session = await get_chat_session(chat_id)
        if not session:
            await callback.answer("Не удалось открыть чат", show_alert=True)
            return
        chat_id = int(session["id"])
        ok, note = await connect_manager_to_chat(bot, chat_id, session, callback.from_user)
        if not ok:
            await callback.answer(note, show_alert=True)
            return
        await link_problem_chat(problem_id, chat_id)
        await callback.message.reply(f"💬 По проблеме №{problem_id} открыт чат №{chat_id}: {esc(full_name)}")
        await callback.answer(f"Чат №{chat_id} открыт")
        return

    if action == "resolve":
        await resolve_problem(problem_id)
        client_user_id = problem.get("client_user_id")
        if client_user_id:
            try:
                await bot.send_message(
                    int(client_user_id),
                    f"Менеджер {settings.company_name} отметил вашу проблему №{problem_id} как решённую. Если что-то осталось — напишите нам.",
                    reply_markup=kb.main_menu(),
                )
            except TelegramAPIError:
                logging.warning("Не удалось уведомить клиента о решении проблемы №%s", problem_id)
        await callback.message.reply(f"✅ Проблема №{problem_id} отмечена как решённая.")
        await callback.answer("Проблема решена")
        return

    await callback.answer("Неизвестное действие", show_alert=True)
