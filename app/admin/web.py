from __future__ import annotations

import html
import json
import secrets
import shutil
import sqlite3
import uuid
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.core.catalog import (
    DEFAULT_BOT_TEXTS,
    delete_addon,
    delete_info_page,
    delete_info_page_file,
    delete_tariff,
    ensure_catalog_file,
    get_addons,
    get_bot_texts,
    get_cleaning_contents,
    get_extra_questions,
    get_info_pages,
    get_menu_buttons,
    get_tariffs,
    add_info_page_file,
    normalize_key,
    save_extra_questions,
    save_info_page,
    save_menu_buttons,
    update_addon,
    update_bot_text,
    update_cleaning_content,
    update_tariff,
)
from app.core.config import settings
from app.db.database import (
    CHAT_SESSIONS_MIGRATIONS,
    CREATE_CHAT_MESSAGES_SQL,
    CREATE_CHAT_SESSIONS_SQL,
    CREATE_INDEXES_SQL,
    CREATE_MANAGER_STATE_SQL,
    CREATE_MANAGERS_SQL,
    CREATE_PROBLEMS_SQL,
    CREATE_REVIEWS_SQL,
    CREATE_TABLE_SQL,
    LEADS_MIGRATIONS,
)

security = HTTPBasic()
app = FastAPI(title="PRO-CHISTKA Admin")

DEFAULT_PASSWORD_WARNING = settings.admin_password == "change_me"


def require_auth(credentials: HTTPBasicCredentials = Depends(security)) -> str:
    user_ok = secrets.compare_digest(credentials.username, settings.admin_username)
    pass_ok = secrets.compare_digest(credentials.password, settings.admin_password)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный логин или пароль",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def e(value: object) -> str:
    return html.escape("" if value is None else str(value))


LEAD_STATUS_LABELS = {
    "new": "новая",
    "in_work": "в работе",
    "done": "выполнена",
    "cancelled": "отменена",
}
CHAT_STATUS_LABELS = {
    "new": "новый",
    "in_work": "в работе",
    "closed": "закрыт",
}
PROBLEM_STATUS_LABELS = {
    "new": "новая",
    "in_work": "в работе",
    "resolved": "решена",
}
STATUS_BADGE_CLASS = {
    "done": "ok",
    "closed": "ok",
    "resolved": "ok",
    "in_work": "warn",
    "cancelled": "off",
}
# Новая проблема — это тревога, поэтому у проблем свой набор цветов.
PROBLEM_BADGE_CLASS = {
    "new": "off",
    "in_work": "warn",
    "resolved": "ok",
}


def status_badge(status: str | None, labels: dict[str, str], badge_classes: dict[str, str] | None = None) -> str:
    key = status or "new"
    css_class = (badge_classes or STATUS_BADGE_CLASS).get(key, "")
    label = labels.get(key, key)
    return f'<span class="badge {css_class}">{e(label)}</span>'.replace('class="badge "', 'class="badge"')


# Схема и миграции выполняются один раз за процесс, а не на каждый HTTP-запрос.
_schema_ready = False


def _ensure_schema(conn: sqlite3.Connection) -> None:
    global _schema_ready
    if _schema_ready:
        return
    conn.execute(CREATE_TABLE_SQL)
    conn.execute(CREATE_CHAT_SESSIONS_SQL)
    conn.execute(CREATE_CHAT_MESSAGES_SQL)
    conn.execute(CREATE_MANAGERS_SQL)
    conn.execute(CREATE_MANAGER_STATE_SQL)
    conn.execute(CREATE_REVIEWS_SQL)
    conn.execute(CREATE_PROBLEMS_SQL)

    columns = {row[1] for row in conn.execute("PRAGMA table_info(leads)").fetchall()}
    for column, sql in LEADS_MIGRATIONS.items():
        if column not in columns:
            conn.execute(sql)

    chat_columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_sessions)").fetchall()}
    for column, sql in CHAT_SESSIONS_MIGRATIONS.items():
        if column not in chat_columns:
            conn.execute(sql)

    for sql in CREATE_INDEXES_SQL:
        conn.execute(sql)
    conn.commit()
    _schema_ready = True


def db_conn() -> sqlite3.Connection:
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.database_path)
    conn.row_factory = sqlite3.Row
    _ensure_schema(conn)
    return conn


async def read_form_multi(request: Request) -> dict[str, list[str]]:
    raw = (await request.body()).decode("utf-8")
    return parse_qs(raw, keep_blank_values=True)


