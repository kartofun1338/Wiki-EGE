"""Работа с базой данных SQLite для сервиса «Вики-ЕГЭ».

Здесь нет ничего, что относится к Streamlit: только sqlite3 из стандартной
библиотеки Python. Благодаря этому логику можно проверять отдельно от сайта.
"""
import os
import sqlite3
import hashlib
import re
import secrets
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

DB_PATH = Path(
    os.environ.get(
        "WIKIEGE_DB_PATH",
        Path(__file__).resolve().with_name("wiki_ege.db"),
    )
).expanduser()
REPORTS_LIMIT = 3          # сколько жалоб скрывают материал до проверки админом
KINDS = ("видео", "статья", "ссылка")
MATERIAL_TYPE_FILTERS = ("Все материалы", "Видео", "Статьи", "Ссылки")
SCHEMA_VERSION = 8  # v2 и v3 — промежуточные версии; v4 подхватывает обе ветки базы; v5 — прогресс; v6 — экзамен и заметки; v7 — индекс поиска; v8 — учёт загруженных подборок
NOTE_MAX_LENGTH = 500
TASK_STATUSES = ('learning', 'mastered')  # «не начал» — отсутствие записи
TASK_STATUS_LABELS = {'none': 'не начал', 'learning': 'учу', 'mastered': 'усвоил'}
SESSION_DAYS = 30
MAX_SESSIONS_PER_USER = 5      # самые старые активные сессии отзываются сверх лимита
MAX_LOGIN_ATTEMPTS = 5
MAX_LOGIN_FAILURES_PER_IP = 30  # общий лимит неудачных входов с одного адреса за окно
BACKUPS_TO_KEEP = 5
LOGIN_WINDOW_MINUTES = 15
MAX_REGISTRATIONS_PER_HOUR = 5  # регистраций с одного IP в час
HISTORY_LIMIT = 30              # сколько последних просмотров хранится на пользователя
LOGIN_RE = re.compile(r"^[A-Za-z0-9А-Яа-яЁё._-]+$")
LATIN_RE = re.compile(r"[A-Za-z]")
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
USERS_ROLES = ("user", "admin")
_password_hasher = PasswordHasher()
# Хеш-пустышка: для несуществующего логина проверяем его, чтобы время ответа
# не выдавало, зарегистрирован ли такой логин.
_DUMMY_HASH = _password_hasher.hash("wiki-ege-dummy-password")
# Число заданий — по утверждённым демоверсиям ФИПИ на 2027 год.
# У английского языка учтена письменная часть (38 заданий), устная часть — отдельный день.
SUBJECTS = {
    "Информатика": 27,
    "Русский язык": 27,
    "Профильная математика": 19,
    "Физика": 26,
    "Базовая математика": 21,
    "Обществознание": 25,
    "Биология": 28,
    "Химия": 34,
    "История": 22,
    "Английский язык": 38,
    "Литература": 11,
    "География": 29,
}


def _connect(path: str | Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # SQLite сам приводит к одному регистру только латиницу; для кириллицы нужна своя функция.
    conn.create_function("casefold", 1, lambda value: str(value).casefold(), deterministic=True)
    return conn


def backup_database(destination: str | Path, source_path: str | Path | None = None) -> None:
    """Creates a consistent SQLite backup without copying a live database file."""
    source = Path(source_path or DB_PATH).resolve()
    target = Path(destination).expanduser().resolve()
    if source == target:
        raise ValueError("Backup destination must differ from the database path.")
    if target.exists():
        raise FileExistsError(f"Backup destination already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(source)) as source_conn, closing(
        sqlite3.connect(target)
    ) as target_conn:
        source_conn.backup(target_conn)


def _now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _hash_secret(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_login(login):
    return login.strip().casefold() if isinstance(login, str) else ""


def validate_login(login):
    """Логин: 3–32 символа, латиница или кириллица (не вперемешку), цифры и . _ -"""
    if not isinstance(login, str) or not 3 <= len(login.strip()) <= 32:
        return ["Логин должен содержать от 3 до 32 символов."]
    value = login.strip()
    if not LOGIN_RE.fullmatch(value):
        return ["Логин может содержать латинские или русские буквы, цифры, точку, дефис и подчёркивание."]
    if LATIN_RE.search(value) and CYRILLIC_RE.search(value):
        return ["Не смешивайте латинские и русские буквы в логине."]
    return []


def validate_registration(login, password, password_confirm):
    errors = []
    errors.extend(validate_login(login))
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        errors.append("Пароль должен содержать от 10 до 128 символов.")
    elif not (
        any(char.islower() for char in password)
        and any(char.isupper() for char in password)
        and any(char.isdigit() for char in password)
    ):
        errors.append("Пароль должен содержать строчную и заглавную буквы и цифру.")
    if password != password_confirm:
        errors.append("Пароли не совпадают.")
    if isinstance(login, str) and isinstance(password, str):
        if normalize_login(login) in normalize_login(password):
            errors.append("Пароль не должен содержать логин.")
    return errors


def registration_allowed(ip_address, path=None):
    cutoff = datetime.fromtimestamp(datetime.now().timestamp() - 3600).isoformat(timespec="seconds")
    with closing(_connect(path)) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM register_attempts WHERE ip_address = ? AND attempted_at > ?",
            (ip_address, cutoff),
        ).fetchone()[0]
    return count < MAX_REGISTRATIONS_PER_HOUR


def register_user(login, password, password_confirm, path=None, ip_address=None):
    """Создаёт обычного пользователя. Если передан ip_address, действует лимит
    регистраций в час с одного адреса (защита от массового создания аккаунтов)."""
    if ip_address is not None and not registration_allowed(ip_address, path):
        return False, "Слишком много регистраций с вашего адреса. Повторите позже.", None
    errors = validate_registration(login, password, password_confirm)
    if errors:
        return False, " ".join(errors), None
    normalized = normalize_login(login)
    try:
        with closing(_connect(path)) as conn, conn:
            conn.execute("INSERT INTO users "
                         "(login, login_normalized, password_hash, role, created_at) "
                         "VALUES (?, ?, ?, 'user', ?)",
                         (login.strip(), normalized, _password_hasher.hash(password), _now_iso()))
            if ip_address is not None:
                conn.execute(
                    "INSERT INTO register_attempts(ip_address, attempted_at) VALUES (?, ?)",
                    (ip_address, _now_iso()),
                )
    except sqlite3.IntegrityError:
        return False, "Такой логин уже зарегистрирован.", None
    return True, "Регистрация завершена.", normalized


def login_attempt_allowed(login, ip_address, path=None):
    normalized = normalize_login(login)
    cutoff = datetime.now().timestamp() - LOGIN_WINDOW_MINUTES * 60
    cutoff_text = datetime.fromtimestamp(cutoff).isoformat(timespec="seconds")
    with closing(_connect(path)) as conn:
        count = conn.execute(
            """
            SELECT COUNT(*) FROM login_attempts
            WHERE login_normalized = ? AND ip_address = ? AND succeeded = 0
              AND attempted_at > ?
            """,
            (normalized, ip_address, cutoff_text),
        ).fetchone()[0]
        per_ip = conn.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE ip_address = ? AND succeeded = 0 AND attempted_at > ?",
            (ip_address, cutoff_text),
        ).fetchone()[0]
    return count < MAX_LOGIN_ATTEMPTS and per_ip < MAX_LOGIN_FAILURES_PER_IP


