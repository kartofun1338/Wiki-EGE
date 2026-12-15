"""Личный кабинет, безопасность входа, избранное, история и статистика."""
import re
import sqlite3

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.testclient import TestClient

import db
import server

PASSWORD = "StrongPass123!"
NEW_PASSWORD = "BrandNewPass456?"


@pytest.fixture
def path(tmp_path, monkeypatch):
    database = tmp_path / "cabinet.db"
    monkeypatch.setattr(db, "DB_PATH", database)
    db.init_db(database)
    return database


@pytest.fixture
def make_client(path):
    def factory():
        app = Starlette(
            routes=server.ROUTES,
            middleware=[Middleware(server.SecurityHeadersMiddleware)],
        )
        return TestClient(app, follow_redirects=False)
    return factory


def make_user(path, login="cabinet", role="user"):
    ok, message, normalized = db.register_user(login, PASSWORD, PASSWORD, path=path)
    assert ok, message
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE users SET role = ? WHERE login_normalized = ?", (role, normalized)
        )
        return connection.execute(
            "SELECT id FROM users WHERE login_normalized = ?", (normalized,)
        ).fetchone()[0]


def http_login(client, login="cabinet", password=PASSWORD):
    client.get("/auth/login")
    return client.post(
        "/auth/login",
        data={"_csrf": client.cookies.get("wiki_ege_csrf"), "login": login, "password": password},
    )


def post(client, url, **data):
    return client.post(url, data={"_csrf": client.cookies.get("wiki_ege_csrf"), **data})


def first_material(path):
    return db.get_materials("Информатика", 1, path=path)[0]


# ---------- вход, заголовки, доступ ----------
def test_profile_requires_login_and_sets_security_headers(path, make_client):
    client = make_client()
    response = client.get("/auth/profile")
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login"
    assert response.headers["x-content-type-options"] == "nosniff"

    make_user(path)
    assert http_login(client).status_code == 303
    page = client.get("/auth/profile")
    assert page.status_code == 200
    assert "cabinet" in page.text
    for name, expected in {
        "cache-control": "no-store",
        "x-frame-options": "SAMEORIGIN",
        "x-content-type-options": "nosniff",
        "referrer-policy": "strict-origin-when-cross-origin",
    }.items():
        assert expected in page.headers[name]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


def test_session_cookie_is_httponly(path, make_client):
    make_user(path)
    client = make_client()
    response = http_login(client)
    cookie = next(h for h in response.headers.get_list("set-cookie") if h.startswith("wiki_ege_session"))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie


@pytest.mark.parametrize("url", [
    "/auth/change-password", "/auth/change-login", "/auth/favorite-remove",
    "/auth/history-clear", "/auth/history-remove", "/auth/revoke-all", "/auth/revoke-session", "/auth/logout",
])
def test_post_actions_require_csrf(path, make_client, url):
    make_user(path)
    client = make_client()
    http_login(client)
    assert client.post(url, data={}).status_code == 403
    assert client.post(url, data={"_csrf": "wrong"}).status_code == 403


def test_profile_post_requires_login_even_with_valid_csrf(path, make_client):
    client = make_client()
    client.get("/auth/login")
    response = post(client, "/auth/change-password", current_password="x",
                    new_password="y", new_password_confirm="y")
    assert response.status_code == 303 and response.headers["location"] == "/auth/login"


# ---------- логин и регистрация ----------
@pytest.mark.parametrize("login", ["аlice1", "pаypal", "ab", "a b c", "<script>", "x" * 33])
def test_register_rejects_mixed_script_and_odd_logins(path, login):
    ok, _, _ = db.register_user(login, PASSWORD, PASSWORD, path=path)
    assert not ok


@pytest.mark.parametrize("login", ["Анатолий", "vasya228", "ivan.petrov-1", "Аня_2026"])
def test_register_accepts_normal_logins(path, login):
    ok, message, _ = db.register_user(login, PASSWORD, PASSWORD, path=path)
    assert ok, message


def test_registration_is_rate_limited_per_ip(path, make_client):
    client = make_client()
    results = []
    for index in range(db.MAX_REGISTRATIONS_PER_HOUR + 2):
        client.get("/auth/register")
        results.append(post(
            client, "/auth/register", login=f"newuser{index}",
            password=PASSWORD, password_confirm=PASSWORD,
        ).status_code)
    assert results[: db.MAX_REGISTRATIONS_PER_HOUR] == [303] * db.MAX_REGISTRATIONS_PER_HOUR
    assert results[db.MAX_REGISTRATIONS_PER_HOUR:] == [400, 400]


