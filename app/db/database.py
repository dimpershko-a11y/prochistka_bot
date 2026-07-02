import json
from datetime import datetime, timedelta

import aiosqlite

from app.core.config import settings


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    messenger TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    full_name TEXT,
    phone TEXT,
    object_type TEXT,
    service_type TEXT,
    area_m2 INTEGER,
    addons TEXT,
    desired_date TEXT,
    address TEXT,
    travel TEXT,
    comment TEXT,
    total_price INTEGER,
    status TEXT DEFAULT 'new',
    status_updated_at TEXT,
    reminder_sent_at TEXT,
    attachments TEXT,
    raw_payload TEXT
);
"""

CREATE_CHAT_SESSIONS_SQL = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    client_user_id INTEGER NOT NULL,
    client_full_name TEXT,
    client_username TEXT,
    client_phone TEXT,
    status TEXT DEFAULT 'new',
    manager_user_id INTEGER,
    manager_full_name TEXT,
    manager_username TEXT,
    first_message TEXT,
    last_message TEXT,
    closed_at TEXT
);
"""

CREATE_CHAT_MESSAGES_SQL = """
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    sender_role TEXT NOT NULL,
    telegram_user_id INTEGER,
    text TEXT,
    attachment_type TEXT,
    file_id TEXT,
    FOREIGN KEY(session_id) REFERENCES chat_sessions(id)
);
"""

