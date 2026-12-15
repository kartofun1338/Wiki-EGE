import hmac
import html
import os
import secrets
import sys
import sqlite3
from ipaddress import ip_address, ip_network
from urllib.parse import urlparse

import streamlit as st
from starlette.datastructures import MutableHeaders
from starlette.middleware import Middleware
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Route

import db


SESSION_COOKIE = "wiki_ege_session"
CSRF_COOKIE = "wiki_ege_csrf"
SESSION_DAYS = db.SESSION_DAYS

# Заголовки для страниц, которые отдаёт сам сервер (вход, регистрация, кабинет).
# На них нет скриптов, поэтому политика CSP закрывает всё лишнее.
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
}

# Сообщения об успешных действиях в кабинете (в адресе передаётся только ключ).
FLASH_MESSAGES = {
    "password": "Пароль изменён. Остальные сессии завершены.",
    "login": "Логин изменён.",
    "favorite": "Материал убран из избранного.",
    "history": "История просмотров очищена.",
    "history-item": "Запись удалена из истории.",
    "progress": "Статус задания обновлён.",
    "studied": "Материал убран из изученных.",
    "exam": "Настройки экзамена сохранены.",
    "note": "Заметка сохранена.",
    "session": "Сессия завершена.",
}

STATUS_LABELS = {
    "pending": ("На проверке", "pending"),
    "approved": ("Опубликован", "approved"),
    "rejected": ("Отклонён", "rejected"),
}


class SecurityHeadersMiddleware:
    """Добавляет базовые защитные заголовки ко всем HTTP-ответам, включая Streamlit."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                if _production():
                    headers.setdefault(
                        "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
                    )
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _trusted_proxy_networks():
    value = os.environ.get("WIKIEGE_TRUSTED_PROXIES", "")
    if not value:
        return set()
    networks = set()
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.add(ip_network(item, strict=False))
        except ValueError:
            try:
                networks.add(ip_address(item))
            except ValueError:
                continue
    return networks


def _client_ip(request):
    peer = request.client.host if request.client else "unknown"
    try:
        peer_ip = ip_address(peer)
    except ValueError:
        return peer
    trusted = _trusted_proxy_networks()
    trusted_peer = False
    for network in trusted:
        if hasattr(network, "network_address"):
            if peer_ip.version == network.version and peer_ip in network:
                trusted_peer = True
                break
        elif peer_ip == network:
            trusted_peer = True
            break
    if not trusted_peer:
        return peer
    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded:
        return peer
    candidate = forwarded.split(",")[0].strip()
    try:
        ip_address(candidate)
        return candidate
    except ValueError:
        return peer


def _production():
    return os.environ.get("WIKIEGE_HTTPS", "0") == "1"


def _new_csrf():
    return secrets.token_urlsafe(32)


def _csrf_valid(request, form):
    cookie_token = request.cookies.get(CSRF_COOKIE)
    submitted = form.get("_csrf")
    if not cookie_token or not submitted:
        return False
    return hmac.compare_digest(str(cookie_token), str(submitted))


def _set_auth_cookies(response, session_id=None, csrf_token=None):
    if session_id is not None:
        response.set_cookie(
            SESSION_COOKIE,
            session_id,
            max_age=SESSION_DAYS * 24 * 60 * 60,
            httponly=True,
            secure=_production(),
            samesite="lax",
            path="/",
        )
    if csrf_token is not None:
        response.set_cookie(
            CSRF_COOKIE,
            csrf_token,
            max_age=SESSION_DAYS * 24 * 60 * 60,
            httponly=False,
            secure=_production(),
            samesite="strict",
            path="/",
        )


def _clear_auth_cookies(response):
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_production(), httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=_production(), httponly=False, samesite="strict")


def _html(document, status_code=200):
    return HTMLResponse(document, status_code=status_code, headers=PAGE_HEADERS)


def _redirect(url):
    return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})


def _csrf_failed():
    return _html("CSRF-проверка не пройдена.", 403)


def _identity(request):
    """Текущий пользователь по cookie или None. Нужны обе cookie: сессия и CSRF."""
    session_id = request.cookies.get(SESSION_COOKIE)
    csrf_token = request.cookies.get(CSRF_COOKIE)
    if not session_id or not csrf_token:
        return None
    return db.get_session(session_id, csrf_token=csrf_token)


def _fmt(value):
    return html.escape(str(value).replace("T", " ")[:16])


LOGIN_FIELDS = [
    '<label>Логин<input name="login" autocomplete="username" required></label>',
    '<label>Пароль<input name="password" type="password" autocomplete="current-password" required></label>',
]
REGISTER_FIELDS = [
    '<label>Логин<input name="login" autocomplete="username" minlength="3" maxlength="32" required></label>',
    '<label>Пароль<input name="password" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>',
    '<label>Подтвердите пароль<input name="password_confirm" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>',
]


ADMIN_PANEL_URL = "/?panel=admin"


def _wants_admin(value):
    """После входа разрешён переход только в админ-панель: никаких внешних адресов
    из параметра (защита от открытого редиректа)."""
    return str(value or "") == "admin"


def _auth_page(title, action, fields, error=None, status_code=200, next_page=None):
    csrf_token = _new_csrf()
    if _wants_admin(next_page):
        fields = ['<input type="hidden" name="next" value="admin">', *fields]
        intro = "<p class='hint'>Вход в админ-панель: используйте аккаунт администратора.</p>"
    else:
        intro = ""
    error_html = f"<p class='error' role='alert'>{html.escape(error)}</p>" if error else ""
    inputs = "\n".join(fields)
    other = (
        '<p>Нет аккаунта? <a href="/auth/register">Зарегистрироваться</a></p>'
        if action == "/auth/login"
        else '<p>Уже есть аккаунт? <a href="/auth/login">Войти</a></p>'
    )
    document = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{html.escape(title)} — Вики-ЕГЭ</title>
<style>
body{{font-family:system-ui,sans-serif;background:#f6f5ff;color:#1b1b3a;margin:0}}
main{{max-width:420px;margin:48px auto;background:white;border-radius:20px;padding:28px}}
label{{display:block;font-weight:700;margin-top:14px}}input{{box-sizing:border-box;width:100%;min-height:44px;border:2px solid #e4e1fa;border-radius:12px;padding:8px 12px;margin-top:6px}}
button{{width:100%;min-height:48px;border:0;border-radius:12px;background:#5b4fe9;color:white;font-weight:800;margin-top:18px}}.error{{color:#a61b1b}}.hint{{color:#4a4a72}}
</style></head><body><main><h1>{html.escape(title)}</h1>{intro}{error_html}
<form method="post" action="{action}">
<input type="hidden" name="_csrf" value="{html.escape(csrf_token)}">
{inputs}
<button type="submit">{html.escape(title)}</button>
</form>{other}<p><a href="/">Вернуться в каталог</a></p></main></body></html>"""
    response = _html(document, status_code)
    _set_auth_cookies(response, csrf_token=csrf_token)
    return response