def test_unknown_login_fails_without_revealing_it(path):
    make_user(path)
    user, message = db.authenticate_login("nobody", PASSWORD, "10.1.1.1", path=path)
    other, other_message = db.authenticate_login("cabinet", "WrongPass123!", "10.1.1.1", path=path)
    assert user is None and other is None and message == other_message


# ---------- сессии ----------
def test_multiple_sessions_with_cap(path):
    user_id = make_user(path)
    sessions = [db.create_session(user_id, path=path) for _ in range(db.MAX_SESSIONS_PER_USER + 2)]
    alive = [db.get_session(s, c, path=path) is not None for s, c in sessions]
    assert alive.count(True) == db.MAX_SESSIONS_PER_USER
    assert alive[:2] == [False, False] and all(alive[2:])
    assert len(db.get_profile(user_id, path=path)[1]) == db.MAX_SESSIONS_PER_USER


def test_revoke_other_users_session_row_is_ignored(path, make_client):
    make_user(path, "owner1")
    victim_id = make_user(path, "victim1")
    victim_session, victim_csrf = db.create_session(victim_id, path=path)
    row_id = db.get_session(victim_session, victim_csrf, path=path)["session_row_id"]
    client = make_client()
    http_login(client, "owner1")
    assert post(client, "/auth/revoke-session", session_row_id=str(row_id)).status_code == 303
    assert db.get_session(victim_session, victim_csrf, path=path) is not None


def test_logout_and_revoke_all_clear_cookies(path, make_client):
    make_user(path)
    client = make_client()
    http_login(client)
    response = post(client, "/auth/logout")
    assert response.status_code == 303
    assert client.get("/auth/profile").headers["location"] == "/auth/login"
    http_login(client)
    assert post(client, "/auth/revoke-all").status_code == 303
    assert client.get("/auth/profile").headers["location"] == "/auth/login"


# ---------- смена пароля и логина ----------
def test_change_password_keeps_current_session_and_revokes_others(path, make_client):
    user_id = make_user(path)
    other_session, other_csrf = db.create_session(user_id, path=path)
    client = make_client()
    http_login(client)

    wrong = post(client, "/auth/change-password", current_password="Nope12345678",
                 new_password=NEW_PASSWORD, new_password_confirm=NEW_PASSWORD)
    assert wrong.status_code == 400 and "неверно" in wrong.text

    weak = post(client, "/auth/change-password", current_password=PASSWORD,
                new_password="short", new_password_confirm="short")
    assert weak.status_code == 400

    same = post(client, "/auth/change-password", current_password=PASSWORD,
                new_password=PASSWORD, new_password_confirm=PASSWORD)
    assert same.status_code == 400 and "отличаться" in same.text

    ok = post(client, "/auth/change-password", current_password=PASSWORD,
              new_password=NEW_PASSWORD, new_password_confirm=NEW_PASSWORD)
    assert ok.status_code == 303 and ok.headers["location"] == "/auth/profile?ok=password"
    assert db.get_session(other_session, other_csrf, path=path) is None
    assert client.get("/auth/profile").status_code == 200
    assert db.authenticate_login("cabinet", PASSWORD, "9.9.9.9", path=path)[0] is None
    assert db.authenticate_login("cabinet", NEW_PASSWORD, "9.9.9.9", path=path)[0] is not None


def test_change_password_attempts_are_rate_limited(path, make_client):
    make_user(path)
    client = make_client()
    http_login(client)
    for _ in range(db.MAX_LOGIN_ATTEMPTS):
        post(client, "/auth/change-password", current_password="Wrong12345678",
             new_password=NEW_PASSWORD, new_password_confirm=NEW_PASSWORD)
    blocked = post(client, "/auth/change-password", current_password=PASSWORD,
                   new_password=NEW_PASSWORD, new_password_confirm=NEW_PASSWORD)
    assert blocked.status_code == 400 and "Слишком много" in blocked.text


