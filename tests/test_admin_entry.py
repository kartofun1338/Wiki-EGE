"""Вход в админ-панель: вкладки «Администратор» больше нет, панель открывается через /admin."""
import sqlite3

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.testclient import TestClient

import db
import server

PASSWORD = "StrongPass123!"


@pytest.fixture
def path(tmp_path, monkeypatch):
    database = tmp_path / "admin.db"
    monkeypatch.setattr(db, "DB_PATH", database)
    db.init_db(database)
    return database


@pytest.fixture
def client(path):
    app = Starlette(routes=server.ROUTES, middleware=[Middleware(server.SecurityHeadersMiddleware)])
    return TestClient(app, follow_redirects=False)


def make_user(path, login, role="user"):
    ok, message, normalized = db.register_user(login, PASSWORD, PASSWORD, path=path)
    assert ok, message
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE users SET role = ? WHERE login_normalized = ?", (role, normalized))


def login(client, name, next_page=None):
    page = client.get("/auth/login" + (f"?next={next_page}" if next_page else ""))
    data = {"_csrf": client.cookies.get("wiki_ege_csrf"), "login": name, "password": PASSWORD}
    if next_page is not None:
        data["next"] = next_page
    return page, client.post("/auth/login", data=data)


def test_guest_is_sent_to_login_with_admin_hint(client):
    response = client.get("/admin")
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=admin"
    page = client.get("/auth/login?next=admin")
    assert 'name="next" value="admin"' in page.text
    assert "Вход в админ-панель" in page.text


def test_admin_login_goes_straight_to_panel(path, client):
    make_user(path, "boss01", role="admin")
    _, response = login(client, "boss01", next_page="admin")
    assert response.status_code == 303
    assert response.headers["location"] == server.ADMIN_PANEL_URL
    again = client.get("/admin")
    assert again.headers["location"] == server.ADMIN_PANEL_URL


def test_regular_user_gets_403(path, client):
    make_user(path, "pupil01")
    _, response = login(client, "pupil01", next_page="admin")
    assert response.headers["location"] == "/admin"
    denied = client.get("/admin")
    assert denied.status_code == 403
    assert "Нет доступа" in denied.text


def test_next_parameter_cannot_redirect_elsewhere(path, client):
    make_user(path, "pupil02")
    page, response = login(client, "pupil02", next_page="https://evil.example/")
    assert 'name="next"' not in page.text
    assert response.headers["location"] == "/"


def test_normal_login_still_goes_to_catalog(path, client):
    make_user(path, "boss02", role="admin")
    _, response = login(client, "boss02")
    assert response.headers["location"] == "/"


def test_profile_shows_admin_link_only_to_admin(path, client):
    make_user(path, "boss03", role="admin")
    login(client, "boss03")
    assert 'href="/admin"' in client.get("/auth/profile").text
    other = TestClient(client.app, follow_redirects=False)
    make_user(path, "pupil03")
    login(other, "pupil03")
    assert 'href="/admin"' not in other.get("/auth/profile").text