def record_login_attempt(login, ip_address, succeeded, path=None):
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO login_attempts(login_normalized, ip_address, attempted_at, succeeded) "
            "VALUES (?, ?, ?, ?)",
            (normalize_login(login), ip_address, _now_iso(), 1 if succeeded else 0),
        )


def authenticate_login(login, password, ip_address="unknown", path=None):
    if not login_attempt_allowed(login, ip_address, path):
        return None, "Слишком много попыток входа. Повторите позже."
    normalized = normalize_login(login)
    with closing(_connect(path)) as conn:
        user = conn.execute(
            "SELECT id, login, password_hash, role FROM users WHERE login_normalized = ?",
            (normalized,),
        ).fetchone()
    success = False
    try:
        # для несуществующего логина всё равно считаем хеш — одинаковое время ответа
        _password_hasher.verify(user["password_hash"] if user else _DUMMY_HASH, password)
        success = user is not None
    except (VerifyMismatchError, InvalidHashError):
        success = False
    record_login_attempt(login, ip_address, success, path)
    if not success:
        return None, "Неверный логин или пароль."
    return user, "Вход выполнен."


def create_session(user_id, path=None):
    """Открывает новую сессию. Другие устройства остаются в системе, но активных
    сессий не больше MAX_SESSIONS_PER_USER: самые старые отзываются."""
    session_id = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    expires = (datetime.now().timestamp() + SESSION_DAYS * 24 * 60 * 60)
    expires_at = datetime.fromtimestamp(expires).isoformat(timespec="seconds")
    now = _now_iso()
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "UPDATE users SET revoked_all_at = NULL WHERE id = ?",
            (user_id,),
        )
        conn.execute(
            """
            INSERT INTO user_sessions
                (user_id, session_hash, csrf_hash, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, _hash_secret(session_id), _hash_secret(csrf_token), now, expires_at),
        )
        conn.execute(
            """
            UPDATE user_sessions SET revoked_at = ?
            WHERE user_id = ? AND revoked_at IS NULL AND id NOT IN (
                SELECT id FROM user_sessions
                WHERE user_id = ? AND revoked_at IS NULL
                ORDER BY created_at DESC, id DESC LIMIT ?
            )
            """,
            (now, user_id, user_id, MAX_SESSIONS_PER_USER),
        )
        _purge_old_records(conn)
    return session_id, csrf_token


def _purge_old_records(conn):
    """Удаляет давно не нужные строки: старые сессии и записи о попытках входа."""
    week_ago = datetime.fromtimestamp(datetime.now().timestamp() - 7 * 24 * 3600).isoformat(timespec="seconds")
    conn.execute(
        "DELETE FROM user_sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)",
        (week_ago, week_ago),
    )
    conn.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (week_ago,))
    conn.execute("DELETE FROM register_attempts WHERE attempted_at < ?", (week_ago,))


def get_session(session_id, csrf_token=None, path=None):
    if not isinstance(session_id, str) or not session_id:
        return None
    with closing(_connect(path)) as conn:
        row = conn.execute(
            """
            SELECT u.id, u.login, u.role, s.id AS session_row_id,
                   s.csrf_hash, s.expires_at, s.revoked_at, u.revoked_all_at,
                   s.created_at
            FROM user_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.session_hash = ?
            """,
            (_hash_secret(session_id),),
        ).fetchone()
    if row is None or row["revoked_at"] is not None:
        return None
    if row["expires_at"] <= _now_iso():
        return None
    if row["revoked_all_at"] is not None and row["created_at"] <= row["revoked_all_at"]:
        return None
    if csrf_token is not None and _hash_secret(csrf_token) != row["csrf_hash"]:
        return None
    return row


def revoke_session(session_id, path=None):
    if not isinstance(session_id, str):
        return
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE session_hash = ?",
            (_now_iso(), _hash_secret(session_id)),
        )


def revoke_all_sessions(user_id, path=None):
    now = _now_iso()
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? "
            "WHERE user_id = ? AND revoked_at IS NULL",
            (now, user_id),
        )
        conn.execute(
            "UPDATE users SET revoked_all_at = ? WHERE id = ?",
            (now, user_id),
        )


def get_profile(user_id, path=None):
    with closing(_connect(path)) as conn:
        user = conn.execute(
            "SELECT id, login, role, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        sessions = conn.execute(
            """
            SELECT id, created_at, expires_at,
                   CASE WHEN revoked_at IS NULL THEN 0 ELSE 1 END AS revoked
            FROM user_sessions
            WHERE user_id = ? AND revoked_at IS NULL
            ORDER BY created_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()
    return user, sessions


def revoke_session_row(session_row_id, user_id, path=None):
    if not isinstance(session_row_id, int):
        try:
            session_row_id = int(session_row_id)
        except (TypeError, ValueError):
            return False
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "UPDATE user_sessions SET revoked_at = ? "
            "WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (_now_iso(), session_row_id, user_id),
        )
    return cursor.rowcount > 0


def require_user(session_id, path=None, csrf_token=None):
    identity = get_session(session_id, csrf_token=csrf_token, path=path)
    if identity is None:
        raise PermissionError("Требуется вход в аккаунт.")
    return identity


def require_admin(session_id, path=None, csrf_token=None):
    identity = get_session(session_id, csrf_token=csrf_token, path=path)
    if identity is None:
        raise PermissionError("Требуется действительная сессия администратора.")
    if identity["role"] != "admin":
        raise PermissionError("Недостаточно прав.")
    return identity


# ---------- личный кабинет: настройки аккаунта ----------
def _verify_current_password(user_id, password, ip_address, path=None):
    """Возвращает (user, ошибка). Неверные пароли считаются как неудачные попытки входа."""
    with closing(_connect(path)) as conn:
        user = conn.execute(
            "SELECT id, login, password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    if user is None:
        return None, "Аккаунт не найден."
    if not login_attempt_allowed(user["login"], ip_address, path):
        return None, "Слишком много попыток. Повторите позже."
    try:
        ok = _password_hasher.verify(user["password_hash"], password or "")
    except (VerifyMismatchError, InvalidHashError):
        ok = False
    if not ok:
        record_login_attempt(user["login"], ip_address, False, path)
        return None, "Текущий пароль указан неверно."
    return user, None


def change_password(user_id, current_password, new_password, new_password_confirm,
                    keep_session_row_id=None, ip_address="unknown", path=None):
    """Меняет пароль. Остальные сессии пользователя отзываются, текущая остаётся."""
    user, error = _verify_current_password(user_id, current_password, ip_address, path)
    if error:
        return False, error
    errors = []
    if new_password == current_password:
        errors.append("Новый пароль должен отличаться от текущего.")
    errors.extend(
        e for e in validate_registration(user["login"], new_password, new_password_confirm)
        if not e.startswith("Логин")
    )
    if errors:
        return False, " ".join(errors)
    now = _now_iso()
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (_password_hasher.hash(new_password), user_id),
        )
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? "
            "WHERE user_id = ? AND revoked_at IS NULL AND id != ?",
            (now, user_id, keep_session_row_id if keep_session_row_id is not None else -1),
        )
    return True, "Пароль изменён. Остальные сессии завершены."