def test_change_login(path, make_client):
    make_user(path)
    make_user(path, "taken1")
    client = make_client()
    http_login(client)
    assert post(client, "/auth/change-login", new_login="fresh_name",
                current_password="Wrong12345678").status_code == 400
    assert "занят" in post(client, "/auth/change-login", new_login="TAKEN1",
                           current_password=PASSWORD).text
    assert post(client, "/auth/change-login", new_login="fresh-nаme",  # кириллическая «а»
                current_password=PASSWORD).status_code == 400
    ok = post(client, "/auth/change-login", new_login="fresh_name", current_password=PASSWORD)
    assert ok.status_code == 303
    assert "fresh_name" in client.get("/auth/profile").text
    assert db.authenticate_login("fresh_name", PASSWORD, "8.8.8.8", path=path)[0] is not None


# ---------- избранное, история, статистика ----------
def test_go_records_history_and_redirects_only_for_approved(path, make_client):
    user_id = make_user(path)
    material = first_material(path)
    client = make_client()

    anonymous = client.get(f"/go/{material['id']}")
    assert anonymous.status_code == 302 and anonymous.headers["location"] == material["url"]
    assert db.get_history(user_id, path=path) == []

    http_login(client)
    assert client.get(f"/go/{material['id']}").status_code == 302
    client.get(f"/go/{material['id']}")
    history = db.get_history(user_id, path=path)
    assert [row["id"] for row in history] == [material["id"]]
    assert history[0]["view_count"] == 2

    assert client.get("/go/999999").status_code == 404
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE materials SET status = 'pending' WHERE id = ?", (material["id"],))
    assert client.get(f"/go/{material['id']}").status_code == 404
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE materials SET status = 'approved', url = 'javascript:alert(1)' WHERE id = ?",
            (material["id"],),
        )
    assert client.get(f"/go/{material['id']}").status_code == 404


def test_favorites_flow_and_profile_page(path, make_client):
    user_id = make_user(path)
    material = first_material(path)
    assert db.add_favorite(user_id, material["id"], path=path)
    assert not db.add_favorite(user_id, material["id"], path=path)
    client = make_client()
    http_login(client)
    page = client.get("/auth/profile").text
    assert material["title"] in page and f"/go/{material['id']}" in page

    response = post(client, "/auth/favorite-remove", material_id=str(material["id"]))
    assert response.headers["location"] == "/auth/profile?ok=favorite"
    assert db.get_favorites(user_id, path=path) == []
    assert post(client, "/auth/favorite-remove", material_id="abc").status_code == 303
    assert "убран из избранного" in client.get("/auth/profile?ok=favorite").text
    assert "evil" not in client.get("/auth/profile?ok=<script>evil</script>").text


def test_history_clear_and_limit(path, make_client):
    user_id = make_user(path)
    admin_session, admin_csrf = db.create_session(make_user(path, "boss1", "admin"), path=path)
    for index in range(db.HISTORY_LIMIT + 5):
        db.add_material("Информатика", 3, f"Материал {index}", f"https://example.test/{index}",
                        "", "статья", path=path, session_id=admin_session, csrf_token=admin_csrf)
    for row in db.get_pending(path=path, session_id=admin_session, csrf_token=admin_csrf):
        db.approve(row["id"], path=path, session_id=admin_session, csrf_token=admin_csrf)
    for row in db.get_materials("Информатика", 3, path=path):
        assert db.record_view(user_id, row["id"], path=path)
    assert len(db.get_history(user_id, limit=1000, path=path)) == db.HISTORY_LIMIT

    client = make_client()
    http_login(client)
    assert post(client, "/auth/history-clear").headers["location"] == "/auth/profile?ok=history"
    assert db.get_history(user_id, limit=1000, path=path) == []


def test_user_content_is_escaped_in_profile(path, make_client):
    user_id = make_user(path)
    admin_session, admin_csrf = db.create_session(make_user(path, "boss1", "admin"), path=path)
    db.add_material("Информатика", 4, "<script>alert(1)</script>", "https://example.test/xss",
                    "", "статья", path=path, session_id=admin_session, csrf_token=admin_csrf)
    row = db.get_pending(path=path, session_id=admin_session, csrf_token=admin_csrf)[0]
    db.approve(row["id"], path=path, session_id=admin_session, csrf_token=admin_csrf)
    db.add_favorite(user_id, row["id"], path=path)
    db.record_view(user_id, row["id"], path=path)
    client = make_client()
    http_login(client)
    page = client.get("/auth/profile").text
    assert "<script>alert(1)" not in page
    assert page.count("&lt;script&gt;alert(1)&lt;/script&gt;") >= 2


