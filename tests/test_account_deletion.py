"""Этап 2: удаление аккаунта."""
import sqlite3

import pytest

import db
from test_cabinet import (  # noqa: F401  (фикстуры и помощники)
    PASSWORD, first_material, http_login, make_client, make_user, path, post,
)


def delete(client, password=PASSWORD, confirm=True):
    data = {"current_password": password}
    if confirm:
        data["confirm"] = "yes"
    return post(client, "/auth/delete-account", **data)


def count(path, table, where="", params=()):
    with sqlite3.connect(path) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table} {where}", params).fetchone()[0]


def test_delete_account_cascades_personal_data_but_keeps_materials(path, make_client):
    user_id = make_user(path, "leaver1")
    other_id = make_user(path, "stayer1")
    session_id, csrf = db.create_session(user_id, path=path)
    other_session, other_csrf = db.create_session(other_id, path=path)
    seed = first_material(path)

    assert db.add_material("Физика", 2, "Мой материал", "https://example.test/mine", "", "статья",
                           path=path, session_id=session_id, csrf_token=csrf)[0]
    db.like(seed["id"], path=path, session_id=session_id, csrf_token=csrf)
    db.like(seed["id"], path=path, session_id=other_session, csrf_token=other_csrf)
    db.report(seed["id"], path=path, session_id=session_id, csrf_token=csrf)
    for uid in (user_id, other_id):
        db.add_favorite(uid, seed["id"], path=path)
        db.record_view(uid, seed["id"], path=path)
    likes_before = first_material(path)["likes"]
    assert likes_before == 2

    client = make_client()
    http_login(client, "leaver1")
    response = delete(client)
    assert response.status_code == 303 and response.headers["location"] == "/"

    # личные данные ушли
    assert count(path, "users", "WHERE id = ?", (user_id,)) == 0
    for table in ("user_sessions", "material_likes", "material_reports", "favorites", "material_views"):
        assert count(path, table, "WHERE user_id = ?", (user_id,)) == 0
    # материал остался без автора, счётчик лайков пересчитан, жалобы сохранены как сигнал
    mine = [r for r in db.get_pending(path=path, session_id=db.create_session(
        make_user(path, "mod1", "admin"), path=path)[0], csrf_token=None)]
    assert any(r["title"] == "Мой материал" for r in mine)
    assert count(path, "materials", "WHERE title = 'Мой материал' AND user_id IS NULL") == 1
    row = first_material(path)
    assert row["likes"] == 1 and row["reports"] == 1
    # чужие данные не тронуты
    assert count(path, "favorites", "WHERE user_id = ?", (other_id,)) == 1
    assert count(path, "material_views", "WHERE user_id = ?", (other_id,)) == 1
    assert count(path, "material_likes", "WHERE user_id = ?", (other_id,)) == 1
    assert db.get_session(other_session, other_csrf, path=path) is not None
    # старая сессия недействительна, логин освободился
    assert db.get_session(session_id, csrf, path=path) is None
    assert client.get("/auth/profile").headers["location"] == "/auth/login"
    assert db.register_user("leaver1", PASSWORD, PASSWORD, path=path)[0]
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_guest_cannot_delete_anything(path, make_client):
    victim = make_user(path, "victim1")
    client = make_client()
    client.get("/auth/login")
    response = delete(client)
    assert response.status_code == 303 and response.headers["location"] == "/auth/login"
    assert count(path, "users", "WHERE id = ?", (victim,)) == 1


def test_user_id_comes_only_from_session_not_from_form(path, make_client):
    make_user(path, "attacker1")
    victim = make_user(path, "victim1")
    client = make_client()
    http_login(client, "attacker1")
    post(client, "/auth/delete-account", current_password=PASSWORD, confirm="yes",
         user_id=str(victim), id=str(victim))
    assert count(path, "users", "WHERE id = ?", (victim,)) == 1
    assert count(path, "users", "WHERE login_normalized = 'attacker1'") == 0


def test_wrong_password_and_missing_confirmation_keep_account(path, make_client):
    user_id = make_user(path, "keeper1")
    client = make_client()
    http_login(client, "keeper1")
    wrong = delete(client, password="Wrong12345678")
    assert wrong.status_code == 400 and "неверно" in wrong.text
    unconfirmed = delete(client, confirm=False)
    assert unconfirmed.status_code == 400 and "необратимо" in unconfirmed.text
    assert count(path, "users", "WHERE id = ?", (user_id,)) == 1
    assert client.get("/auth/profile").status_code == 200


def test_delete_requires_csrf(path, make_client):
    user_id = make_user(path, "csrfuser")
    client = make_client()
    http_login(client, "csrfuser")
    assert client.post("/auth/delete-account",
                       data={"current_password": PASSWORD, "confirm": "yes"}).status_code == 403
    assert client.post("/auth/delete-account",
                       data={"_csrf": "forged", "current_password": PASSWORD, "confirm": "yes"}).status_code == 403
    assert count(path, "users", "WHERE id = ?", (user_id,)) == 1


def test_password_guessing_on_delete_is_rate_limited(path, make_client):
    user_id = make_user(path, "guessed1")
    client = make_client()
    http_login(client, "guessed1")
    for _ in range(db.MAX_LOGIN_ATTEMPTS):
        delete(client, password="Wrong12345678")
    blocked = delete(client)  # даже верный пароль после лимита не проходит
    assert blocked.status_code == 400 and "Слишком много" in blocked.text
    assert count(path, "users", "WHERE id = ?", (user_id,)) == 1


def test_last_admin_cannot_delete_self_but_one_of_two_can(path, make_client):
    first = make_user(path, "admin1", "admin")
    client = make_client()
    http_login(client, "admin1")
    refused = delete(client)
    assert refused.status_code == 400 and "последний администратор" in refused.text
    assert count(path, "users", "WHERE id = ?", (first,)) == 1

    make_user(path, "admin2", "admin")
    # лимит попыток не должен мешать: до этого была только одна ошибка-отказ без неверного пароля
    allowed = delete(client)
    assert allowed.status_code == 303
    assert count(path, "users", "WHERE role = 'admin'") == 1


def test_delete_account_function_rejects_unknown_user(path):
    assert db.delete_account(424242, PASSWORD, path=path) == (False, "Аккаунт не найден.")


def test_profile_shows_delete_form(path, make_client):
    make_user(path, "viewer1")
    client = make_client()
    http_login(client, "viewer1")
    page = client.get("/auth/profile").text
    assert 'action="/auth/delete-account"' in page and 'name="confirm"' in page