async def read_form(request: Request) -> dict[str, str]:
    parsed = await read_form_multi(request)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{e(title)} — PRO-CHISTKA Admin</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@700&display=swap" rel="stylesheet">
  <style>
    :root {{ --bg:#f2f2f2; --card:#fff; --text:#111111; --muted:#5c5c5c; --line:#d0d0d0; --accent:#000000; --danger:#a83232; --ok:#1f7a3b; --warn:#ab6b00; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:Arial, sans-serif; background:var(--bg); color:var(--text); }}
    header {{ background:var(--accent); color:#fff; padding:18px 22px; border-bottom:3px solid #000; }}
    header h1 {{ margin:0 0 8px; font-size:22px; }}
    header h1 .brand {{ font-family:'Orbitron', Arial, sans-serif; letter-spacing:1px; }}
    nav a {{ color:#fff; margin-right:16px; text-decoration:none; opacity:.85; display:inline-block; margin-bottom:7px; }}
    nav a:hover {{ opacity:1; text-decoration:underline; }}
    main {{ max-width:1180px; margin:22px auto; padding:0 14px 90px; }}
    .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px; margin-bottom:16px; box-shadow:0 2px 8px rgba(0,0,0,.05); }}
    .grid {{ display:grid; gap:14px; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); }}
    .muted {{ color:var(--muted); }}
    .badge {{ display:inline-block; padding:4px 8px; border-radius:999px; background:#eaeaea; color:var(--text); border:1px solid var(--line); }}
    .badge.ok {{ background:#e6f4ea; color:var(--ok); border-color:#bfe3ca; }}
    .badge.off {{ background:#f7e9e9; color:var(--danger); border-color:#ecc; }}
    .badge.warn {{ background:#fff2d8; color:var(--warn); border-color:#f0deb0; }}
    table {{ width:100%; border-collapse:collapse; background:#fff; border-radius:12px; overflow:hidden; }}
    th, td {{ padding:10px 12px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }}
    th {{ background:#111111; color:#fff; font-weight:700; }}
    input, textarea, select {{ width:100%; padding:10px; border:1px solid var(--line); border-radius:10px; font-size:15px; background:#fff; color:var(--text); }}
    textarea {{ min-height:70px; }}
    label {{ display:block; font-weight:700; margin:10px 0 5px; }}
    button, .btn {{ display:inline-block; border:1px solid #000; border-radius:10px; background:var(--accent); color:#fff; padding:10px 14px; text-decoration:none; cursor:pointer; font-size:15px; }}
    .btn.secondary, button.secondary {{ background:#fff; color:#000; border:1px solid #000; }}
    .btn.danger, button.danger {{ background:#fff; color:var(--danger); border:1px solid var(--danger); }}
    .btn.ok, button.ok {{ background:#000; color:#fff; border:1px solid #000; }}
    .row {{ display:grid; grid-template-columns: 80px 1fr 120px 130px 110px; gap:10px; align-items:end; }}
    .addon-row {{ display:grid; grid-template-columns: 1fr 120px 110px; gap:10px; align-items:end; }}
    .menu-row {{ display:grid; grid-template-columns: 80px 1.4fr 150px 1fr 90px; gap:10px; align-items:end; }}
    .page-row {{ display:grid; grid-template-columns: 1fr 1fr 120px 120px; gap:10px; align-items:end; }}
    .checks {{ display:flex; flex-wrap:wrap; gap:10px; margin:8px 0; }}
    .checks label {{ display:inline-flex; align-items:center; gap:6px; margin:0; font-weight:400; }}
    .checks input {{ width:auto; }}
    .delete-line {{ margin-top:12px; padding:10px; border-radius:10px; background:#fafafa; border:1px solid var(--line); }}
    .delete-line label {{ display:inline-flex; align-items:center; gap:8px; margin:0; color:var(--danger); }}
    .delete-line input {{ width:auto; }}
    .floating-actions {{ display:none; position:fixed; right:20px; bottom:20px; z-index:999; gap:10px; align-items:center; background:#fff; border:1px solid #000; border-radius:16px; box-shadow:0 10px 30px rgba(0,0,0,.25); padding:12px; }}
    body.dirty .floating-actions {{ display:flex; }}
    .dirty-note {{ color:var(--warn); font-weight:700; display:none; }}
    body.dirty .dirty-note {{ display:inline; }}
    @media (max-width:900px) {{ .row, .addon-row, .menu-row, .page-row {{ grid-template-columns:1fr; }} table {{ font-size:13px; }} th, td {{ padding:8px; }} .floating-actions {{ left:10px; right:10px; bottom:10px; justify-content:center; flex-wrap:wrap; }} }}
  </style>
</head>
<body>
<header>
  <h1><span class="brand">PRO-CHISTKA</span> — админка бота</h1>
  <nav>
    <a href="/">Главная</a>
    <a href="/leads">Заявки</a>
    <a href="/chats">Чаты</a>
    <a href="/problems">Проблемы</a>
    <a href="/reviews">Отзывы</a>
    <a href="/managers">Менеджеры</a>
    <a href="/texts">Тексты бота</a>
    <a href="/menu">Главное меню</a>
    <a href="/pages">Инфо-страницы</a>
    <a href="/questions">Доп. вопросы</a>
    <a href="/tariffs">Виды уборки</a>
    <a href="/addons">Доп. услуги</a>
    <a href="/contents">Состав уборки</a>
  </nav>
</header>
<main>{body}</main>
<script>
  function markDirty(event) {{
    const form = event.target.closest('form.bulk-edit');
    if (!form) return;
    document.body.classList.add('dirty');
  }}
  document.addEventListener('input', markDirty, true);
  document.addEventListener('change', markDirty, true);
  function resetChanges() {{
    if (confirm('Отменить несохранённые изменения и перезагрузить страницу?')) {{
      window.location.reload();
    }}
  }}
  window.addEventListener('beforeunload', function(event) {{
    if (document.body.classList.contains('dirty')) {{
      event.preventDefault();
      event.returnValue = '';
    }}
  }});
  document.addEventListener('submit', function(event) {{
    if (event.target.classList.contains('bulk-edit')) {{
      window.onbeforeunload = null;
      document.body.classList.remove('dirty');
    }}
  }}, true);
</script>
</body>
</html>"""
    )


def floating_actions() -> str:
    return """
    <div class="floating-actions">
      <span class="dirty-note">Есть несохранённые изменения</span>
      <button type="submit" class="ok">💾 Сохранить изменения</button>
      <button type="button" class="secondary" onclick="resetChanges()">↩️ Отменить</button>
    </div>
    """


@app.get("/", response_class=HTMLResponse)
async def dashboard(_: str = Depends(require_auth)) -> HTMLResponse:
    ensure_catalog_file()
    with db_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        chats_total = conn.execute("SELECT COUNT(*) FROM chat_sessions").fetchone()[0]
        managers_total = conn.execute("SELECT COUNT(*) FROM managers").fetchone()[0]
        problems_new = conn.execute("SELECT COUNT(*) FROM problems WHERE status = 'new'").fetchone()[0]
        problems_total = conn.execute("SELECT COUNT(*) FROM problems").fetchone()[0]
        reviews_total = conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
        last = conn.execute("SELECT created_at FROM leads ORDER BY id DESC LIMIT 1").fetchone()
    tariffs_count = len(get_tariffs())
    addons_count = len(get_addons())
    contents_count = len(get_cleaning_contents())
    pages_count = len(get_info_pages(include_hidden=True))
    buttons_count = len(get_menu_buttons(include_hidden=True))
    questions_count = len(get_extra_questions(include_hidden=True))
    last_text = last[0] if last else "заявок пока нет"
    password_warning = ""
    if DEFAULT_PASSWORD_WARNING:
        password_warning = '<div class="card" style="border-color:var(--danger);"><h2 style="color:var(--danger);">⚠️ Смените пароль админки</h2><p>Используется пароль по умолчанию <code>change_me</code>. Задайте ADMIN_PASSWORD в файле .env.</p></div>'
    problems_alert = f'<p style="color:var(--danger); font-weight:700;">Новых: {problems_new}</p>' if problems_new else '<p class="muted">Новых нет</p>'
    return page(
        "Главная",
        f"""
        {password_warning}
        <div class="grid">
          <div class="card"><h2>{total}</h2><p class="muted">Всего заявок</p><p>Последняя: {e(last_text)}</p><a class="btn" href="/leads">Открыть заявки</a></div>
          <div class="card"><h2>{chats_total}</h2><p class="muted">Чатов с клиентами</p><a class="btn" href="/chats">Открыть чаты</a></div>
          <div class="card"><h2>{problems_total}</h2><p class="muted">Проблем от клиентов</p>{problems_alert}<a class="btn" href="/problems">Открыть проблемы</a></div>
          <div class="card"><h2>{reviews_total}</h2><p class="muted">Отзывов</p><a class="btn" href="/reviews">Открыть отзывы</a></div>
          <div class="card"><h2>{managers_total}</h2><p class="muted">Менеджеров</p><a class="btn" href="/managers">Настроить</a></div>
          <div class="card"><h2>{tariffs_count}</h2><p class="muted">Видов уборки</p><a class="btn" href="/tariffs">Редактировать</a></div>
          <div class="card"><h2>{addons_count}</h2><p class="muted">Дополнительных услуг</p><a class="btn" href="/addons">Редактировать</a></div>
          <div class="card"><h2>{contents_count}</h2><p class="muted">Разделов состава уборки</p><a class="btn" href="/contents">Редактировать состав</a></div>
          <div class="card"><h2>{buttons_count}</h2><p class="muted">Кнопок меню</p><a class="btn" href="/menu">Редактировать меню</a></div>
          <div class="card"><h2>{pages_count}</h2><p class="muted">Инфо-страниц</p><a class="btn" href="/pages">Редактировать страницы</a></div>
          <div class="card"><h2>{questions_count}</h2><p class="muted">Доп. вопросов</p><a class="btn" href="/questions">Редактировать вопросы</a></div>
        </div>
        <div class="card">
          <h2>v11</h2>
          <p>Добавлены: редактирование текстов бота, главного меню, информационных страниц с файлами и дополнительных вопросов к заявке.</p>
        </div>
        """,
    )


@app.get("/leads", response_class=HTMLResponse)
async def leads(_: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at, full_name, username, phone, object_type, service_type,
                   area_m2, desired_date, total_price, status, attachments, status_updated_at, reminder_sent_at
            FROM leads
            ORDER BY id DESC
            LIMIT 200
            """
        ).fetchall()
    trs = "".join(
        f"""
        <tr>
          <td><a href="/leads/{row['id']}">#{row['id']}</a></td>
          <td>{e(row['created_at'])}</td>
          <td>{e(row['full_name'])}<br><span class="muted">{e(row['username'])}</span></td>
          <td>{e(row['phone'])}</td>
          <td>{e(row['object_type'])}</td>
          <td>{e(row['service_type'])}</td>
          <td>{e(row['area_m2'])}</td>
          <td>{e(row['desired_date'])}</td>
          <td>{'индивидуально' if row['total_price'] is None else e(row['total_price']) + ' ₽'}</td>
          <td>{status_badge(row['status'], LEAD_STATUS_LABELS)}<br><span class="muted">{e(row['status_updated_at'] or '')}</span></td>
          <td>{len(json.loads(row['attachments'] or '[]')) if row['attachments'] else 0}</td>
        </tr>
        """
        for row in rows
    )
    if not rows:
        trs = "<tr><td colspan='11'>Заявок пока нет</td></tr>"
    return page(
        "Заявки",
        f"""
        <div class="card">
          <h2>Заявки</h2>
          <p class="muted">Последние 200 заявок из базы SQLite.</p>
          <table>
            <thead><tr><th>ID</th><th>Дата</th><th>Клиент</th><th>Телефон</th><th>Объект</th><th>Уборка</th><th>м²</th><th>Дата уборки</th><th>Сумма</th><th>Статус</th><th>Файлы</th></tr></thead>
            <tbody>{trs}</tbody>
          </table>
        </div>
        """,
    )


@app.get("/leads/{lead_id}", response_class=HTMLResponse)
async def lead_detail(lead_id: int, _: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        lead_reviews = conn.execute("SELECT * FROM reviews WHERE lead_id = ? ORDER BY id DESC", (lead_id,)).fetchall()
        lead_problems = conn.execute("SELECT * FROM problems WHERE lead_id = ? ORDER BY id DESC", (lead_id,)).fetchall()
    if not row:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    attachments_count = 0
    try:
        attachments_count = len(json.loads(row["attachments"] or "[]"))
    except Exception:
        attachments_count = 0
    fields = [
        ("Дата", row["created_at"]),
        ("Статус обновлён", row["status_updated_at"] if "status_updated_at" in row.keys() else ""),
        ("Напоминание отправлено", row["reminder_sent_at"] if "reminder_sent_at" in row.keys() else ""),
        ("Мессенджер", row["messenger"]),
        ("Telegram ID", row["user_id"]),
        ("Клиент", row["full_name"]),
        ("Username", row["username"]),
        ("Телефон", row["phone"]),
        ("Объект", row["object_type"]),
        ("Тип уборки", row["service_type"]),
        ("Площадь", f"{row['area_m2']} м²" if row["area_m2"] else ""),
        ("Доп. услуги", row["addons"]),
        ("Желаемая дата", row["desired_date"]),
        ("Адрес / район", row["address"]),
        ("Выезд", row["travel"]),
        ("Комментарий", row["comment"]),
        ("Фото/видео", f"{attachments_count} файл(ов)"),
        ("Стоимость", f"{row['total_price']} ₽" if row["total_price"] else "индивидуально"),
    ]
    rows = f"<tr><th>Статус</th><td>{status_badge(row['status'], LEAD_STATUS_LABELS)}</td></tr>"
    rows += "".join(f"<tr><th>{e(name)}</th><td>{e(value).replace(chr(10), '<br>')}</td></tr>" for name, value in fields)

    reviews_card = ""
    if lead_reviews:
        review_rows = "".join(
            f"<tr><td>{e(r['created_at'])}</td><td>{e(r['full_name'])}</td><td>{e(r['text']).replace(chr(10), '<br>')}</td></tr>"
            for r in lead_reviews
        )
        reviews_card = f'''
        <div class="card">
          <h2>⭐ Отзывы по заявке</h2>
          <table><thead><tr><th>Дата</th><th>Клиент</th><th>Отзыв</th></tr></thead><tbody>{review_rows}</tbody></table>
        </div>
        '''

    problems_card = ""
    if lead_problems:
        problem_rows = "".join(
            f"<tr><td>#{p['id']}</td><td>{e(p['created_at'])}</td><td>{status_badge(p['status'], PROBLEM_STATUS_LABELS, PROBLEM_BADGE_CLASS)}</td><td>{e(p['text']).replace(chr(10), '<br>')}</td></tr>"
            for p in lead_problems
        )
        problems_card = f'''
        <div class="card">
          <h2>⚠️ Проблемы по заявке</h2>
          <table><thead><tr><th>ID</th><th>Дата</th><th>Статус</th><th>Описание</th></tr></thead><tbody>{problem_rows}</tbody></table>
          <p><a class="btn secondary" href="/problems">Все проблемы</a></p>
        </div>
        '''

    return page(
        f"Заявка #{lead_id}",
        f"""
        <div class="card">
          <h2>Заявка #{lead_id}</h2>
          <p><a class="btn secondary" href="/leads">← Назад к заявкам</a></p>
          <table>{rows}</table>
        </div>
        {reviews_card}
        {problems_card}
        """,
    )


def service_checkboxes(name: str, selected: list[str] | tuple[str, ...]) -> str:
    tariffs = get_tariffs()
    selected_set = set(selected or ["*"])
    common_checked = "checked" if "*" in selected_set else ""
    checks = [f'<label><input type="checkbox" name="{e(name)}" value="*" {common_checked}> Общая для всех</label>']
    for key, tariff in tariffs.items():
        checked = "checked" if key in selected_set else ""
        checks.append(f'<label><input type="checkbox" name="{e(name)}" value="{e(key)}" {checked}> {e(tariff.emoji)} {e(tariff.title)}</label>')
    return '<div class="checks">' + ''.join(checks) + '</div>'




def action_select(name: str, selected: str = "text") -> str:
    options = {
        "calc": "Открыть расчёт",
        "contents": "Что входит в уборку",
        "services": "Наши услуги",
        "business": "Для бизнеса",
        "chat": "Чат с менеджером",
        "payments": "Способы оплаты",
        "contact": "Связаться с менеджером",
        "page": "Информационная страница",
        "url": "Открыть ссылку",
    }
    return '<select name="{}">{}</select>'.format(
        e(name),
        ''.join(f'<option value="{e(value)}" {"selected" if value == selected else ""}>{e(label)}</option>' for value, label in options.items())
    )


@app.get("/texts", response_class=HTMLResponse)
async def bot_texts(_: str = Depends(require_auth)) -> HTMLResponse:
    texts = get_bot_texts()
    labels = {
        "hello": "Приветствие /start",
        "payments": "Способы оплаты",
        "business": "Для бизнеса",
        "contact": "Контакты",
        "services_footer": "Приписка в услугах",
        "chat_start": "Старт чата с менеджером",
        "chat_wait": "Сообщение после передачи чата менеджерам",
        "order_sent": "Текст после отправки заявки",
        "order_cancelled": "Текст после отмены заявки",
        "review_request": "Запрос отзыва",
        "review_thanks": "Спасибо за отзыв",
    }
    cards = []
    for key, default in DEFAULT_BOT_TEXTS.items():
        cards.append(f'''
        <input type="hidden" name="text_keys" value="{e(key)}">
        <div class="card">
          <h2>{e(labels.get(key, key))}</h2>
          <p class="muted">Ключ: {e(key)}. Можно использовать: {{company_name}}, {{company_site}}, {{manager_phone}}, {{working_hours}}</p>
          <textarea name="text.{e(key)}" style="min-height:130px;">{e(texts.get(key, default))}</textarea>
        </div>
        ''')
    intro = '<div class="card"><h2>Тексты бота</h2><p class="muted">Здесь можно менять основные сообщения без правки кода. Все изменения сохраняются одной кнопкой.</p></div>'
    return page("Тексты бота", f'<form method="post" action="/texts/bulk" class="bulk-edit">{intro}{"".join(cards)}{floating_actions()}</form>')


@app.post("/texts/bulk")
async def save_bot_texts_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    for key in form_multi.get("text_keys", []):
        update_bot_text(key, form.get(f"text.{key}", ""))
    return RedirectResponse("/texts", status_code=303)


@app.get("/menu", response_class=HTMLResponse)
async def menu_editor(_: str = Depends(require_auth)) -> HTMLResponse:
    cards = []
    for button in get_menu_buttons(include_hidden=True):
        key = button["id"]
        checked = "checked" if button.get("active", True) else ""
        cards.append(f'''
        <input type="hidden" name="button_ids" value="{e(key)}">
        <div class="card">
          <h2>{e(button.get('text'))}</h2>
          <div class="menu-row">
            <div><label>Порядок</label><input name="button.{e(key)}.sort_order" value="{e(button.get('sort_order'))}"></div>
            <div><label>Текст кнопки</label><input name="button.{e(key)}.text" value="{e(button.get('text'))}"></div>
            <div><label>Действие</label>{action_select(f"button.{key}.action", button.get('action', 'text'))}</div>
            <div><label>Цель / ссылка / ключ страницы</label><input name="button.{e(key)}.target" value="{e(button.get('target'))}" placeholder="contract или https://..."></div>
            <div><label>Показ</label><div class="checks"><label><input type="checkbox" name="button.{e(key)}.active" value="1" {checked}> Да</label></div></div>
          </div>
          <div class="delete-line"><label><input type="checkbox" name="button.{e(key)}.delete" value="1"> Удалить кнопку при сохранении</label></div>
        </div>
        ''')
    add_card = f'''
    <div class="card">
      <h2>Добавить кнопку</h2>
      <div class="menu-row">
        <div><label>Порядок</label><input name="new.sort_order" value="100"></div>
        <div><label>Текст кнопки</label><input name="new.text" placeholder="📄 Договор"></div>
        <div><label>Действие</label>{action_select("new.action", "page")}</div>
        <div><label>Цель / ссылка / ключ страницы</label><input name="new.target" placeholder="contract или https://..."></div>
        <div><label>Ключ</label><input name="new.id" placeholder="contract_btn"></div>
      </div>
    </div>
    '''
    intro = '<div class="card"><h2>Главное меню</h2><p class="muted">Можно менять кнопки, порядок, действие и видимость. Для действия “Информационная страница” в поле цели укажите ключ страницы.</p></div>'
    return page("Главное меню", f'<form method="post" action="/menu/bulk" class="bulk-edit">{intro}{add_card}{"".join(cards)}{floating_actions()}</form>')


@app.post("/menu/bulk")
async def save_menu_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    buttons = []
    for key in form_multi.get("button_ids", []):
        if form.get(f"button.{key}.delete") == "1":
            continue
        buttons.append({
            "id": key,
            "text": form.get(f"button.{key}.text", "Кнопка"),
            "action": form.get(f"button.{key}.action", "calc"),
            "target": form.get(f"button.{key}.target", ""),
            "active": form.get(f"button.{key}.active") == "1",
            "sort_order": int(float((form.get(f"button.{key}.sort_order") or "100").replace(",", "."))),
        })
    if form.get("new.text", "").strip():
        new_id = normalize_key(form.get("new.id") or form.get("new.text") or "button", "button")
        buttons.append({
            "id": new_id,
            "text": form.get("new.text", "Кнопка"),
            "action": form.get("new.action", "page"),
            "target": form.get("new.target", ""),
            "active": True,
            "sort_order": int(float((form.get("new.sort_order") or "100").replace(",", "."))),
        })
    save_menu_buttons(buttons)
    return RedirectResponse("/menu", status_code=303)


def file_rows(page_key: str, files: list[dict]) -> str:
    if not files:
        return '<p class="muted">Файлов пока нет</p>'
    rows = []
    for index, item in enumerate(files):
        rows.append(f'''
        <tr>
          <td>{e(item.get('filename', 'file'))}</td>
          <td>{e(item.get('content_type', ''))}</td>
          <td>
            <form method="post" action="/pages/{e(page_key)}/files/{index}/delete" onsubmit="return confirm('Удалить файл из страницы?')">
              <button class="danger" type="submit">Удалить</button>
            </form>
          </td>
        </tr>
        ''')
    return f'<table><thead><tr><th>Файл</th><th>Тип</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table>'


@app.get("/pages", response_class=HTMLResponse)
async def pages(_: str = Depends(require_auth)) -> HTMLResponse:
    cards = []
    for key, item in get_info_pages(include_hidden=True).items():
        active_checked = "checked" if item.get("active", True) else ""
        menu_checked = "checked" if item.get("show_in_menu", False) else ""
        cards.append(f'''
        <input type="hidden" name="page_keys" value="{e(key)}">
        <div class="card">
          <h2>{e(item.get('title'))}</h2>
          <div class="page-row">
            <div><label>Заголовок</label><input name="page.{e(key)}.title" value="{e(item.get('title'))}"></div>
            <div><label>Текст кнопки</label><input name="page.{e(key)}.button_text" value="{e(item.get('button_text'))}"></div>
            <div><label>Порядок</label><input name="page.{e(key)}.sort_order" value="{e(item.get('sort_order'))}"></div>
            <div><label>Ключ</label><input value="{e(key)}" readonly></div>
          </div>
          <label>Текст страницы</label>
          <textarea name="page.{e(key)}.text" style="min-height:160px;">{e(item.get('text'))}</textarea>
          <label>Ссылка, если нужна</label>
          <input name="page.{e(key)}.url" value="{e(item.get('url'))}" placeholder="https://...">
          <div class="checks">
            <label><input type="checkbox" name="page.{e(key)}.active" value="1" {active_checked}> Страница активна</label>
            <label><input type="checkbox" name="page.{e(key)}.show_in_menu" value="1" {menu_checked}> Показывать отдельной кнопкой в главном меню</label>
          </div>
          <h3>Файлы</h3>
          {file_rows(key, item.get('files', []))}
          <div class="delete-line"><label><input type="checkbox" name="page.{e(key)}.delete" value="1"> Удалить страницу при сохранении</label></div>
        </div>
        ''')
    add_card = '''
    <div class="card">
      <h2>Добавить информационную страницу</h2>
      <div class="page-row">
        <div><label>Заголовок</label><input name="new.title" placeholder="Договор"></div>
        <div><label>Текст кнопки</label><input name="new.button_text" placeholder="📄 Договор"></div>
        <div><label>Порядок</label><input name="new.sort_order" value="100"></div>
        <div><label>Ключ</label><input name="new.key" placeholder="contract"></div>
      </div>
      <label>Текст страницы</label>
      <textarea name="new.text" style="min-height:120px;" placeholder="Перед оформлением заказа вы можете ознакомиться с договором..."></textarea>
      <label>Ссылка, если нужна</label>
      <input name="new.url" placeholder="https://...">
      <div class="checks"><label><input type="checkbox" name="new.show_in_menu" value="1"> Показывать в главном меню</label></div>
    </div>
    '''
    upload_hint = '''
    <div class="card">
      <h2>Прикрепление файлов</h2>
      <p class="muted">Сначала создайте и сохраните страницу. После этого откройте загрузку файла по ссылке ниже.</p>
      <p><a class="btn secondary" href="/pages/upload">Загрузить файл к странице</a></p>
    </div>
    '''
    intro = '<div class="card"><h2>Информационные страницы</h2><p class="muted">Страницы можно выводить отдельными кнопками в меню или открывать через кнопку меню с действием “Информационная страница”. К странице можно прикрепить договор, прайс, регламент, фото, видео или другой файл.</p></div>'
    return page("Информационные страницы", f'<form method="post" action="/pages/bulk" class="bulk-edit">{intro}{add_card}{"".join(cards)}{floating_actions()}</form>{upload_hint}')


@app.post("/pages/bulk")
async def save_pages_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    current = get_info_pages(include_hidden=True)
    for key in form_multi.get("page_keys", []):
        if form.get(f"page.{key}.delete") == "1":
            delete_info_page(key)
            continue
        item = current.get(key, {})
        page_data = {
            "title": form.get(f"page.{key}.title", key),
            "button_text": form.get(f"page.{key}.button_text", form.get(f"page.{key}.title", key)),
            "text": form.get(f"page.{key}.text", ""),
            "url": form.get(f"page.{key}.url", ""),
            "active": form.get(f"page.{key}.active") == "1",
            "show_in_menu": form.get(f"page.{key}.show_in_menu") == "1",
            "sort_order": int(float((form.get(f"page.{key}.sort_order") or "100").replace(",", "."))),
            "files": item.get("files", []),
        }
        save_info_page(key, page_data)
    if form.get("new.title", "").strip():
        new_key = normalize_key(form.get("new.key") or form.get("new.title"), "page")
        save_info_page(new_key, {
            "title": form.get("new.title", new_key),
            "button_text": form.get("new.button_text") or form.get("new.title", new_key),
            "text": form.get("new.text", ""),
            "url": form.get("new.url", ""),
            "active": True,
            "show_in_menu": form.get("new.show_in_menu") == "1",
            "sort_order": int(float((form.get("new.sort_order") or "100").replace(",", "."))),
            "files": [],
        })
    return RedirectResponse("/pages", status_code=303)


@app.get("/pages/upload", response_class=HTMLResponse)
async def upload_page_file_form(_: str = Depends(require_auth)) -> HTMLResponse:
    options = ''.join(f'<option value="{e(key)}">{e(page.get("title"))} — {e(key)}</option>' for key, page in get_info_pages(include_hidden=True).items())
    if not options:
        options = '<option value="">Сначала создайте страницу</option>'
    return page("Загрузка файла", f'''
    <div class="card">
      <h2>Загрузить файл к информационной странице</h2>
      <form method="post" action="/pages/upload" enctype="multipart/form-data">
        <label>Страница</label>
        <select name="page_key">{options}</select>
        <label>Файл</label>
        <input type="file" name="file" required>
        <p><button type="submit">Загрузить</button> <a class="btn secondary" href="/pages">Назад</a></p>
      </form>
    </div>
    ''')


def safe_upload_name(filename: str) -> str:
    name = Path(filename or "file").name.replace(" ", "_")
    allowed = []
    for ch in name:
        if ch.isalnum() or ch in ".-_()":
            allowed.append(ch)
    result = ''.join(allowed).strip(".")
    return result or "file"


@app.post("/pages/upload")
async def upload_page_file(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form = await request.form()
    page_key = str(form.get("page_key") or "").strip()
    upload = form.get("file")
    if not page_key or not upload or not hasattr(upload, "filename"):
        raise HTTPException(status_code=400, detail="Не выбрана страница или файл")
    # page_key обязательно должен быть ключом реально существующей страницы — иначе через
    # произвольный page_key (например, начинающийся с "/" или содержащий "..") можно было
    # записать файл за пределы папки uploads/info_pages.
    if page_key not in get_info_pages(include_hidden=True):
        raise HTTPException(status_code=400, detail="Неизвестная страница")
    filename = safe_upload_name(upload.filename)
    folder = Path("uploads") / "info_pages" / normalize_key(page_key, "page")
    folder.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{filename}"
    path = folder / stored_name
    with path.open("wb") as out:
        shutil.copyfileobj(upload.file, out)
    add_info_page_file(page_key, {
        "filename": filename,
        "path": str(path),
        "content_type": getattr(upload, "content_type", "") or "application/octet-stream",
    })
    return RedirectResponse("/pages", status_code=303)


@app.post("/pages/{page_key}/files/{index}/delete")
async def delete_page_file(page_key: str, index: int, _: str = Depends(require_auth)) -> RedirectResponse:
    pages = get_info_pages(include_hidden=True)
    item = pages.get(page_key, {})
    files = item.get("files", [])
    if 0 <= index < len(files):
        path = files[index].get("path")
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass
    delete_info_page_file(page_key, index)
    return RedirectResponse("/pages", status_code=303)


@app.get("/questions", response_class=HTMLResponse)
async def questions(_: str = Depends(require_auth)) -> HTMLResponse:
    cards = []
    for q in get_extra_questions(include_hidden=True):
        key = q["id"]
        checked = "checked" if q.get("active", True) else ""
        required_checked = "checked" if q.get("required", False) else ""
        buttons_selected = "selected" if q.get("answer_type") == "buttons" else ""
        text_selected = "selected" if q.get("answer_type") != "buttons" else ""
        cards.append(f'''
        <input type="hidden" name="question_ids" value="{e(key)}">
        <div class="card">
          <h2>{e(q.get('question'))}</h2>
          <div class="grid">
            <div><label>Порядок</label><input name="q.{e(key)}.sort_order" value="{e(q.get('sort_order'))}"></div>
            <div><label>Тип ответа</label><select name="q.{e(key)}.answer_type"><option value="text" {text_selected}>Текст</option><option value="buttons" {buttons_selected}>Кнопки</option></select></div>
          </div>
          <label>Вопрос</label>
          <textarea name="q.{e(key)}.question">{e(q.get('question'))}</textarea>
          <label>Варианты для кнопок — каждый с новой строки</label>
          <textarea name="q.{e(key)}.options">{e(q.get('options'))}</textarea>
          <div class="checks"><label><input type="checkbox" name="q.{e(key)}.active" value="1" {checked}> Активен</label><label><input type="checkbox" name="q.{e(key)}.required" value="1" {required_checked}> Обязательный</label></div>
          <div class="delete-line"><label><input type="checkbox" name="q.{e(key)}.delete" value="1"> Удалить вопрос при сохранении</label></div>
        </div>
        ''')
    add_card = '''
    <div class="card">
      <h2>Добавить дополнительный вопрос</h2>
      <div class="grid">
        <div><label>Порядок</label><input name="new.sort_order" value="100"></div>
        <div><label>Тип ответа</label><select name="new.answer_type"><option value="text">Текст</option><option value="buttons">Кнопки</option></select></div>
        <div><label>Ключ</label><input name="new.id" placeholder="pets"></div>
      </div>
      <label>Вопрос</label>
      <textarea name="new.question" placeholder="Есть ли животные?"></textarea>
      <label>Варианты для кнопок — каждый с новой строки</label>
      <textarea name="new.options" placeholder="Да
Нет"></textarea>
      <div class="checks"><label><input type="checkbox" name="new.required" value="1"> Обязательный</label></div>
    </div>
    '''
    intro = '<div class="card"><h2>Дополнительные вопросы к заявке</h2><p class="muted">Вопросы задаются после комментария клиента и перед прикреплением фото/видео. Ответы попадают в предварительный расчёт и заявку менеджеру. На цену пока не влияют.</p></div>'
    return page("Дополнительные вопросы", f'<form method="post" action="/questions/bulk" class="bulk-edit">{intro}{add_card}{"".join(cards)}{floating_actions()}</form>')


@app.post("/questions/bulk")
async def save_questions_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    questions = []
    for key in form_multi.get("question_ids", []):
        if form.get(f"q.{key}.delete") == "1":
            continue
        text = form.get(f"q.{key}.question", "").strip()
        if not text:
            continue
        questions.append({
            "id": key,
            "question": text,
            "answer_type": form.get(f"q.{key}.answer_type", "text"),
            "options": form.get(f"q.{key}.options", ""),
            "active": form.get(f"q.{key}.active") == "1",
            "required": form.get(f"q.{key}.required") == "1",
            "sort_order": int(float((form.get(f"q.{key}.sort_order") or "100").replace(",", "."))),
        })
    new_text = form.get("new.question", "").strip()
    if new_text:
        new_id = normalize_key(form.get("new.id") or new_text, "question")
        questions.append({
            "id": new_id,
            "question": new_text,
            "answer_type": form.get("new.answer_type", "text"),
            "options": form.get("new.options", ""),
            "active": True,
            "required": form.get("new.required") == "1",
            "sort_order": int(float((form.get("new.sort_order") or "100").replace(",", "."))),
        })
    save_extra_questions(questions)
    return RedirectResponse("/questions", status_code=303)


@app.get("/tariffs", response_class=HTMLResponse)
async def tariffs(_: str = Depends(require_auth)) -> HTMLResponse:
    cards = []
    for key, tariff in get_tariffs().items():
        active_checked = "checked" if tariff.active else ""
        active_badge = '<span class="badge ok">Активен</span>' if tariff.active else '<span class="badge off">Скрыт</span>'
        cards.append(
            f"""
            <input type="hidden" name="tariff_keys" value="{e(key)}">
            <div class="card">
              <h2>{e(tariff.emoji)} {e(tariff.title)} {active_badge}</h2>
              <div class="row">
                <div><label>Эмодзи</label><input name="tariff.{e(key)}.emoji" value="{e(tariff.emoji)}"></div>
                <div><label>Название</label><input name="tariff.{e(key)}.title" value="{e(tariff.title)}"></div>
                <div><label>Цена за м²</label><input name="tariff.{e(key)}.price_per_m2" value="{'' if tariff.price_per_m2 is None else e(tariff.price_per_m2)}" placeholder="индив."></div>
                <div><label>Минимум</label><input name="tariff.{e(key)}.min_price" value="{'' if tariff.min_price is None else e(tariff.min_price)}" placeholder="индив."></div>
                <div><label>Порядок</label><input name="tariff.{e(key)}.sort_order" value="{e(tariff.sort_order)}"></div>
              </div>
              <div class="checks"><label><input type="checkbox" name="tariff.{e(key)}.active" value="1" {active_checked}> Показывать клиентам</label></div>
              <label>Примечание</label>
              <textarea name="tariff.{e(key)}.note">{e(tariff.note)}</textarea>
              <div class="delete-line"><label><input type="checkbox" name="tariff.{e(key)}.delete" value="1"> Удалить этот вид уборки при сохранении</label></div>
            </div>
            """
        )
    add_card = """
        <div class="card">
          <h2>Добавить вид уборки</h2>
          <p class="muted">Заполните поля и нажмите общую кнопку “Сохранить изменения”. Если название пустое — новый вид не добавится.</p>
          <div class="row">
            <div><label>Эмодзи</label><input name="new.emoji" value="🧼"></div>
            <div><label>Название</label><input name="new.title" placeholder="Уборка после потопа"></div>
            <div><label>Цена за м²</label><input name="new.price_per_m2" placeholder="700"></div>
            <div><label>Минимум</label><input name="new.min_price" placeholder="12000"></div>
            <div><label>Порядок</label><input name="new.sort_order" value="100"></div>
          </div>
          <label>Ключ латиницей, можно оставить пустым</label>
          <input name="new.key" placeholder="flood_cleaning">
          <label>Примечание</label>
          <textarea name="new.note"></textarea>
        </div>
    """
    return page("Виды уборки", f'<form method="post" action="/tariffs/bulk" class="bulk-edit">{add_card}{"".join(cards)}{floating_actions()}</form>')


@app.post("/tariffs/bulk")
async def save_tariffs_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    for key in form_multi.get("tariff_keys", []):
        if form.get(f"tariff.{key}.delete") == "1":
            delete_tariff(key)
            continue
        update_tariff(
            key,
            form.get(f"tariff.{key}.title", ""),
            form.get(f"tariff.{key}.price_per_m2", ""),
            form.get(f"tariff.{key}.min_price", ""),
            form.get(f"tariff.{key}.note", ""),
            form.get(f"tariff.{key}.emoji", "▫️"),
            form.get(f"tariff.{key}.active", "") == "1",
            form.get(f"tariff.{key}.sort_order", "100"),
        )
    new_title = form.get("new.title", "").strip()
    if new_title:
        new_key = normalize_key(form.get("new.key") or new_title, "service")
        update_tariff(
            new_key,
            new_title,
            form.get("new.price_per_m2", ""),
            form.get("new.min_price", ""),
            form.get("new.note", ""),
            form.get("new.emoji", "▫️"),
            True,
            form.get("new.sort_order", "100"),
        )
    return RedirectResponse("/tariffs", status_code=303)


@app.get("/addons", response_class=HTMLResponse)
async def addons(_: str = Depends(require_auth)) -> HTMLResponse:
    cards = []
    for key, addon in get_addons().items():
        cards.append(
            f"""
            <input type="hidden" name="addon_keys" value="{e(key)}">
            <div class="card">
              <h2>{e(addon.title)}</h2>
              <div class="addon-row">
                <div><label>Название</label><input name="addon.{e(key)}.title" value="{e(addon.title)}"></div>
                <div><label>Цена</label><input name="addon.{e(key)}.price" value="{e(addon.price)}"></div>
                <div><label>Ед.</label><input name="addon.{e(key)}.unit" value="{e(addon.unit)}"></div>
              </div>
              <label>Где показывать</label>
              {service_checkboxes(f"addon.{key}.service_keys", list(addon.service_keys))}
              <div class="delete-line"><label><input type="checkbox" name="addon.{e(key)}.delete" value="1"> Удалить эту услугу при сохранении</label></div>
            </div>
            """
        )
    add_card = f"""
        <div class="card">
          <h2>Добавить дополнительную услугу</h2>
          <p class="muted">Заполните поля и нажмите общую кнопку “Сохранить изменения”. Если название пустое — новая услуга не добавится.</p>
          <div class="addon-row">
            <div><label>Название</label><input name="new.title" placeholder="Уборка балкона"></div>
            <div><label>Цена</label><input name="new.price" placeholder="1000"></div>
            <div><label>Ед.</label><input name="new.unit" value="шт."></div>
          </div>
          <label>Ключ латиницей, можно оставить пустым</label>
          <input name="new.key" placeholder="balcony">
          <label>Где показывать</label>
          {service_checkboxes('new.service_keys', ['*'])}
        </div>
    """
    return page("Доп. услуги", f'<form method="post" action="/addons/bulk" class="bulk-edit">{add_card}{"".join(cards)}{floating_actions()}</form>')


@app.post("/addons/bulk")
async def save_addons_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    for key in form_multi.get("addon_keys", []):
        if form.get(f"addon.{key}.delete") == "1":
            delete_addon(key)
            continue
        service_keys = form_multi.get(f"addon.{key}.service_keys", ["*"])
        update_addon(
            key,
            form.get(f"addon.{key}.title", ""),
            form.get(f"addon.{key}.price", "0"),
            form.get(f"addon.{key}.unit", "шт."),
            service_keys,
        )
    new_title = form.get("new.title", "").strip()
    if new_title:
        new_key = normalize_key(form.get("new.key") or new_title, "addon")
        update_addon(
            new_key,
            new_title,
            form.get("new.price", "0"),
            form.get("new.unit", "шт."),
            form_multi.get("new.service_keys", ["*"]),
        )
    return RedirectResponse("/addons", status_code=303)


@app.get("/contents", response_class=HTMLResponse)
async def contents(_: str = Depends(require_auth)) -> HTMLResponse:
    contents_map = get_cleaning_contents()
    cards = []
    for key, tariff in get_tariffs().items():
        content = contents_map.get(key)
        if not content:
            continue
        cards.append(
            f"""
            <input type="hidden" name="content_keys" value="{e(key)}">
            <div class="card">
              <h2>{e(tariff.emoji)} {e(tariff.title)}</h2>
              <label>Заголовок</label>
              <input name="content.{e(key)}.title" value="{e(content.title)}">
              <label>Краткое описание</label>
              <textarea name="content.{e(key)}.description">{e(content.description)}</textarea>
              <label>Что входит</label>
              <textarea name="content.{e(key)}.included" style="min-height:150px;">{e(content.included)}</textarea>
              <label>Что не входит</label>
              <textarea name="content.{e(key)}.not_included" style="min-height:120px;">{e(content.not_included)}</textarea>
              <label>Дополнительно можно добавить</label>
              <textarea name="content.{e(key)}.extra" style="min-height:110px;">{e(content.extra)}</textarea>
              <label>Важное примечание</label>
              <textarea name="content.{e(key)}.note">{e(content.note)}</textarea>
            </div>
            """
        )
    intro = """
        <div class="card">
          <h2>Состав уборки</h2>
          <p class="muted">Эти тексты показываются клиенту по кнопке “📋 Что входит в уборку” и во время расчёта после выбора типа уборки.</p>
          <p class="muted">Все изменения на странице сохраняются одной плавающей кнопкой.</p>
        </div>
    """
    return page("Состав уборки", f'<form method="post" action="/contents/bulk" class="bulk-edit">{intro}{"".join(cards)}{floating_actions()}</form>')


@app.post("/contents/bulk")
async def save_contents_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form = await read_form(request)
    form_multi = await read_form_multi(request)
    for key in form_multi.get("content_keys", []):
        update_cleaning_content(
            key,
            form.get(f"content.{key}.title", ""),
            form.get(f"content.{key}.description", ""),
            form.get(f"content.{key}.included", ""),
            form.get(f"content.{key}.not_included", ""),
            form.get(f"content.{key}.extra", ""),
            form.get(f"content.{key}.note", ""),
        )
    return RedirectResponse("/contents", status_code=303)


@app.get("/chats", response_class=HTMLResponse)
async def chats(_: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at, updated_at, client_full_name, client_username, client_phone,
                   status, manager_full_name, first_message, last_message
            FROM chat_sessions
            ORDER BY id DESC
            LIMIT 200
            """
        ).fetchall()
    trs = "".join(
        f"""
        <tr>
          <td><a href="/chats/{row['id']}">#{row['id']}</a></td>
          <td>{e(row['created_at'])}<br><span class="muted">обновлён: {e(row['updated_at'])}</span></td>
          <td>{e(row['client_full_name'])}<br><span class="muted">{e(row['client_username'])}</span><br><span class="muted">{e(row['client_phone'])}</span></td>
          <td>{status_badge(row['status'], CHAT_STATUS_LABELS)}</td>
          <td>{e(row['manager_full_name'] or 'не назначен')}</td>
          <td>{e(row['last_message'] or row['first_message'] or '')}</td>
        </tr>
        """
        for row in rows
    )
    if not rows:
        trs = "<tr><td colspan='6'>Чатов пока нет</td></tr>"
    return page(
        "Чаты",
        f"""
        <div class="card">
          <h2>Чаты с клиентами</h2>
          <p class="muted">Последние 200 чатов. Сообщения показываются в карточке чата.</p>
          <table>
            <thead><tr><th>ID</th><th>Дата</th><th>Клиент</th><th>Статус</th><th>Менеджер</th><th>Последнее сообщение</th></tr></thead>
            <tbody>{trs}</tbody>
          </table>
        </div>
        """,
    )


@app.get("/chats/{chat_id}", response_class=HTMLResponse)
async def chat_detail(chat_id: int, _: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        chat = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (chat_id,)).fetchone()
        messages = conn.execute("SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id ASC", (chat_id,)).fetchall()
    if not chat:
        raise HTTPException(status_code=404, detail="Чат не найден")
    fields = [
        ("Дата создания", chat["created_at"]),
        ("Статус", chat["status"]),
        ("Клиент", chat["client_full_name"]),
        ("Username", chat["client_username"]),
        ("Телефон", chat["client_phone"]),
        ("Telegram ID клиента", chat["client_user_id"]),
        ("Менеджер", chat["manager_full_name"] or "не назначен"),
        ("Telegram ID менеджера", chat["manager_user_id"] or ""),
        ("Первое сообщение", chat["first_message"]),
        ("Последнее сообщение", chat["last_message"]),
    ]
    info_rows = "".join(f"<tr><th>{e(name)}</th><td>{e(value).replace(chr(10), '<br>')}</td></tr>" for name, value in fields)
    msg_rows = "".join(
        f"""
        <tr>
          <td>{e(msg['created_at'])}</td>
          <td>{'Клиент' if msg['sender_role'] == 'client' else 'Менеджер'}</td>
          <td>{e(msg['text']).replace(chr(10), '<br>')}<br><span class="muted">{e(msg['attachment_type'] or '')}</span></td>
        </tr>
        """
        for msg in messages
    ) or "<tr><td colspan='3'>Сообщений пока нет</td></tr>"
    return page(
        f"Чат #{chat_id}",
        f"""
        <div class="card">
          <h2>Чат #{chat_id}</h2>
          <p><a class="btn secondary" href="/chats">← Назад к чатам</a></p>
          <table>{info_rows}</table>
        </div>
        <div class="card">
          <h2>История сообщений</h2>
          <table>
            <thead><tr><th>Дата</th><th>Кто</th><th>Сообщение</th></tr></thead>
            <tbody>{msg_rows}</tbody>
          </table>
        </div>
        """,
    )


@app.get("/problems", response_class=HTMLResponse)
async def problems(_: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM problems
            ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'in_work' THEN 1 ELSE 2 END, id DESC
            LIMIT 200
            """
        ).fetchall()
    trs = ""
    for row in rows:
        lead_link = f'<a href="/leads/{row["lead_id"]}">#{row["lead_id"]}</a>' if row["lead_id"] else "—"
        chat_link = f'<a href="/chats/{row["chat_session_id"]}">#{row["chat_session_id"]}</a>' if row["chat_session_id"] else "—"
        resolve_form = ""
        if row["status"] != "resolved":
            resolve_form = f'''
            <form method="post" action="/problems/{row["id"]}/resolve" onsubmit="return confirm('Отметить проблему №{row["id"]} решённой?')">
              <button class="ok" type="submit">✅ Решена</button>
            </form>
            '''
        trs += f"""
        <tr>
          <td>#{row['id']}</td>
          <td>{e(row['created_at'])}<br><span class="muted">обновлена: {e(row['updated_at'])}</span></td>
          <td>{e(row['client_full_name'])}<br><span class="muted">{e(row['client_username'])}</span><br><span class="muted">{e(row['client_phone'])}</span></td>
          <td>{lead_link}</td>
          <td>{e(row['text']).replace(chr(10), '<br>')}</td>
          <td>{status_badge(row['status'], PROBLEM_STATUS_LABELS, PROBLEM_BADGE_CLASS)}</td>
          <td>{e(row['manager_full_name'] or 'не назначен')}<br>чат: {chat_link}</td>
          <td>{resolve_form}</td>
        </tr>
        """
    if not rows:
        trs = "<tr><td colspan='8'>Проблем пока нет</td></tr>"
    return page(
        "Проблемы",
        f"""
        <div class="card">
          <h2>Проблемы от клиентов</h2>
          <p class="muted">Сообщения по кнопке «Сообщить о проблеме». Новые показываются первыми. Менеджер может взять проблему и открыть чат с клиентом кнопками в Telegram, либо отметить решённой здесь.</p>
          <table>
            <thead><tr><th>ID</th><th>Дата</th><th>Клиент</th><th>Заявка</th><th>Описание</th><th>Статус</th><th>Менеджер</th><th></th></tr></thead>
            <tbody>{trs}</tbody>
          </table>
        </div>
        """,
    )


@app.post("/problems/{problem_id}/resolve")
async def resolve_problem_admin(problem_id: int, _: str = Depends(require_auth)) -> RedirectResponse:
    now = __import__('datetime').datetime.now().isoformat(timespec="seconds")
    with db_conn() as conn:
        conn.execute("UPDATE problems SET status = 'resolved', updated_at = ? WHERE id = ?", (now, problem_id))
        conn.commit()
    return RedirectResponse("/problems", status_code=303)


@app.get("/reviews", response_class=HTMLResponse)
async def reviews(_: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM reviews ORDER BY id DESC LIMIT 200").fetchall()
    trs = "".join(
        f"""
        <tr>
          <td>#{row['id']}</td>
          <td>{e(row['created_at'])}</td>
          <td>{e(row['full_name'])}<br><span class="muted">{e(row['username'])}</span></td>
          <td>{f'<a href="/leads/{row["lead_id"]}">#{row["lead_id"]}</a>' if row['lead_id'] else '—'}</td>
          <td>{e(row['text']).replace(chr(10), '<br>')}</td>
        </tr>
        """
        for row in rows
    )
    if not rows:
        trs = "<tr><td colspan='5'>Отзывов пока нет</td></tr>"
    return page(
        "Отзывы",
        f"""
        <div class="card">
          <h2>Отзывы клиентов</h2>
          <p class="muted">Отзывы, оставленные в чате бота. Привязаны к заявке, если её удалось определить.</p>
          <table>
            <thead><tr><th>ID</th><th>Дата</th><th>Клиент</th><th>Заявка</th><th>Отзыв</th></tr></thead>
            <tbody>{trs}</tbody>
          </table>
        </div>
        """,
    )


@app.get("/managers", response_class=HTMLResponse)
async def managers(_: str = Depends(require_auth)) -> HTMLResponse:
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM managers ORDER BY active DESC, full_name ASC").fetchall()
    cards = []
    for row in rows:
        checked = "checked" if int(row["active"] or 0) == 1 else ""
        cards.append(
            f"""
            <input type="hidden" name="manager_ids" value="{e(row['telegram_id'])}">
            <div class="card">
              <h2>{e(row['full_name'] or row['telegram_id'])}</h2>
              <div class="grid">
                <div><label>Telegram ID</label><input name="manager.{e(row['telegram_id'])}.telegram_id" value="{e(row['telegram_id'])}" readonly></div>
                <div><label>Имя</label><input name="manager.{e(row['telegram_id'])}.full_name" value="{e(row['full_name'])}"></div>
                <div><label>Username</label><input name="manager.{e(row['telegram_id'])}.username" value="{e(row['username'])}"></div>
              </div>
              <div class="checks"><label><input type="checkbox" name="manager.{e(row['telegram_id'])}.active" value="1" {checked}> Активен</label></div>
              <div class="delete-line"><label><input type="checkbox" name="manager.{e(row['telegram_id'])}.delete" value="1"> Удалить менеджера при сохранении</label></div>
            </div>
            """
        )
    add_card = """
        <div class="card">
          <h2>Добавить менеджера вручную</h2>
          <p class="muted">Менеджер может узнать свой ID командой /myid в личке с ботом. Также менеджер автоматически добавляется, когда берёт чат в работу.</p>
          <div class="grid">
            <div><label>Telegram ID</label><input name="new.telegram_id" placeholder="123456789"></div>
            <div><label>Имя</label><input name="new.full_name" placeholder="Алексей"></div>
            <div><label>Username</label><input name="new.username" placeholder="@username"></div>
          </div>
        </div>
    """
    return page("Менеджеры", f'<form method="post" action="/managers/bulk" class="bulk-edit">{add_card}{"".join(cards)}{floating_actions()}</form>')


@app.post("/managers/bulk")
async def save_managers_bulk(request: Request, _: str = Depends(require_auth)) -> RedirectResponse:
    form_multi = await read_form_multi(request)
    form = {key: values[-1] if values else "" for key, values in form_multi.items()}
    now = __import__('datetime').datetime.now().isoformat(timespec="seconds")
    with db_conn() as conn:
        for manager_id in form_multi.get("manager_ids", []):
            if form.get(f"manager.{manager_id}.delete") == "1":
                conn.execute("DELETE FROM managers WHERE telegram_id = ?", (manager_id,))
                continue
            conn.execute(
                "UPDATE managers SET full_name = ?, username = ?, active = ?, updated_at = ? WHERE telegram_id = ?",
                (
                    form.get(f"manager.{manager_id}.full_name", ""),
                    form.get(f"manager.{manager_id}.username", ""),
                    1 if form.get(f"manager.{manager_id}.active") == "1" else 0,
                    now,
                    manager_id,
                ),
            )
        new_id = form.get("new.telegram_id", "").strip()
        if new_id:
            conn.execute(
                """
                INSERT INTO managers (telegram_id, full_name, username, active, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET full_name = excluded.full_name, username = excluded.username, active = 1, updated_at = excluded.updated_at
                """,
                (new_id, form.get("new.full_name", ""), form.get("new.username", ""), now, now),
            )
        conn.commit()
    return RedirectResponse("/managers", status_code=303)