def test_stats_and_my_materials(path, make_client):
    user_id = make_user(path)
    admin_id = make_user(path, "boss1", "admin")
    session_id, csrf = db.create_session(user_id, path=path)
    admin_session, admin_csrf = db.create_session(admin_id, path=path)
    assert db.add_material("Физика", 2, "Моя статья", "https://example.test/mine", "",
                           "статья", path=path, session_id=session_id, csrf_token=csrf)[0]
    assert db.add_material("Физика", 2, "Вторая", "https://example.test/second", "",
                           "ссылка", path=path, session_id=session_id, csrf_token=csrf)[0]
    pending = db.get_pending(path=path, session_id=admin_session, csrf_token=admin_csrf)
    mine = next(r for r in pending if r["title"] == "Моя статья")
    db.approve(mine["id"], path=path, session_id=admin_session, csrf_token=admin_csrf)
    db.like(mine["id"], path=path, session_id=admin_session, csrf_token=admin_csrf)
    seed = first_material(path)
    db.like(seed["id"], path=path, session_id=session_id, csrf_token=csrf)
    db.report(seed["id"], path=path, session_id=session_id, csrf_token=csrf)
    db.add_favorite(user_id, seed["id"], path=path)
    db.record_view(user_id, seed["id"], path=path)

    stats = db.get_user_stats(user_id, path=path)
    assert stats == {
        "added": 2, "approved": 1, "pending": 1, "rejected": 0, "likes_received": 1,
        "likes_given": 1, "favorites": 1, "views": 1, "reports_sent": 1,
        "studied": 0, "viewed_materials": 1, "tasks_mastered": 0,
    }
    titles = {row["title"]: row["status"] for row in db.get_user_materials(user_id, path=path)}
    assert titles == {"Моя статья": "approved", "Вторая": "pending"}

    client = make_client()
    http_login(client)
    page = client.get("/auth/profile").text
    assert "Опубликован" in page and "На проверке" in page


# ---------- права и лайки ----------
def test_moderation_reads_require_admin(path):
    user_id = make_user(path)
    session_id, csrf = db.create_session(user_id, path=path)
    for call in (db.get_pending, db.get_reported):
        with pytest.raises(PermissionError):
            call(path=path)
        with pytest.raises(PermissionError):
            call(path=path, session_id=session_id, csrf_token=csrf)


def test_like_requires_matching_csrf_and_only_published(path):
    user_id = make_user(path)
    session_id, csrf = db.create_session(user_id, path=path)
    material = first_material(path)
    with pytest.raises(PermissionError):
        db.like(material["id"], path=path, session_id=session_id, csrf_token="forged")
    with pytest.raises(PermissionError):
        db.add_material("Информатика", 1, "T", "https://example.test/t", "", "статья",
                        path=path, session_id=session_id, csrf_token="forged")
    assert not db.like(424242, path=path, session_id=session_id, csrf_token=csrf)
    assert db.like(material["id"], path=path, session_id=session_id, csrf_token=csrf)
    assert db.unlike(material["id"], path=path, session_id=session_id, csrf_token=csrf)
    assert not db.unlike(material["id"], path=path, session_id=session_id, csrf_token=csrf)
    assert first_material(path)["likes"] == 0


# ---------- миграция ----------
def test_migration_v1_to_v2_keeps_data(tmp_path):
    legacy = tmp_path / "legacy.db"
    with sqlite3.connect(legacy) as connection:
        connection.executescript(
            """
            CREATE TABLE materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, task_no INTEGER NOT NULL,
                title TEXT NOT NULL, url TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL, added_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                likes INTEGER NOT NULL DEFAULT 0, reports INTEGER NOT NULL DEFAULT 0,
                UNIQUE (subject, task_no, url));
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL COLLATE NOCASE,
                login_normalized TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
                created_at TEXT NOT NULL, revoked_all_at TEXT);
            CREATE TABLE user_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                session_hash TEXT NOT NULL UNIQUE, csrf_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, revoked_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
            CREATE TABLE login_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, login_normalized TEXT NOT NULL,
                ip_address TEXT NOT NULL, attempted_at TEXT NOT NULL,
                succeeded INTEGER NOT NULL CHECK (succeeded IN (0,1)));
            INSERT INTO materials(subject, task_no, title, url, kind, added_at, status, likes)
                VALUES ('Физика', 3, 'Старый материал', 'https://example.test/old', 'статья',
                        '2026-01-01 10:00', 'approved', 7);
            PRAGMA user_version = 1;
            """
        )
    db.init_db(legacy)
    db.init_db(legacy)
    with sqlite3.connect(legacy) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        row = connection.execute("SELECT title, likes, user_id FROM materials").fetchone()
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert row == ("Старый материал", 7, None)
    assert {"favorites", "material_likes", "material_reports", "material_views",
            "register_attempts"} <= tables