async def login_page(request):
    return _auth_page("Войти", "/auth/login", LOGIN_FIELDS, next_page=request.query_params.get("next"))


def _no_access_page():
    document = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Нет доступа — Вики-ЕГЭ</title>
<style>body{font-family:system-ui,sans-serif;background:#f6f5ff;color:#1b1b3a;margin:0}
main{max-width:460px;margin:48px auto;background:white;border-radius:20px;padding:28px}
a{color:#3f33c9;font-weight:700}</style></head><body><main>
<h1>Нет доступа</h1>
<p>Админ-панель доступна только администраторам. Вы вошли под обычным аккаунтом.</p>
<p><a href="/">Вернуться в каталог</a></p></main></body></html>"""
    return _html(document, 403)


async def admin_entry(request):
    """Вход в админ-панель: /admin. Гость идёт на вход, обычный пользователь получает 403,
    администратор попадает в панель. Права всё равно проверяются ещё раз при каждом
    действии в db.py — этот адрес только удобная точка входа."""
    identity = _identity(request)
    if identity is None:
        return _redirect("/auth/login?next=admin")
    if identity["role"] != "admin":
        return _no_access_page()
    return _redirect(ADMIN_PANEL_URL)


async def register_page(request):
    return _auth_page("Регистрация", "/auth/register", REGISTER_FIELDS)


async def register(request):
    form = await request.form()
    if not _csrf_valid(request, form):
        return _csrf_failed()
    ok, message, login = db.register_user(
        str(form.get("login", "")),
        str(form.get("password", "")),
        str(form.get("password_confirm", "")),
        ip_address=_client_ip(request),
    )
    if not ok:
        return _auth_page("Регистрация", "/auth/register", REGISTER_FIELDS, message, 400)
    return _redirect("/auth/login")


async def login(request):
    form = await request.form()
    if not _csrf_valid(request, form):
        return _csrf_failed()
    user, message = db.authenticate_login(
        str(form.get("login", "")),
        str(form.get("password", "")),
        ip_address=_client_ip(request),
    )
    next_page = form.get("next")
    if user is None:
        return _auth_page("Войти", "/auth/login", LOGIN_FIELDS, message, 401, next_page=next_page)
    session_id, csrf_token = db.create_session(user["id"])
    if _wants_admin(next_page) and user["role"] == "admin":
        target = ADMIN_PANEL_URL
    elif _wants_admin(next_page):
        target = "/admin"  # вошёл обычный пользователь: покажем «Нет доступа»
    else:
        target = "/"
    response = _redirect(target)
    _set_auth_cookies(response, session_id=session_id, csrf_token=csrf_token)
    return response


async def logout(request):
    form = await request.form()
    if not _csrf_valid(request, form):
        return _csrf_failed()
    session_id = request.cookies.get(SESSION_COOKIE)
    if session_id:
        db.revoke_session(session_id)
    response = _redirect("/")
    _clear_auth_cookies(response)
    return response


async def revoke_sessions(request):
    form = await request.form()
    if not _csrf_valid(request, form):
        return _csrf_failed()
    identity = _identity(request)
    if identity is None:
        return _redirect("/auth/login")
    db.revoke_all_sessions(identity["id"])
    response = _redirect("/")
    _clear_auth_cookies(response)
    return response


async def revoke_session(request):
    form = await request.form()
    if not _csrf_valid(request, form):
        return _csrf_failed()
    identity = _identity(request)
    if identity is None:
        return _redirect("/auth/login")
    db.revoke_session_row(form.get("session_row_id"), identity["id"])
    return _redirect("/auth/profile?ok=session")


# ---------- личный кабинет ----------
def _material_list(rows, empty_text, csrf, remove_action=None, show_views=False, note_action=None):
    if not rows:
        return f'<p class="muted">{html.escape(empty_text)}</p>'
    items = []
    for row in rows:
        meta = f"{html.escape(row['subject'])} · задание {int(row['task_no'])} · {html.escape(row['kind'])}"
        extra = ""
        if show_views:
            extra = f" · просмотрено: {_fmt(row['viewed_at'])}"
            if row["view_count"] > 1:
                extra += f" (×{int(row['view_count'])})"
        remove = ""
        if remove_action:
            remove = (
                f'<form method="post" action="{remove_action}">'
                f'<input type="hidden" name="_csrf" value="{csrf}">'
                f'<input type="hidden" name="material_id" value="{int(row["id"])}">'
                '<button class="secondary" type="submit">Убрать</button></form>'
            )
        note = ""
        if note_action:
            note = (
                f'<form class="note-form" method="post" action="{note_action}">'
                f'<input type="hidden" name="_csrf" value="{csrf}">'
                f'<input type="hidden" name="material_id" value="{int(row["id"])}">'
                f'<textarea name="note" maxlength="{db.NOTE_MAX_LENGTH}" rows="3" '
                f'placeholder="Заметка (до {db.NOTE_MAX_LENGTH} символов)" '
                f'aria-label="Заметка к материалу">{html.escape(row["note"] or "")}</textarea>'
                '<button class="secondary" type="submit">Сохранить заметку</button></form>'
            )
        items.append(
            '<li class="item"><div>'
            f'<a class="item-title" href="/go/{int(row["id"])}" target="_blank" rel="noopener noreferrer">'
            f'{html.escape(row["title"])}</a>'
            f'<p class="meta-line">{meta}{extra}</p>{note}</div>{remove}</li>'
        )
    return f'<ul class="items">{"".join(items)}</ul>'


def _my_materials(rows):
    if not rows:
        return '<p class="muted">Вы пока не добавляли материалы. Это можно сделать на вкладке «Добавить материал» в каталоге.</p>'
    items = []
    for row in rows:
        label, css = STATUS_LABELS.get(row["status"], (row["status"], "pending"))
        items.append(
            '<li class="item"><div>'
            f'<span class="item-title">{html.escape(row["title"])}</span>'
            f'<p class="meta-line">{html.escape(row["subject"])} · задание {int(row["task_no"])} · '
            f'{html.escape(row["kind"])} · {_fmt(row["added_at"])} · лайков: {int(row["likes"])}</p></div>'
            f'<span class="badge {css}">{html.escape(label)}</span></li>'
        )
    return f'<ul class="items">{"".join(items)}</ul>'


NEXT_STATUS = {"none": "learning", "learning": "mastered", "mastered": "none"}
STATUS_MARK = {"none": "", "learning": "…", "mastered": "✓"}


def _progress_block(user_id, csrf):
    statuses = db.get_task_statuses(user_id)
    summary = db.get_progress_summary(user_id)
    blocks = []
    for subject, total in db.SUBJECTS.items():
        info = summary[subject]
        cells = []
        for number in range(1, total + 1):
            status = statuses.get((subject, number), "none")
            nxt = NEXT_STATUS[status]
            label = (f"Задание {number}: {db.TASK_STATUS_LABELS[status]}. "
                     f"Нажмите, чтобы сменить на «{db.TASK_STATUS_LABELS[nxt]}»")
            cells.append(
                '<form method="post" action="/auth/progress">'
                f'<input type="hidden" name="_csrf" value="{csrf}">'
                f'<input type="hidden" name="subject" value="{html.escape(subject, quote=True)}">'
                f'<input type="hidden" name="task_no" value="{number}">'
                f'<input type="hidden" name="status" value="{nxt}">'
                f'<button class="cell {status}" type="submit" title="{html.escape(label, quote=True)}" '
                f'aria-label="{html.escape(label, quote=True)}">{number}<i>{STATUS_MARK[status]}</i></button></form>'
            )
        blocks.append(
            '<div class="subject-progress">'
            f'<div class="subject-head"><b>{html.escape(subject)}</b>'
            f'<span class="muted">усвоено {info["mastered"]} из {info["total"]} · {info["percent"]}%'
            f' · учу: {info["learning"]}</span></div>'
            f'<div class="bar"><span style="width:{int(info["percent"])}%"></span></div>'
            f'<div class="cells">{"".join(cells)}</div></div>'
        )
    legend = ('<p class="muted legend"><span class="cell none sample">1</span> не начал '
              '<span class="cell learning sample">2<i>…</i></span> учу '
              '<span class="cell mastered sample">3<i>✓</i></span> усвоил. '
              'Нажатие на номер переключает статус по кругу.</p>')
    return legend + "".join(blocks)


def _days_text(days):
    if days < 0:
        return "Экзамен уже прошёл"
    if days == 0:
        return "Экзамен сегодня"
    tail = 100 if 11 <= days % 100 <= 14 else days % 10
    word = "день" if tail == 1 else "дня" if tail in (2, 3, 4) else "дней"
    return f"До экзамена {days} {word}"


def _exam_block(user_id, csrf):
    exam = db.get_exam(user_id)
    if exam:
        subjects = ", ".join(html.escape(x) for x in exam["subjects"]) or "предметы не выбраны"
        head = (f'<p class="countdown"><b>{html.escape(_days_text(exam["days_left"]))}</b>'
                f'<span class="muted"> · {html.escape(exam["date"])} · {subjects}</span></p>')
    else:
        head = '<p class="muted">Укажите дату экзамена — здесь появится обратный отсчёт.</p>'
    chosen = set(exam["subjects"]) if exam else set()
    boxes = "".join(
        f'<label class="check"><input type="checkbox" name="subjects" value="{html.escape(name, quote=True)}"'
        f'{" checked" if name in chosen else ""}> {html.escape(name)}</label>'
        for name in db.SUBJECTS
    )
    value = html.escape(exam["date"], quote=True) if exam else ""
    return (
        head + '<form method="post" action="/auth/exam">'
        f'<input type="hidden" name="_csrf" value="{csrf}">'
        f'<label>Дата экзамена<input type="date" name="exam_date" value="{value}"></label>'
        f'<div class="checks">{boxes}</div>'
        '<button type="submit">Сохранить</button> '
        '<span class="muted">Пустая дата — удалить настройку.</span></form>'
    )


def _stat(value, label):
    return f'<div class="stat"><b>{int(value)}</b><span>{html.escape(label)}</span></div>'


PROFILE_CSS = """
:root{--ink:#1b1b3a;--muted:#4a4a72;--violet:#5b4fe9;--violet-dark:#352ba8;--soft:#e9e6ff;--line:#e4e1fa;--bg:#f6f5ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Nunito,system-ui,sans-serif;overflow-x:hidden}main{max-width:1180px;width:100%;margin:0 auto;padding:28px 24px 64px}
.top{display:flex;align-items:center;justify-content:space-between;margin-bottom:24px;gap:12px}.brand{font-family:Unbounded,system-ui,sans-serif;font-size:20px;font-weight:700;text-decoration:none;color:var(--ink)}.back{text-decoration:none;color:var(--violet-dark);font-weight:800;background:white;border:2px solid var(--line);border-radius:999px;padding:9px 14px}
.profile{display:grid;grid-template-columns:minmax(220px,280px) minmax(0,1fr);gap:20px;align-items:start}.card{min-width:0;background:white;border:1px solid rgba(91,79,233,.06);border-radius:20px;padding:22px;box-shadow:0 1px 0 var(--line)}
.identity{text-align:center}.avatar{width:88px;height:88px;border-radius:50%;display:grid;place-items:center;margin:0 auto 14px;background:var(--violet);color:white;font-family:Unbounded,system-ui,sans-serif;font-size:34px;font-weight:700}h1,h2{font-family:Unbounded,system-ui,sans-serif}h1{font-size:22px;margin:0 0 8px;overflow-wrap:anywhere}h2{font-size:18px;margin:0 0 14px}.muted{color:var(--muted)}.meta{text-align:left;margin-top:18px}.meta p{margin:8px 0}
section.stack{display:grid;gap:16px;min-width:0}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}.stat{background:var(--bg);border-radius:14px;padding:14px;text-align:center}.stat b{display:block;font-family:Unbounded,system-ui,sans-serif;font-size:24px;color:var(--violet-dark)}.stat span{font-size:13px;color:var(--muted)}
.cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.items{list-style:none;margin:0;padding:0}.item{display:flex;justify-content:space-between;align-items:center;gap:12px;border-top:1px solid var(--line);padding:12px 0}.item:first-child{border-top:0}.item-title{font-weight:800;color:var(--ink);overflow-wrap:anywhere}a.item-title:hover{color:var(--violet)}.meta-line{margin:4px 0 0;color:var(--muted);font-size:14px}
.badge{border-radius:999px;padding:4px 10px;font-size:13px;font-weight:800;white-space:nowrap;background:var(--soft);color:var(--violet-dark)}.badge.approved{background:#d9f6ec;color:#0d5a43}.badge.rejected{background:#fde2e2;color:#8c1d1d}
label{display:block;font-weight:700;margin-top:12px}input{width:100%;min-height:44px;border:2px solid var(--line);border-radius:12px;padding:8px 12px;margin-top:6px;font:inherit}
button{min-height:44px;border:0;border-radius:12px;background:var(--violet);color:white;font-weight:800;padding:0 16px;cursor:pointer;font:inherit;font-weight:800}button.secondary{background:white;color:var(--ink);border:2px solid var(--line)}.revoke-all,.form-btn{margin-top:16px}form{display:inline}.settings form{display:block}
.session-card{display:flex;justify-content:space-between;align-items:center;gap:16px;border-top:1px solid var(--line);padding:14px 0}.session-card:first-child{border-top:0}.session-card p{margin:4px 0;color:var(--muted);font-size:14px}
.subject-progress{margin-top:18px}.subject-head{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:8px}.bar{height:8px;border-radius:999px;background:var(--bg);overflow:hidden;margin-bottom:12px}.bar span{display:block;height:100%;background:#2bb394}
.cells{display:grid;grid-template-columns:repeat(auto-fill,minmax(48px,1fr));gap:8px}.cells form{display:block}.cell{position:relative;width:100%;min-height:44px;padding:0;border-radius:12px;background:white;color:var(--ink);border:2px solid var(--line);font-weight:800}.cell i{position:absolute;right:5px;top:1px;font-style:normal;font-size:12px}.cell.learning{background:#ffd45e;border-color:#ffd45e;color:#2b2105}.cell.mastered{background:#6ee0c6;border-color:#6ee0c6;color:#06281f}.legend{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.sample{display:inline-block;width:40px;min-height:30px;line-height:26px;text-align:center}
.countdown{font-size:20px;margin:0 0 12px}.checks{display:flex;flex-wrap:wrap;gap:6px 16px;margin:12px 0}.check{display:inline-flex;align-items:center;gap:6px;font-weight:600}.check input{width:auto}
.note-form{margin-top:8px;display:grid;gap:6px}.note-form textarea{box-sizing:border-box;width:100%;resize:vertical;font:inherit;font-size:15px;border:2px solid var(--line);border-radius:12px;padding:8px 12px;background:var(--bg)}
.danger h2{color:#8c1d1d}.danger-btn{background:#b42323}label.check{display:flex;align-items:center;gap:8px}label.check input{width:auto;min-height:0;margin:0}
.notice{border-radius:14px;padding:12px 16px;margin:0 0 16px;font-weight:700}.notice.ok{background:#d9f6ec;color:#0d5a43}.notice.error{background:#fde2e2;color:#8c1d1d}
@media(max-width:760px){main{padding:20px 16px 48px}.profile,.cols{grid-template-columns:1fr}.session-card,.item{align-items:flex-start;flex-direction:column}.back{font-size:14px}}
"""


def _render_profile(identity, csrf_token, notice=None, status_code=200):
    csrf = html.escape(csrf_token)
    user_id = identity["id"]
    user, sessions = db.get_profile(user_id)
    stats = db.get_user_stats(user_id)
    favorites = db.get_favorites(user_id)
    history = db.get_history(user_id)
    mine = db.get_user_materials(user_id)

    registered = _fmt(user["created_at"])
    role_name = "Администратор" if user["role"] == "admin" else "Пользователь"
    admin_link = '<p><a class="admin-link" href="/admin">Открыть админ-панель</a></p>' if user["role"] == "admin" else ""
    initial = html.escape(user["login"][:1].upper())

    session_cards = []
    for index, session in enumerate(sessions):
        is_current = int(session["id"]) == int(identity["session_row_id"])
        label = "Текущая сессия" if is_current else f"Активная сессия #{index + 1}"
        revoke = ""
        if not is_current:
            revoke = (
                '<form method="post" action="/auth/revoke-session">'
                f'<input type="hidden" name="_csrf" value="{csrf}">'
                f'<input type="hidden" name="session_row_id" value="{int(session["id"])}">'
                '<button class="secondary" type="submit">Отозвать</button></form>'
            )
        session_cards.append(
            '<article class="session-card">'
            f'<div><b>{html.escape(label)}</b>'
            f'<p>Создана: {_fmt(session["created_at"])}</p>'
            f'<p>Истекает: {_fmt(session["expires_at"])}</p></div>'
            f'{revoke}</article>'
        )
    session_html = "".join(session_cards) or '<p class="muted">Активных сессий нет.</p>'

    notice_html = ""
    if notice:
        kind, text = notice
        notice_html = f'<p class="notice {kind}" role="{"alert" if kind == "error" else "status"}">{html.escape(text)}</p>'

    stats_html = "".join([
        _stat(stats["viewed_materials"], "материалов просмотрено"),
        _stat(stats["favorites"], "в избранном"),
        _stat(stats["studied"], "изучено"),
        _stat(stats["added"], "добавлено вами"),
        _stat(stats["approved"], "из них опубликовано"),
        _stat(stats["likes_received"], "лайков получено"),
        _stat(stats["likes_given"], "лайков поставлено"),
        _stat(stats["tasks_mastered"], "заданий усвоено"),
    ])
    progress_html = _progress_block(user_id, csrf)
    exam_html = _exam_block(user_id, csrf)
    recent = db.get_history(user_id, limit=4)
    studied = db.get_studied(user_id)
    history_clear = ""
    if history:
        history_clear = (
            '<form class="form-btn" method="post" action="/auth/history-clear">'
            f'<input type="hidden" name="_csrf" value="{csrf}">'
            '<button class="secondary" type="submit">Очистить историю</button></form>'
        )

    document = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Личный кабинет — Вики-ЕГЭ</title>
<style>{PROFILE_CSS}</style></head><body><main>
<div class="top"><a class="brand" href="/">Вики-ЕГЭ</a><a class="back" href="/">← В каталог</a></div>
{notice_html}
<div class="profile">
<aside class="card identity"><div class="avatar">{initial}</div><h1>{html.escape(user['login'])}</h1>
<div class="meta"><p><b>Дата регистрации:</b><br>{registered}</p><p><b>Роль:</b> {html.escape(role_name)}</p>{admin_link}</div>
<form class="form-btn" method="post" action="/auth/logout"><input type="hidden" name="_csrf" value="{csrf}">
<button class="secondary" type="submit">Выйти</button></form></aside>
<section class="stack">
<article class="card"><h2>Моя статистика</h2><div class="stats">{stats_html}</div></article>
<article class="card" id="exam"><h2>Мой экзамен</h2>{exam_html}</article>
<article class="card" id="resume"><h2>Продолжить</h2>{_material_list(recent, "Откройте материал из каталога — он появится здесь.", csrf, show_views=True)}</article>
<article class="card" id="progress"><h2>Прогресс подготовки</h2>{progress_html}</article>
<div class="cols">
<article class="card" id="favorites"><h2>Избранное</h2>{_material_list(favorites, "Сохраняйте материалы звёздочкой в каталоге — они появятся здесь.", csrf, "/auth/favorite-remove", note_action="/auth/favorite-note")}</article>
<article class="card" id="history"><h2>История просмотров</h2>{_material_list(history, "Здесь появятся материалы, которые вы откроете из каталога.", csrf, "/auth/history-remove", show_views=True)}{history_clear}</article>
</div>
<article class="card" id="studied"><h2>Изученные материалы</h2>{_material_list(studied, "Отмечайте материалы кнопкой «Изучил» в каталоге — они появятся здесь.", csrf, "/auth/studied-remove")}</article>
<article class="card" id="mine"><h2>Мои материалы</h2>{_my_materials(mine)}</article>
<article class="card settings" id="settings"><h2>Настройки аккаунта</h2>
<div class="cols">
<form method="post" action="/auth/change-login"><input type="hidden" name="_csrf" value="{csrf}">
<b>Сменить логин</b>
<label>Новый логин<input name="new_login" autocomplete="username" minlength="3" maxlength="32" required></label>
<label>Текущий пароль<input name="current_password" type="password" autocomplete="current-password" required></label>
<button class="form-btn" type="submit">Сохранить логин</button></form>
<form method="post" action="/auth/change-password"><input type="hidden" name="_csrf" value="{csrf}">
<b>Сменить пароль</b>
<label>Текущий пароль<input name="current_password" type="password" autocomplete="current-password" required></label>
<label>Новый пароль<input name="new_password" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>
<label>Повторите новый пароль<input name="new_password_confirm" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>
<button class="form-btn" type="submit">Сохранить пароль</button></form>
</div></article>
<article class="card danger" id="delete-account"><h2>Удаление аккаунта</h2>
<p class="muted">Будут удалены избранное, история просмотров, лайки и сессии. Добавленные вами материалы останутся в каталоге без указания автора. Действие необратимо.</p>
<form method="post" action="/auth/delete-account"><input type="hidden" name="_csrf" value="{csrf}">
<label>Текущий пароль<input name="current_password" type="password" autocomplete="current-password" required></label>
<label class="check"><input type="checkbox" name="confirm" value="yes" required> Я понимаю, что аккаунт удалится навсегда</label>
<button class="danger-btn form-btn" type="submit">Удалить аккаунт</button></form></article>
<article class="card sessions" id="sessions"><h2>Активные сессии</h2>{session_html}
<form class="revoke-all" method="post" action="/auth/revoke-all"><input type="hidden" name="_csrf" value="{csrf}">
<button type="submit">Отозвать все сессии</button></form></article>
</section></div></main></body></html>"""
    return _html(document, status_code)


async def profile(request):
    identity = _identity(request)
    if identity is None:
        return _redirect("/auth/login")
    flash = FLASH_MESSAGES.get(request.query_params.get("ok", ""))
    notice = ("ok", flash) if flash else None
    return _render_profile(identity, request.cookies[CSRF_COOKIE], notice)


async def _profile_post(request):
    """Общая проверка для POST-действий кабинета: (form, identity, None) или (None, None, ответ-ошибка)."""
    form = await request.form()
    if not _csrf_valid(request, form):
        return None, None, _csrf_failed()
    identity = _identity(request)
    if identity is None:
        return None, None, _redirect("/auth/login")
    return form, identity, None


async def change_password(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    ok, message = db.change_password(
        identity["id"],
        str(form.get("current_password", "")),
        str(form.get("new_password", "")),
        str(form.get("new_password_confirm", "")),
        keep_session_row_id=identity["session_row_id"],
        ip_address=_client_ip(request),
    )
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    return _redirect("/auth/profile?ok=password")


async def change_login(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    ok, message = db.change_login(
        identity["id"],
        str(form.get("new_login", "")),
        str(form.get("current_password", "")),
        ip_address=_client_ip(request),
    )
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    return _redirect("/auth/profile?ok=login")


async def delete_account(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    if form.get("confirm") != "yes":
        return _render_profile(
            identity, request.cookies[CSRF_COOKIE],
            ("error", "Отметьте, что понимаете: удаление необратимо."), 400)
    ok, message = db.delete_account(
        identity["id"], str(form.get("current_password", "")), ip_address=_client_ip(request)
    )
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    response = _redirect("/")
    _clear_auth_cookies(response)
    return response


async def favorite_remove(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    db.remove_favorite(identity["id"], form.get("material_id"))
    return _redirect("/auth/profile?ok=favorite")


async def history_clear(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    db.clear_history(identity["id"])
    return _redirect("/auth/profile?ok=history")


async def set_progress(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    ok, message = db.set_task_status(
        identity["id"], str(form.get("subject", "")), form.get("task_no"), str(form.get("status", ""))
    )
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    return _redirect("/auth/profile?ok=progress#progress")


async def studied_remove(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    db.unmark_studied(identity["id"], form.get("material_id"))
    return _redirect("/auth/profile?ok=studied#studied")


async def set_exam_route(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    ok, message = db.set_exam(
        identity["id"], str(form.get("exam_date", "")), [str(x) for x in form.getlist("subjects")]
    )
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    return _redirect("/auth/profile?ok=exam#exam")


async def favorite_note(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    ok, message = db.set_favorite_note(identity["id"], form.get("material_id"), str(form.get("note", "")))
    if not ok:
        return _render_profile(identity, request.cookies[CSRF_COOKIE], ("error", message), 400)
    return _redirect("/auth/profile?ok=note#favorites")


async def history_remove(request):
    form, identity, error_response = await _profile_post(request)
    if error_response:
        return error_response
    db.remove_history_item(identity["id"], form.get("material_id"))
    return _redirect("/auth/profile?ok=history-item")


async def go(request):
    """Переход к опубликованному материалу с записью просмотра в историю."""
    material = db.get_material_for_redirect(request.path_params["material_id"])
    target = urlparse(material["url"]) if material else None
    if material is None or target.scheme.lower() not in ("http", "https") or not target.hostname:
        return _html("Материал не найден.", 404)
    identity = _identity(request)
    # Просмотр не пишем, если переход инициировал сторонний сайт (иначе чужая
    # страница могла бы засорять историю пользователя).
    cross_site = request.headers.get("sec-fetch-site", "").lower() == "cross-site"
    if identity is not None and not cross_site:
        try:
            db.record_view(identity["id"], material["id"])
        except (sqlite3.Error, ValueError):
            pass  # сбой записи истории не должен мешать открыть материал
    return RedirectResponse(
        material["url"], status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


ROUTES = [
    Route("/auth/login", login_page, methods=["GET"]),
    Route("/auth/register", register_page, methods=["GET"]),
    Route("/auth/register", register, methods=["POST"]),
    Route("/auth/login", login, methods=["POST"]),
    Route("/auth/logout", logout, methods=["POST"]),
    Route("/auth/revoke-all", revoke_sessions, methods=["POST"]),
    Route("/auth/revoke-session", revoke_session, methods=["POST"]),
    Route("/auth/change-password", change_password, methods=["POST"]),
    Route("/auth/change-login", change_login, methods=["POST"]),
    Route("/auth/delete-account", delete_account, methods=["POST"]),
    Route("/auth/favorite-remove", favorite_remove, methods=["POST"]),
    Route("/auth/history-clear", history_clear, methods=["POST"]),
    Route("/auth/history-remove", history_remove, methods=["POST"]),
    Route("/auth/progress", set_progress, methods=["POST"]),
    Route("/auth/exam", set_exam_route, methods=["POST"]),
    Route("/auth/favorite-note", favorite_note, methods=["POST"]),
    Route("/auth/studied-remove", studied_remove, methods=["POST"]),
    Route("/auth/profile", profile, methods=["GET"]),
    Route("/admin", admin_entry, methods=["GET"]),
    Route("/go/{material_id:int}", go, methods=["GET"]),
]

db.init_db()
db.ensure_default_catalog()

if not _production():
    print(
        "ВНИМАНИЕ: WIKIEGE_HTTPS не равен 1 — cookie без флага Secure, HSTS выключен. "
        "На HTTPS-хостинге обязательно задайте WIKIEGE_HTTPS=1.",
        file=sys.stderr,
    )

streamlit_app = st.App(
    "app.py",
    routes=ROUTES,
    middleware=[Middleware(SecurityHeadersMiddleware)],
)
