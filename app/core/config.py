from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    telegram_bot_token: str
    manager_chat_id: int | None = None
    manager_thread_id: int | None = None
    # Отдельные топики супергруппы: чаты с клиентами и проблемы.
    # Если не заданы — используется manager_thread_id (или корень группы).
    chats_thread_id: int | None = None
    problems_thread_id: int | None = None

    company_name: str = "PRO-CHISTKA"
    company_site: str = "https://pro-chistka.pro"
    manager_phone: str = "+79936356064"
    working_hours: str = "пн-вс, 9:00-22:00"
    database_path: str = "pro_chistka_bot.sqlite3"
    catalog_path: str = "catalog.json"

    admin_enabled: bool = True
    admin_host: str = "127.0.0.1"
    admin_port: int = 8000
    admin_username: str = "admin"
    admin_password: str = "change_me"

    review_yandex_url: str = ""
    review_2gis_url: str = ""
    work_reminder_hours: float = 24

    @field_validator("manager_chat_id", "manager_thread_id", "chats_thread_id", "problems_thread_id", mode="before")
    @classmethod
    def empty_int_to_none(cls, value):
        if value in (None, "", "None", "none", "null", "NULL"):
            return None
        return value


settings = Settings()