def test_deleting_user_cascades_personal_data(path):
    user_id = make_user(path)
    material = first_material(path)
    session_id, csrf = db.create_session(user_id, path=path)
    db.like(material["id"], path=path, session_id=session_id, csrf_token=csrf)
    db.add_favorite(user_id, material["id"], path=path)
    db.record_view(user_id, material["id"], path=path)
    with db._connect(path) as connection:
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
    with sqlite3.connect(path) as connection:
        for table in ("material_likes", "favorites", "material_views", "user_sessions"):
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


# ---------- совместимость с базой из ветки «избранное + view_history» (схема v3) ----------
def make_v3_database(target):
    """База, какой её оставляла другая версия проекта: favorites.saved_at и view_history."""
    with sqlite3.connect(target) as connection:
        connection.executescript(
            """
            CREATE TABLE materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, task_no INTEGER NOT NULL,
                title TEXT NOT NULL, url TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL, added_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                likes INTEGER NOT NULL DEFAULT 0, reports INTEGER NOT NULL DEFAULT 0,
                UNIQUE (subject, task_no, url));
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL COLLATE NOCASE,
                login_normalized TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
                created_at TEXT NOT NULL, revoked_all_at TEXT);
            CREATE TABLE user_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                session_hash TEXT NOT NULL UNIQUE, csrf_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, revoked_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE);
            CREATE TABLE login_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, login_normalized TEXT NOT NULL,
                ip_address TEXT NOT NULL, attempted_at TEXT NOT NULL,
                succeeded INTEGER NOT NULL CHECK (succeeded IN (0,1)));
            CREATE TABLE favorites (user_id INTEGER NOT NULL, material_id INTEGER NOT NULL,
                saved_at TEXT NOT NULL, PRIMARY KEY (user_id, material_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE);
            CREATE TABLE view_history (user_id INTEGER NOT NULL, material_id INTEGER NOT NULL,
                viewed_at TEXT NOT NULL, PRIMARY KEY (user_id, material_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE CASCADE);
            INSERT INTO materials(subject, task_no, title, url, kind, added_at, status)
                VALUES ('Физика', 3, 'Материал', 'https://example.test/m', 'статья', '2026-01-01 10:00', 'approved');
            INSERT INTO users(login, login_normalized, password_hash, role, created_at)
                VALUES ('old', 'old', 'x', 'user', '2026-01-01T10:00:00');
            INSERT INTO favorites VALUES (1, 1, '2026-02-02T10:00:00');
            INSERT INTO view_history VALUES (1, 1, '2026-02-03T11:00:00');
            PRAGMA user_version = 3;
            """
        )


def test_migration_from_v3_branch_keeps_favorites_and_history(tmp_path):
    legacy = tmp_path / "v3.db"
    make_v3_database(legacy)
    db.init_db(legacy)
    db.init_db(legacy)
    with sqlite3.connect(legacy) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert connection.execute("SELECT created_at FROM favorites").fetchone()[0] == "2026-02-02T10:00:00"
        assert connection.execute("SELECT viewed_at, view_count FROM material_views").fetchall() == [
            ("2026-02-03T11:00:00", 1)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert [r["id"] for r in db.get_favorites(1, path=legacy)] == [1]
    assert [r["id"] for r in db.get_history(1, path=legacy)] == [1]


def test_history_remove_item_and_cross_site_view_not_recorded(path, make_client):
    user_id = make_user(path)
    material = first_material(path)
    client = make_client()
    http_login(client)
    client.get(f"/go/{material['id']}", headers={"sec-fetch-site": "cross-site"})
    assert db.get_history(user_id, path=path) == []
    client.get(f"/go/{material['id']}", headers={"sec-fetch-site": "same-origin"})
    assert len(db.get_history(user_id, path=path)) == 1
    other_id = make_user(path, "other1")
    db.record_view(other_id, material["id"], path=path)
    response = post(client, "/auth/history-remove", material_id=str(material["id"]))
    assert response.headers["location"] == "/auth/profile?ok=history-item"
    assert db.get_history(user_id, path=path) == []
    assert len(db.get_history(other_id, path=path)) == 1  # чужая история не тронута
    assert post(client, "/auth/history-remove", material_id="abc").status_code == 303