CREATE_MANAGERS_SQL = """
CREATE TABLE IF NOT EXISTS managers (
    telegram_id INTEGER PRIMARY KEY,
    full_name TEXT,
    username TEXT,
    active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


async def _ensure_columns(db: aiosqlite.Connection) -> None:
    cursor = await db.execute("PRAGMA table_info(leads)")
    columns = {row[1] for row in await cursor.fetchall()}
    migrations = {
        "status": "ALTER TABLE leads ADD COLUMN status TEXT DEFAULT 'new'",
        "attachments": "ALTER TABLE leads ADD COLUMN attachments TEXT",
        "status_updated_at": "ALTER TABLE leads ADD COLUMN status_updated_at TEXT",
        "reminder_sent_at": "ALTER TABLE leads ADD COLUMN reminder_sent_at TEXT",
    }
    for column, sql in migrations.items():
        if column not in columns:
            await db.execute(sql)


async def _ensure_chat_tables(db: aiosqlite.Connection) -> None:
    await db.execute(CREATE_CHAT_SESSIONS_SQL)
    await db.execute(CREATE_CHAT_MESSAGES_SQL)
    await db.execute(CREATE_MANAGERS_SQL)

    cursor = await db.execute("PRAGMA table_info(chat_sessions)")
    columns = {row[1] for row in await cursor.fetchall()}
    migrations = {
        "client_phone": "ALTER TABLE chat_sessions ADD COLUMN client_phone TEXT",
        "closed_at": "ALTER TABLE chat_sessions ADD COLUMN closed_at TEXT",
        "manager_username": "ALTER TABLE chat_sessions ADD COLUMN manager_username TEXT",
    }
    for column, sql in migrations.items():
        if column not in columns:
            await db.execute(sql)


async def init_db() -> None:
    async with aiosqlite.connect(settings.database_path) as db:
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        await _ensure_chat_tables(db)
        await db.commit()


async def save_lead(data: dict) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    attachments_json = json.dumps(data.get("attachments", []), ensure_ascii=False)
    raw_payload = json.dumps(data, ensure_ascii=False, default=str)
    async with aiosqlite.connect(settings.database_path) as db:
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        cursor = await db.execute(
            """
            INSERT INTO leads (
                created_at, messenger, user_id, username, full_name, phone,
                object_type, service_type, area_m2, addons, desired_date,
                address, travel, comment, total_price, status, status_updated_at,
                reminder_sent_at, attachments, raw_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                data.get("messenger", "Telegram"),
                data.get("user_id"),
                data.get("username"),
                data.get("full_name"),
                data.get("phone"),
                data.get("object_type"),
                data.get("service_type"),
                data.get("area_m2"),
                data.get("addons"),
                data.get("desired_date"),
                data.get("address"),
                data.get("travel"),
                data.get("comment"),
                data.get("total_price"),
                data.get("status", "new"),
                now,
                None,
                attachments_json,
                raw_payload,
            ),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def update_lead_status(lead_id: int, status: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        if status == "in_work":
            await db.execute(
                "UPDATE leads SET status = ?, status_updated_at = ?, reminder_sent_at = NULL WHERE id = ?",
                (status, now, lead_id),
            )
        else:
            await db.execute(
                "UPDATE leads SET status = ?, status_updated_at = ? WHERE id = ?",
                (status, now, lead_id),
            )
        await db.commit()


async def mark_reminder_sent(lead_id: int) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        await db.execute("UPDATE leads SET reminder_sent_at = ? WHERE id = ?", (now, lead_id))
        await db.commit()


async def get_leads_for_work_reminder(hours: float) -> list[dict]:
    cutoff = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        cursor = await db.execute(
            """
            SELECT * FROM leads
            WHERE status = 'in_work'
              AND reminder_sent_at IS NULL
              AND status_updated_at IS NOT NULL
              AND status_updated_at <= ?
            ORDER BY status_updated_at ASC
            LIMIT 20
            """,
            (cutoff,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_lead(lead_id: int) -> dict | None:
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        cursor = await db.execute("SELECT * FROM leads WHERE id = ?", (lead_id,))
        row = await cursor.fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            result["attachments_list"] = json.loads(result.get("attachments") or "[]")
        except json.JSONDecodeError:
            result["attachments_list"] = []
        return result


async def get_latest_lead_phone(user_id: int | None) -> str | None:
    if not user_id:
        return None
    async with aiosqlite.connect(settings.database_path) as db:
        await db.execute(CREATE_TABLE_SQL)
        await _ensure_columns(db)
        cursor = await db.execute(
            "SELECT phone FROM leads WHERE user_id = ? AND phone IS NOT NULL AND phone != '' ORDER BY id DESC LIMIT 1",
            (user_id,),
        )
        row = await cursor.fetchone()
        return row[0] if row else None


async def register_manager(telegram_id: int, full_name: str, username: str | None, active: bool = True) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        await db.execute(
            """
            INSERT INTO managers (telegram_id, full_name, username, active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username,
                updated_at = excluded.updated_at
            """,
            (telegram_id, full_name, username or "", 1 if active else 0, now, now),
        )
        await db.commit()


async def is_manager_active(telegram_id: int) -> bool | None:
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        cursor = await db.execute("SELECT active FROM managers WHERE telegram_id = ?", (telegram_id,))
        row = await cursor.fetchone()
        if not row:
            return None
        return int(row[0]) == 1


async def create_chat_session(
    client_user_id: int,
    client_full_name: str,
    client_username: str,
    client_phone: str | None,
    first_message: str,
) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        cursor = await db.execute(
            """
            INSERT INTO chat_sessions (
                created_at, updated_at, client_user_id, client_full_name, client_username,
                client_phone, status, first_message, last_message
            ) VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?)
            """,
            (now, now, client_user_id, client_full_name, client_username, client_phone, first_message, first_message),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def get_chat_session(session_id: int) -> dict | None:
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await _ensure_chat_tables(db)
        cursor = await db.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None


async def get_active_chat_for_client(client_user_id: int) -> dict | None:
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await _ensure_chat_tables(db)
        cursor = await db.execute(
            """
            SELECT * FROM chat_sessions
            WHERE client_user_id = ? AND status IN ('new', 'in_work')
            ORDER BY id DESC LIMIT 1
            """,
            (client_user_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None


async def get_active_chat_for_manager(manager_user_id: int) -> dict | None:
    async with aiosqlite.connect(settings.database_path) as db:
        db.row_factory = aiosqlite.Row
        await _ensure_chat_tables(db)
        cursor = await db.execute(
            """
            SELECT * FROM chat_sessions
            WHERE manager_user_id = ? AND status = 'in_work'
            ORDER BY id DESC LIMIT 1
            """,
            (manager_user_id,),
        )
        row = await cursor.fetchone()
        return dict(row) if row else None


async def take_chat_session(session_id: int, manager_user_id: int, manager_full_name: str, manager_username: str | None) -> bool:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        cursor = await db.execute(
            """
            UPDATE chat_sessions
            SET status = 'in_work', updated_at = ?, manager_user_id = ?, manager_full_name = ?, manager_username = ?
            WHERE id = ? AND status = 'new'
            """,
            (now, manager_user_id, manager_full_name, manager_username or "", session_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def close_chat_session(session_id: int) -> dict | None:
    now = datetime.now().isoformat(timespec="seconds")
    session = await get_chat_session(session_id)
    if not session:
        return None
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        await db.execute(
            "UPDATE chat_sessions SET status = 'closed', updated_at = ?, closed_at = ? WHERE id = ?",
            (now, now, session_id),
        )
        await db.commit()
    session["status"] = "closed"
    session["closed_at"] = now
    return session


async def update_chat_last_message(session_id: int, text: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        await db.execute(
            "UPDATE chat_sessions SET updated_at = ?, last_message = ? WHERE id = ?",
            (now, text, session_id),
        )
        await db.commit()


async def save_chat_message(
    session_id: int,
    sender_role: str,
    telegram_user_id: int | None,
    text: str,
    attachment_type: str | None = None,
    file_id: str | None = None,
) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    async with aiosqlite.connect(settings.database_path) as db:
        await _ensure_chat_tables(db)
        cursor = await db.execute(
            """
            INSERT INTO chat_messages (session_id, created_at, sender_role, telegram_user_id, text, attachment_type, file_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, now, sender_role, telegram_user_id, text, attachment_type, file_id),
        )
        await db.commit()
        return int(cursor.lastrowid)
