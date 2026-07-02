import asyncio
import logging

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest

from app.core.config import settings
from app.db.database import get_leads_for_work_reminder, init_db, mark_reminder_sent
from app.telegram_bot import keyboards as kb
from app.telegram_bot.handlers import manager_send_kwargs, router


async def start_admin() -> None:
    if not settings.admin_enabled:
        return
    from app.admin.web import app as admin_app

    config = uvicorn.Config(
        admin_app,
        host=settings.admin_host,
        port=settings.admin_port,
        log_level="info",
        access_log=False,
    )
    server = uvicorn.Server(config)
    await server.serve()


async def work_reminder_loop(bot: Bot) -> None:
    """Раз в несколько минут проверяет заявки 'в работе' и напоминает закрыть заказ."""
    if not settings.manager_chat_id:
        return

    # Небольшая пауза после старта, чтобы бот успел подключиться.
    await asyncio.sleep(20)
    while True:
        try:
            leads = await get_leads_for_work_reminder(settings.work_reminder_hours)
            for lead in leads:
                lead_id = int(lead["id"])
                text = (
                    f"⏰ Напоминание по заявке №{lead_id}\n\n"
                    f"Заявка в работе уже {settings.work_reminder_hours:g} ч.\n"
                    f"Клиент: {lead.get('full_name') or 'не указан'}\n"
                    f"Телефон: {lead.get('phone') or 'не указан'}\n"
                    f"Уборка: {lead.get('service_type') or 'не указана'}\n\n"
                    "Если заказ выполнен, нажмите кнопку ниже."
                )
                try:
                    await bot.send_message(
                        settings.manager_chat_id,
                        text,
                        reply_markup=kb.manager_done_only(lead_id),
                        **manager_send_kwargs(),
                    )
                    await mark_reminder_sent(lead_id)
                except TelegramBadRequest:
                    logging.exception("Failed to send work reminder for lead %s", lead_id)
        except Exception:
            logging.exception("Work reminder loop error")

        await asyncio.sleep(300)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    await init_db()

    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()
    dp.include_router(router)

    if settings.admin_enabled:
        asyncio.create_task(start_admin())
        logging.info("Admin panel: http://%s:%s", settings.admin_host, settings.admin_port)

    asyncio.create_task(work_reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