def change_login(user_id, new_login, current_password, ip_address="unknown", path=None):
    """Меняет логин после подтверждения паролем."""
    user, error = _verify_current_password(user_id, current_password, ip_address, path)
    if error:
        return False, error
    errors = validate_login(new_login)
    if errors:
        return False, " ".join(errors)
    normalized = normalize_login(new_login)
    if normalized in normalize_login(current_password or ""):
        return False, "Пароль не должен содержать логин."
    try:
        with closing(_connect(path)) as conn, conn:
            conn.execute(
                "UPDATE users SET login = ?, login_normalized = ? WHERE id = ?",
                (new_login.strip(), normalized, user_id),
            )
    except sqlite3.IntegrityError:
        return False, "Такой логин уже занят."
    return True, "Логин изменён."


def delete_account(user_id, current_password, ip_address="unknown", path=None):
    """Удаляет аккаунт после подтверждения паролем.

    Каскадно удаляются сессии, лайки, жалобы, избранное и история просмотров.
    Добавленные пользователем материалы остаются (user_id становится NULL).
    Счётчик лайков материалов уменьшается на удалённые лайки; счётчик жалоб не
    меняется — это сигнал для модерации. Последнего администратора удалить нельзя.
    """
    user, error = _verify_current_password(user_id, current_password, ip_address, path)
    if error:
        return False, error
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        role = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if role is None:
            return False, "Аккаунт не найден."
        if role["role"] == "admin":
            admins = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
            if admins <= 1:
                return False, ("Вы — последний администратор, удалить аккаунт нельзя. "
                               "Сначала назначьте другого администратора.")
        conn.execute(
            "UPDATE materials SET likes = MAX(likes - 1, 0) "
            "WHERE id IN (SELECT material_id FROM material_likes WHERE user_id = ?)",
            (user_id,),
        )
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM login_attempts WHERE login_normalized = ?", (user["login"].strip().casefold(),))
    return True, "Аккаунт удалён."


# ---------- личный кабинет: экзамен, заметки, админ-счётчики ----------
def set_exam(user_id, exam_date, subjects, path=None):
    """Дата экзамена (ГГГГ-ММ-ДД, не в прошлом, не дальше трёх лет) и выбранные предметы.
    Пустая дата удаляет настройку. Возвращает (успех, сообщение)."""
    exam_date = (exam_date or "").strip() if isinstance(exam_date, str) else ""
    if not exam_date:
        with closing(_connect(path)) as conn, conn:
            conn.execute("DELETE FROM exam_settings WHERE user_id = ?", (user_id,))
        return True, "Дата экзамена удалена."
    try:
        parsed = datetime.strptime(exam_date, "%Y-%m-%d").date()
    except ValueError:
        return False, "Укажите дату в формате ГГГГ-ММ-ДД."
    today = datetime.now().date()
    if parsed < today:
        return False, "Дата экзамена не может быть в прошлом."
    if (parsed - today).days > 3 * 365:
        return False, "Дата слишком далека."
    chosen = []
    for name in subjects or []:
        if not isinstance(name, str) or name not in SUBJECTS:
            return False, "Неизвестный предмет."
        if name not in chosen:
            chosen.append(name)
    with closing(_connect(path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO exam_settings(user_id, exam_date, subjects, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET exam_date = excluded.exam_date,
                subjects = excluded.subjects, updated_at = excluded.updated_at
            """,
            (user_id, parsed.isoformat(), "|".join(chosen), _now_iso()),
        )
    return True, "Дата экзамена сохранена."


def get_exam(user_id, path=None):
    """None или {'date', 'subjects', 'days_left'}; days_left может быть отрицательным после экзамена."""
    with closing(_connect(path)) as conn:
        row = conn.execute(
            "SELECT exam_date, subjects FROM exam_settings WHERE user_id = ?", (user_id,)
        ).fetchone()
    if row is None:
        return None
    try:
        exam_day = datetime.strptime(row["exam_date"], "%Y-%m-%d").date()
    except ValueError:
        return None
    return {
        "date": row["exam_date"],
        "subjects": [x for x in row["subjects"].split("|") if x in SUBJECTS],
        "days_left": (exam_day - datetime.now().date()).days,
    }


def set_favorite_note(user_id, material_id, note, path=None):
    """Заметка к материалу из избранного, до 500 символов. Возвращает (успех, сообщение)."""
    if not isinstance(note, str):
        return False, "Некорректная заметка."
    note = note.strip()
    if len(note) > NOTE_MAX_LENGTH:
        return False, f"Заметка не длиннее {NOTE_MAX_LENGTH} символов."
    if any(ord(c) < 32 and c not in "\n\t" for c in note):
        return False, "Заметка содержит недопустимые символы."
    try:
        material_id = int(material_id)
    except (TypeError, ValueError):
        return False, "Материал не найден."
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "UPDATE favorites SET note = ? WHERE user_id = ? AND material_id = ?",
            (note, user_id, material_id),
        )
    if not cursor.rowcount:
        return False, "Материала нет в вашем избранном."
    return True, "Заметка сохранена."


def get_admin_counters(session_id, csrf_token=None, path=None):
    """Счётчики для панели администратора; роль проверяется по сессии на сервере."""
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn:
        one = lambda sql: conn.execute(sql).fetchone()[0]
        return {
            "pending": one("SELECT COUNT(*) FROM materials WHERE status = 'pending'"),
            "reported": one("SELECT COUNT(*) FROM materials WHERE status = 'approved' AND reports > 0"),
            "approved": one("SELECT COUNT(*) FROM materials WHERE status = 'approved'"),
            "users": one("SELECT COUNT(*) FROM users"),
        }


# ---------- личный кабинет: прогресс подготовки ----------
def set_task_status(user_id, subject, task_no, status, path=None):
    """Статус задания пользователя: 'none' (не начал), 'learning' (учу), 'mastered' (усвоил).
    Возвращает (успех, сообщение). Запись хранится только для статусов «учу» и «усвоил»."""
    if not isinstance(subject, str) or subject not in SUBJECTS:
        return False, "Неизвестный предмет."
    try:
        task_no = int(task_no)
    except (TypeError, ValueError):
        return False, "Некорректный номер задания."
    if not 1 <= task_no <= SUBJECTS[subject]:
        return False, "Некорректный номер задания."
    if status not in ("none", *TASK_STATUSES):
        return False, "Некорректный статус."
    with closing(_connect(path)) as conn, conn:
        if status == "none":
            conn.execute(
                "DELETE FROM task_progress WHERE user_id = ? AND subject = ? AND task_no = ?",
                (user_id, subject, task_no),
            )
        else:
            conn.execute(
                """
                INSERT INTO task_progress(user_id, subject, task_no, status, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, subject, task_no)
                DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
                """,
                (user_id, subject, task_no, status, _now_iso()),
            )
    return True, "Статус обновлён."


def get_task_statuses(user_id, path=None):
    """{(предмет, номер): 'learning' | 'mastered'} — только отмеченные задания."""
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT subject, task_no, status FROM task_progress WHERE user_id = ?", (user_id,)
        ).fetchall()
    return {(r["subject"], r["task_no"]): r["status"] for r in rows}


def get_progress_summary(user_id, path=None):
    """По каждому предмету: всего заданий, учу, усвоено и процент усвоенных."""
    statuses = get_task_statuses(user_id, path)
    summary = {}
    for subject, total in SUBJECTS.items():
        values = [statuses.get((subject, number)) for number in range(1, total + 1)]
        mastered = values.count("mastered")
        summary[subject] = {
            "total": total,
            "learning": values.count("learning"),
            "mastered": mastered,
            "percent": round(100 * mastered / total),
        }
    return summary


def mark_studied(user_id, material_id, path=None):
    """Отмечает опубликованный материал как изученный. True, если отметка добавлена сейчас."""
    with closing(_connect(path)) as conn, conn:
        material = _approved_material(conn, material_id)
        if material is None:
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO material_studied(user_id, material_id, created_at) VALUES (?, ?, ?)",
            (user_id, material["id"], _now_iso()),
        )
        return bool(cursor.rowcount)


def unmark_studied(user_id, material_id, path=None):
    try:
        material_id = int(material_id)
    except (TypeError, ValueError):
        return False
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "DELETE FROM material_studied WHERE user_id = ? AND material_id = ?",
            (user_id, material_id),
        )
    return cursor.rowcount > 0


def get_studied_ids(user_id, material_ids, path=None):
    ids = [int(i) for i in material_ids]
    if not ids:
        return set()
    marks = ",".join("?" for _ in ids)
    with closing(_connect(path)) as conn:
        return {r[0] for r in conn.execute(
            f"SELECT material_id FROM material_studied WHERE user_id = ? AND material_id IN ({marks})",
            [user_id, *ids])}


def get_studied(user_id, path=None):
    """Изученные опубликованные материалы, недавние сверху."""
    with closing(_connect(path)) as conn:
        return conn.execute(
            """
            SELECT m.*, s.created_at AS studied_at FROM material_studied s
            JOIN materials m ON m.id = s.material_id
            WHERE s.user_id = ? AND m.status = 'approved'
            ORDER BY s.created_at DESC, m.id DESC
            """,
            (user_id,),
        ).fetchall()


def task_fully_studied(user_id, subject, task_no, path=None):
    """True, если в задании есть опубликованные материалы и все они изучены пользователем."""
    with closing(_connect(path)) as conn:
        total, studied = conn.execute(
            """
            SELECT COUNT(*), COUNT(s.material_id) FROM materials m
            LEFT JOIN material_studied s ON s.material_id = m.id AND s.user_id = ?
            WHERE m.status = 'approved' AND m.subject = ? AND m.task_no = ?
            """,
            (user_id, subject, task_no),
        ).fetchone()
    return total > 0 and total == studied


# ---------- личный кабинет: избранное, история, статистика ----------
def _approved_material(conn, material_id):
    try:
        material_id = int(material_id)
    except (TypeError, ValueError):
        return None
    return conn.execute(
        "SELECT * FROM materials WHERE id = ? AND status = 'approved'", (material_id,)
    ).fetchone()


def add_favorite(user_id, material_id, path=None):
    """Добавляет опубликованный материал в избранное. True, если добавлен сейчас."""
    with closing(_connect(path)) as conn, conn:
        material = _approved_material(conn, material_id)
        if material is None:
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO favorites(user_id, material_id, created_at) VALUES (?, ?, ?)",
            (user_id, material["id"], _now_iso()),
        )
        return bool(cursor.rowcount)


def remove_favorite(user_id, material_id, path=None):
    try:
        material_id = int(material_id)
    except (TypeError, ValueError):
        return False
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "DELETE FROM favorites WHERE user_id = ? AND material_id = ?",
            (user_id, material_id),
        )
    return cursor.rowcount > 0


def get_favorites(user_id, path=None):
    """Избранное пользователя: только опубликованные материалы, новые сверху."""
    with closing(_connect(path)) as conn:
        return conn.execute(
            """
            SELECT m.*, f.created_at AS saved_at, f.note AS note FROM favorites f
            JOIN materials m ON m.id = f.material_id
            WHERE f.user_id = ? AND m.status = 'approved'
            ORDER BY f.created_at DESC, m.id DESC
            """,
            (user_id,),
        ).fetchall()


def user_material_flags(user_id, material_ids, path=None):
    """Для списка материалов: какие из них пользователь лайкнул и добавил в избранное.
    Возвращает (set лайкнутых, set избранных)."""
    ids = [int(i) for i in material_ids]
    if not ids:
        return set(), set()
    marks = ",".join("?" for _ in ids)
    with closing(_connect(path)) as conn:
        liked = {r[0] for r in conn.execute(
            f"SELECT material_id FROM material_likes WHERE user_id = ? AND material_id IN ({marks})",
            [user_id, *ids])}
        saved = {r[0] for r in conn.execute(
            f"SELECT material_id FROM favorites WHERE user_id = ? AND material_id IN ({marks})",
            [user_id, *ids])}
    return liked, saved


def get_material_for_redirect(material_id, path=None):
    """Опубликованный материал по id (для перехода по ссылке) или None."""
    with closing(_connect(path)) as conn:
        return _approved_material(conn, material_id)


def record_view(user_id, material_id, path=None):
    """Запоминает просмотр опубликованного материала; хранит последние HISTORY_LIMIT."""
    with closing(_connect(path)) as conn, conn:
        material = _approved_material(conn, material_id)
        if material is None:
            return False
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO material_views(user_id, material_id, viewed_at, view_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(user_id, material_id)
            DO UPDATE SET viewed_at = excluded.viewed_at, view_count = view_count + 1
            """,
            (user_id, material["id"], now),
        )
        conn.execute(
            """
            DELETE FROM material_views WHERE user_id = ? AND material_id NOT IN (
                SELECT material_id FROM material_views WHERE user_id = ?
                ORDER BY viewed_at DESC, material_id DESC LIMIT ?
            )
            """,
            (user_id, user_id, HISTORY_LIMIT),
        )
    return True


def get_history(user_id, limit=10, path=None):
    with closing(_connect(path)) as conn:
        return conn.execute(
            """
            SELECT m.*, v.viewed_at, v.view_count FROM material_views v
            JOIN materials m ON m.id = v.material_id
            WHERE v.user_id = ? AND m.status = 'approved'
            ORDER BY v.viewed_at DESC, m.id DESC LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()


def remove_history_item(user_id, material_id, path=None):
    """Убирает один материал из истории просмотров пользователя."""
    try:
        material_id = int(material_id)
    except (TypeError, ValueError):
        return False
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "DELETE FROM material_views WHERE user_id = ? AND material_id = ?",
            (user_id, material_id),
        )
    return cursor.rowcount > 0


def clear_history(user_id, path=None):
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute("DELETE FROM material_views WHERE user_id = ?", (user_id,))
    return cursor.rowcount


def get_user_materials(user_id, limit=50, path=None):
    """Материалы, добавленные пользователем, со статусами модерации."""
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT id, subject, task_no, title, kind, status, likes, added_at "
            "FROM materials WHERE user_id = ? ORDER BY added_at DESC, id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()


def get_user_stats(user_id, path=None):
    """Сводка активности пользователя для личного кабинета."""
    with closing(_connect(path)) as conn:
        by_status = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM materials WHERE user_id = ? GROUP BY status",
            (user_id,))}
        scalar = lambda sql: conn.execute(sql, (user_id,)).fetchone()[0]
        return {
            "added": sum(by_status.values()),
            "approved": by_status.get("approved", 0),
            "pending": by_status.get("pending", 0),
            "rejected": by_status.get("rejected", 0),
            "likes_received": scalar(
                "SELECT COALESCE(SUM(likes), 0) FROM materials WHERE user_id = ? AND status = 'approved'"),
            "likes_given": scalar("SELECT COUNT(*) FROM material_likes WHERE user_id = ?"),
            "favorites": scalar(
                "SELECT COUNT(*) FROM favorites f JOIN materials m ON m.id = f.material_id "
                "WHERE f.user_id = ? AND m.status = 'approved'"),
            "views": scalar(
                "SELECT COALESCE(SUM(view_count), 0) FROM material_views WHERE user_id = ?"),
            "reports_sent": scalar("SELECT COUNT(*) FROM material_reports WHERE user_id = ?"),
            "studied": scalar(
                "SELECT COUNT(*) FROM material_studied s JOIN materials m ON m.id = s.material_id "
                "WHERE s.user_id = ? AND m.status = 'approved'"),
            "viewed_materials": scalar("SELECT COUNT(*) FROM material_views WHERE user_id = ?"),
            "tasks_mastered": scalar(
                "SELECT COUNT(*) FROM task_progress WHERE user_id = ? AND status = 'mastered'"),
        }


# ---------- создание базы (ФТ-9) ----------
def _schema_version(path):
    """(версия схемы, есть ли таблица materials) для существующего файла базы."""
    with closing(_connect(path)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        has_data = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'materials'"
        ).fetchone() is not None
    return version, has_data


def _backup_before_migration(path):
    """Перед миграцией живой базы делает копию в backups/ рядом с файлом и проверяет её.
    Возвращает путь копии или None (новая база либо миграция не нужна)."""
    target = Path(path or DB_PATH)
    if not target.exists() or target.stat().st_size == 0:
        return None
    version, has_data = _schema_version(target)
    if not has_data or version >= SCHEMA_VERSION:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = target.parent / "backups" / f"{target.stem}-before-v{SCHEMA_VERSION}-{stamp}.db"
    backup_database(destination, target)
    with closing(sqlite3.connect(destination)) as copy:
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"Резервная копия повреждена: {destination}")
    old_copies = sorted(destination.parent.glob(f"{target.stem}-before-*.db"))
    for stale in old_copies[:-BACKUPS_TO_KEEP]:
        for leftover in (stale, Path(f"{stale}-wal"), Path(f"{stale}-shm")):
            leftover.unlink(missing_ok=True)
    return destination


def init_db(path=None):
    """Создаёт и обновляет схему. Перед миграцией существующей базы делается копия
    в backups/, после неё проверяются целостность и внешние ключи."""
    backup = _backup_before_migration(path)
    _init_schema(path)
    if backup is not None:
        with closing(_connect(path)) as conn:
            problems = (conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                        or conn.execute("PRAGMA foreign_key_check").fetchall())
        if problems:
            raise RuntimeError(f"После миграции база не прошла проверку. Копия до миграции: {backup}")


def _init_schema(path=None):
    """Создаёт таблицы, если их нет, и добавляет несколько стартовых материалов."""
    with closing(_connect(path)) as conn, conn:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'materials'"
        ).fetchone() is not None
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS materials (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                subject     TEXT    NOT NULL,
                task_no     INTEGER NOT NULL,
                title       TEXT    NOT NULL,
                url         TEXT    NOT NULL,
                description TEXT    NOT NULL DEFAULT '',
                kind        TEXT    NOT NULL,
                added_at    TEXT    NOT NULL,
                status      TEXT    NOT NULL DEFAULT 'pending',
                likes       INTEGER NOT NULL DEFAULT 0,
                reports     INTEGER NOT NULL DEFAULT 0,
                UNIQUE (subject, task_no, url)
            )
            """
        )
        if not table_exists:
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            seed = [
                ("Информатика", 1, "Открытый банк заданий ЕГЭ (ФИПИ)",
                 "https://ege.fipi.ru/bank/", "Официальный банк заданий для тренировки.", "статья"),
                ("Информатика", 1, "Демоверсии, спецификации и кодификаторы (ФИПИ)",
                 "https://fipi.ru/ege/demoversii-specifikacii-kodifikatory",
                 "Что именно проверяют на экзамене в этом году.", "статья"),
                ("Информатика", 2, "Решу ЕГЭ: информатика",
                 "https://inf-ege.sdamgia.ru/", "Каталог заданий с проверкой ответов.", "статья"),
            ]
            conn.executemany(
                "INSERT INTO materials (subject, task_no, title, url, description, kind, added_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'approved')",
                [(s, t, ti, u, d, k, now) for s, t, ti, u, d, k in seed],
            )

        conn.execute("PRAGMA foreign_keys = ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    login TEXT NOT NULL COLLATE NOCASE,
                    login_normalized TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user'
                        CHECK (role IN ('user', 'admin')),
                    created_at TEXT NOT NULL,
                    revoked_all_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    session_hash TEXT NOT NULL UNIQUE,
                    csrf_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS login_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    login_normalized TEXT NOT NULL,
                    ip_address TEXT NOT NULL,
                    attempted_at TEXT NOT NULL,
                    succeeded INTEGER NOT NULL CHECK (succeeded IN (0, 1))
                )
                """
            )
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_login_normalized ON users(login_normalized)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_lookup ON user_sessions(session_hash, expires_at, revoked_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id, revoked_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_window ON login_attempts(login_normalized, ip_address, attempted_at)")
            conn.execute("PRAGMA user_version = 1")
            conn.commit()
        if version < 4:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(materials)")}
            if "user_id" not in columns:
                conn.execute(
                    "ALTER TABLE materials ADD COLUMN user_id INTEGER "
                    "REFERENCES users(id) ON DELETE SET NULL"
                )
            # Избранное из ветки с версией схемы 3 хранило время в saved_at.
            favorite_columns = {row[1] for row in conn.execute("PRAGMA table_info(favorites)")}
            if "saved_at" in favorite_columns and "created_at" not in favorite_columns:
                conn.execute("ALTER TABLE favorites RENAME COLUMN saved_at TO created_at")
            for table in ("material_likes", "material_reports", "favorites"):
                conn.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {table} (
                        user_id INTEGER NOT NULL,
                        material_id INTEGER NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (user_id, material_id),
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                        FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE
                    )
                    """
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS material_views (
                    user_id INTEGER NOT NULL,
                    material_id INTEGER NOT NULL,
                    viewed_at TEXT NOT NULL,
                    view_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (user_id, material_id),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE
                )
                """
            )
            # История из ветки с версией 3 (таблица view_history) копируется; старая
            # таблица остаётся нетронутой.
            has_old_history = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'view_history'"
            ).fetchone()
            if has_old_history:
                conn.execute(
                    "INSERT OR IGNORE INTO material_views(user_id, material_id, viewed_at, view_count) "
                    "SELECT user_id, material_id, viewed_at, 1 FROM view_history"
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS register_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ip_address TEXT NOT NULL,
                    attempted_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_register_attempts ON register_attempts(ip_address, attempted_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_materials_user ON materials(user_id, added_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_views_user ON material_views(user_id, viewed_at)")
            conn.execute("PRAGMA user_version = 4")
            conn.commit()
        if version < 5:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_progress (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    subject TEXT NOT NULL,
                    task_no INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('learning', 'mastered')),
                    updated_at TEXT NOT NULL,
                    UNIQUE (user_id, subject, task_no),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS material_studied (
                    user_id INTEGER NOT NULL,
                    material_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, material_id),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_progress_user ON task_progress(user_id, subject)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_studied_user ON material_studied(user_id, created_at)")
            conn.execute("PRAGMA user_version = 5")
            conn.commit()
        if version < 6:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(favorites)")}
            if "note" not in columns:
                conn.execute("ALTER TABLE favorites ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS exam_settings (
                    user_id INTEGER PRIMARY KEY,
                    exam_date TEXT NOT NULL,
                    subjects TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute("PRAGMA user_version = 6")
            conn.commit()
        if version < 7:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            # Общий поиск сужает выборку по статусу и предмету, затем сортирует по оценке.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_materials_search "
                "ON materials(status, subject, task_no, likes)"
            )
            conn.execute("PRAGMA user_version = 7")
            conn.commit()
        if version < 8:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            # Какие стартовые подборки материалов уже загружены: каждая — ровно один раз.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS catalog_seeds (
                    name       TEXT PRIMARY KEY,
                    applied_at TEXT NOT NULL,
                    added      INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()


def apply_catalog_seed(name, rows, path=None, retire_urls=()):
    """Один раз загружает подборку одобренных материалов. Повторный вызов ничего не делает,
    поэтому материалы, которые администратор удалил, не возвращаются.
    retire_urls — ссылки из прошлых версий подборки, которые нужно убрать (только
    карточки без автора, то есть загруженные подборкой, а не добавленные учениками).
    Перед записью в непустую базу делается копия в backups/. Возвращает число добавленных."""
    for row in rows:
        errors = validate_material(*row)
        if errors:
            raise ValueError(f"Неверная строка подборки {row[:3]}: {' '.join(errors)}")
    with closing(_connect(path)) as conn:
        if conn.execute("SELECT 1 FROM catalog_seeds WHERE name = ?", (name,)).fetchone():
            return 0
        has_materials = conn.execute("SELECT 1 FROM materials LIMIT 1").fetchone() is not None
    if has_materials:
        target = Path(path or DB_PATH)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_database(target.parent / "backups" / f"{target.stem}-before-seed-{name}-{stamp}.db", target)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with closing(_connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM catalog_seeds WHERE name = ?", (name,)).fetchone():
            return 0
        for old_url in retire_urls:
            conn.execute("DELETE FROM materials WHERE url = ? AND user_id IS NULL",
                         (normalize_url(old_url),))
        added = 0
        for subject, task_no, title, url, description, kind in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO materials "
                "(subject, task_no, title, url, description, kind, added_at, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'approved')",
                (subject, task_no, title.strip(), normalize_url(url), description.strip(), kind, now),
            )
            added += cur.rowcount
        conn.execute("INSERT INTO catalog_seeds (name, applied_at, added) VALUES (?, ?, ?)",
                     (name, now, added))
    return added


def ensure_default_catalog(path=None):
    """Загружает подборку ЕГЭ-2027, если её ещё не было. В тестах отключается
    переменной WIKIEGE_SKIP_CATALOG_SEED=1."""
    if os.environ.get("WIKIEGE_SKIP_CATALOG_SEED") == "1":
        return 0
    import catalog_2027
    return apply_catalog_seed(catalog_2027.SEED_NAME, catalog_2027.MATERIALS, path,
                              retire_urls=catalog_2027.RETIRED_URLS)


# ---------- проверка данных (ФТ-4) ----------
def normalize_url(url):
    """Приводит ссылку к единому виду, чтобы находить повторы."""
    url = url.strip()
    parts = urlparse(url)
    return parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower()).geturl().rstrip("/")


def validate_material(subject, task_no, title, url, description, kind):
    """Возвращает список ошибок. Пустой список означает, что данные верны."""
    errors = []
    if not isinstance(subject, str) or subject not in SUBJECTS:
        errors.append("Выберите допустимый предмет.")
    elif (
        not isinstance(task_no, int)
        or isinstance(task_no, bool)
        or not 1 <= task_no <= SUBJECTS[subject]
    ):
        errors.append("Укажите допустимый номер задания для выбранного предмета.")

    if not isinstance(title, str) or not title.strip():
        errors.append("Укажите название материала.")
    elif len(title) > 120:
        errors.append("Название слишком длинное (максимум 120 символов).")
    if not isinstance(url, str) or not url.strip():
        errors.append("Укажите ссылку.")
    elif len(url.strip()) > 500:
        errors.append("Ссылка слишком длинная.")
    else:
        try:
            parts = urlparse(url.strip())
            port = parts.port
            valid_url = (
                parts.scheme.lower() in ("http", "https")
                and bool(parts.hostname)
                and parts.username is None
                and parts.password is None
                and (port is None or 1 <= port <= 65535)
                and not any(character.isspace() for character in url)
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            errors.append("Ссылка должна начинаться с http:// или https:// и не содержать пробелов.")
    if not isinstance(description, str):
        errors.append("Описание должно быть текстом.")
    elif len(description.strip()) > 300:
        errors.append("Описание слишком длинное (максимум 300 символов).")
    if kind not in KINDS:
        errors.append("Выберите тип материала.")
    return errors


# ---------- добавление материала (ФТ-3, ФТ-5) ----------
# ---------- правила добавления материалов ----------
RULES_TITLE_MIN = 8
RULES_DESCRIPTION_MIN = 30

RULES = [
    ("Понятное название",
     f"От {RULES_TITLE_MIN} символов: что это и о чём. Не ссылка, не «смотри тут» и не ЗАГЛАВНЫМИ буквами."),
    ("Описание обязательно",
     f"От {RULES_DESCRIPTION_MIN} символов своими словами: что внутри, кому пригодится, "
     "плюсы и минусы (например, «быстро, но без теории»)."),
    ("Ссылка на конкретный материал",
     "Нужна страница с видео, статьёй или задачами, а не главная страница сайта или пустая ссылка."),
    ("Сборник на много заданий — можно",
     "Отметьте «Это сборник задач», выберите первое подходящее задание и перечислите в описании, "
     "какие номера покрыты (например, «задания 1–12»). Тогда подойдёт и ссылка на сам сборник."),
    ("Только по теме ЕГЭ",
     "Без рекламы, платных курсов под видом бесплатных и материалов не по выбранному предмету."),
]
RULES_MODERATION = (
    "Материалы, которые не соответствуют правилам, администратор не пропустит в каталог: "
    "отклонит или попросит исправить название и описание."
)


def submission_rule_errors(title, url, description, is_collection=False):
    """Проверки по правилам сайта для материалов от учеников (дополнительно к validate_material)."""
    errors = []
    title = (title or "").strip()
    description = (description or "").strip()
    letters = [c for c in title if c.isalpha()]
    if title and len(title) < RULES_TITLE_MIN:
        errors.append(f"Название слишком короткое: опишите материал хотя бы в {RULES_TITLE_MIN} символах.")
    elif title and (title.lower().startswith(("http://", "https://", "www.")) or not letters):
        errors.append("Название должно быть словами, а не ссылкой или набором символов.")
    elif len(letters) >= 10 and all(c.isupper() for c in letters):
        errors.append("Напишите название без капса.")
    if len(description) < RULES_DESCRIPTION_MIN:
        errors.append(
            f"Добавьте описание от {RULES_DESCRIPTION_MIN} символов: что внутри и кому пригодится."
        )
    elif is_collection and not any(c.isdigit() for c in description):
        errors.append("Для сборника перечислите в описании, какие задания он покрывает (например, «задания 1–12»).")
    try:
        path_part = urlparse((url or "").strip()).path
    except ValueError:
        path_part = ""
    if url and url.strip() and not is_collection and path_part in ("", "/"):
        errors.append(
            "Дайте ссылку на конкретную страницу с материалом, а не на главную сайта. "
            "Если это сборник задач, отметьте «Это сборник задач»."
        )
    return errors


def add_material(subject, task_no, title, url, description, kind, path=None, session_id=None, csrf_token=None,
                 rules_accepted=None, is_collection=False):
    """Сохраняет материал со статусом «на проверке». Возвращает (успех, сообщение).

    Форма на сайте всегда передаёт rules_accepted (True/False): тогда материал проверяется
    ещё и по правилам сайта, а без согласия с правилами не принимается. Служебные вызовы
    (загрузка подборки, тесты) передают None и проходят только базовую проверку."""
    identity = require_user(session_id, path, csrf_token)
    errors = validate_material(subject, task_no, title, url, description, kind)
    if rules_accepted is not None:
        errors += submission_rule_errors(title, url, description, is_collection)
        if not rules_accepted:
            errors.append("Подтвердите, что материал соответствует правилам.")
    if errors:
        return False, "\n".join(errors)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        with closing(_connect(path)) as conn, conn:
            conn.execute(
                "INSERT INTO materials (subject, task_no, title, url, description, kind, added_at, user_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (subject, task_no, title.strip(), normalize_url(url), description.strip(), kind, now,
                 identity["id"]),
            )
    except sqlite3.IntegrityError:
        return False, "Такая ссылка уже есть в этом задании (возможно, она ждёт проверки)."
    return True, "Спасибо! Материал отправлен на проверку. Если он соответствует правилам, он скоро появится в каталоге."


# ---------- редактирование (правки администратора) ----------
def update_material(material_id, subject, task_no, title, url, description, kind, path=None, session_id=None, csrf_token=None):
    """Меняет поля материала из очереди проверки. Возвращает (успех, сообщение)."""
    require_admin(session_id, path=path, csrf_token=csrf_token)
    errors = validate_material(subject, task_no, title, url, description, kind)
    if errors:
        return False, " ".join(errors)
    try:
        with closing(_connect(path)) as conn, conn:
            cursor = conn.execute(
                "UPDATE materials SET subject = ?, task_no = ?, title = ?, url = ?, "
                "description = ?, kind = ? WHERE id = ?",
                (subject, task_no, title.strip(), normalize_url(url), description.strip(), kind, material_id),
            )
    except sqlite3.IntegrityError:
        return False, "Такая ссылка уже есть в этом задании (возможно, она ждёт проверки)."
    if cursor.rowcount == 0:
        return False, "Материал не найден."
    return True, "Материал обновлён."


# ---------- чтение (ФТ-2, ФТ-8) ----------
def normalize_material_kind(kind):
    """Возвращает поддержанную категорию по полю kind, не используя URL."""
    if not isinstance(kind, str):
        return None
    value = kind.strip().lower().replace("_", " ").replace("-", " ")
    if value in ("видео", "video", "videos"):
        return "видео"
    if value in ("статья", "статьи", "article", "articles"):
        return "статья"
    if value in ("ссылка", "ссылки", "link", "links", "url"):
        return "ссылка"
    return None


SEARCH_MAX_LENGTH = 100
SEARCH_MAX_WORDS = 5
SEARCH_PAGE_SIZE = 12
SEARCH_MAX_PAGE_SIZE = 100


def search_words(query):
    """Слова поискового запроса в нижнем регистре (не больше SEARCH_MAX_WORDS)."""
    if not isinstance(query, str):
        return []
    return query.strip()[:SEARCH_MAX_LENGTH].casefold().split()[:SEARCH_MAX_WORDS]


def _like_pattern(word):
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def get_materials(subject, task_no, order="likes", kind="all", path=None, search=None):
    """Одобренные материалы задания. order: 'likes' (по оценке) или 'date' (новые сверху).
    search: слова должны встретиться в названии или описании (регистр не важен)."""
    order_sql = "likes DESC, added_at DESC" if order == "likes" else "added_at DESC, id DESC"
    search_sql, params = "", [subject, task_no]
    for word in search_words(search):
        search_sql += " AND (casefold(title) LIKE ? ESCAPE '\\' OR casefold(description) LIKE ? ESCAPE '\\')"
        params += [_like_pattern(word), _like_pattern(word)]
    with closing(_connect(path)) as conn:
        materials = conn.execute(
            f"SELECT * FROM materials WHERE status = 'approved' AND subject = ? AND task_no = ?"
            f"{search_sql} ORDER BY {order_sql}",
            params,
        ).fetchall()
    if kind in (None, "all", "Все материалы"):
        return materials
    filter_kind = normalize_material_kind(kind)
    if filter_kind is None:
        return []
    return [
        material
        for material in materials
        if normalize_material_kind(material["kind"]) == filter_kind
    ]


def search_materials(query, subject=None, order="likes", kind="all", limit=SEARCH_PAGE_SIZE,
                     offset=0, path=None):
    """Поиск по названию и описанию среди одобренных материалов всех предметов и заданий.
    subject — необязательное сужение. Возвращает (строки страницы, всего найдено)."""
    words = search_words(query)
    if not words:
        return [], 0
    if subject not in (None, "") and subject not in SUBJECTS:
        return [], 0
    try:
        limit = max(1, min(int(limit), SEARCH_MAX_PAGE_SIZE))
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        return [], 0
    order_sql = "likes DESC, added_at DESC, id DESC" if order == "likes" else "added_at DESC, id DESC"
    where, params = ["status = 'approved'"], []
    if subject:
        where.append("subject = ?")
        params.append(subject)
    for word in words:
        where.append("(casefold(title) LIKE ? ESCAPE '\\' OR casefold(description) LIKE ? ESCAPE '\\')")
        params += [_like_pattern(word), _like_pattern(word)]
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            f"SELECT * FROM materials WHERE {' AND '.join(where)} ORDER BY {order_sql}", params
        ).fetchall()
    if kind not in (None, "all", "Все материалы"):
        wanted = normalize_material_kind(kind)
        rows = [] if wanted is None else [
            r for r in rows if normalize_material_kind(r["kind"]) == wanted
        ]
    return rows[offset:offset + limit], len(rows)


def count_by_task(subject, path=None):
    """Сколько одобренных материалов в каждом задании: {номер: количество}."""
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT task_no, COUNT(*) AS n FROM materials WHERE status = 'approved' AND subject = ? "
            "GROUP BY task_no",
            (subject,),
        ).fetchall()
    return {r["task_no"]: r["n"] for r in rows}


def count_by_subject(path=None):
    """Сколько одобренных материалов в каждом предмете: {предмет: количество}."""
    with closing(_connect(path)) as conn:
        rows = conn.execute(
            "SELECT subject, COUNT(*) AS n FROM materials WHERE status = 'approved' "
            "GROUP BY subject"
        ).fetchall()
    return {r["subject"]: r["n"] for r in rows}


# ---------- оценки и жалобы (ФТ-6, ФТ-7) ----------
def like(material_id, path=None, session_id=None, csrf_token=None):
    """Ставит лайк от имени пользователя. Повторный лайк не меняет счётчик.
    Возвращает True, если лайк добавлен сейчас."""
    identity = require_user(session_id, path, csrf_token)
    with closing(_connect(path)) as conn, conn:
        exists = conn.execute(
            "SELECT 1 FROM materials WHERE id = ? AND status = 'approved'", (material_id,)
        ).fetchone()
        if not exists:
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO material_likes(user_id, material_id, created_at) VALUES (?, ?, ?)",
            (identity["id"], material_id, _now_iso()),
        )
        if cursor.rowcount:
            conn.execute("UPDATE materials SET likes = likes + 1 WHERE id = ?", (material_id,))
        return bool(cursor.rowcount)


def unlike(material_id, path=None, session_id=None, csrf_token=None):
    """Снимает лайк пользователя. Возвращает True, если лайк был и снят."""
    identity = require_user(session_id, path, csrf_token)
    with closing(_connect(path)) as conn, conn:
        cursor = conn.execute(
            "DELETE FROM material_likes WHERE user_id = ? AND material_id = ?",
            (identity["id"], material_id),
        )
        if cursor.rowcount:
            conn.execute(
                "UPDATE materials SET likes = MAX(likes - 1, 0) WHERE id = ?", (material_id,)
            )
        return bool(cursor.rowcount)


def report(material_id, path=None, session_id=None, csrf_token=None):
    """Добавляет жалобу (одну от пользователя на материал). При достижении лимита
    материал скрывается до проверки. Возвращает True, если жалоба принята сейчас."""
    identity = require_user(session_id, path, csrf_token)
    with closing(_connect(path)) as conn, conn:
        exists = conn.execute(
            "SELECT 1 FROM materials WHERE id = ? AND status = 'approved'", (material_id,)
        ).fetchone()
        if not exists:
            return False
        cursor = conn.execute(
            "INSERT OR IGNORE INTO material_reports(user_id, material_id, created_at) VALUES (?, ?, ?)",
            (identity["id"], material_id, _now_iso()),
        )
        if not cursor.rowcount:
            return False
        conn.execute(
            "UPDATE materials SET reports = reports + 1, "
            "status = CASE WHEN reports + 1 >= ? THEN 'pending' ELSE status END "
            "WHERE id = ?",
            (REPORTS_LIMIT, material_id),
        )
        return True


# ---------- модерация (ФТ-5) ----------
def get_pending(path=None, session_id=None, csrf_token=None):
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT * FROM materials WHERE status = 'pending' ORDER BY added_at, id"
        ).fetchall()


def get_reported(path=None, session_id=None, csrf_token=None):
    """Показанные в каталоге материалы, на которые есть жалобы."""
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn:
        return conn.execute(
            "SELECT * FROM materials WHERE status = 'approved' AND reports > 0 "
            "ORDER BY reports DESC, id"
        ).fetchall()


def approve(material_id, path=None, session_id=None, csrf_token=None):
    """Одобряет материал и сбрасывает жалобы."""
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn, conn:
        conn.execute("UPDATE materials SET status = 'approved', reports = 0 WHERE id = ?", (material_id,))


def reject(material_id, path=None, session_id=None, csrf_token=None):
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn, conn:
        conn.execute("UPDATE materials SET status = 'rejected' WHERE id = ?", (material_id,))


def delete_material(material_id, path=None, session_id=None, csrf_token=None):
    """Удаляет материал из базы (админ убирает устаревшие или некорректные ссылки)."""
    require_admin(session_id, path=path, csrf_token=csrf_token)
    with closing(_connect(path)) as conn, conn:
        conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))
