"""Этап 4: дата экзамена, «Продолжить», заметки к избранному, счётчики админа, миграция v6."""
import sqlite3
from datetime import date, timedelta

import pytest

import db
from tests.test_cabinet import (  # noqa: F401
    path, make_client, make_user, http_login, post, first_material, PASSWORD,
)


def login(path, make_client, name="pupil", role="user"):
    uid = make_user(path, name, role)
    client = make_client()
    assert http_login(client, name).status_code == 303
    return client, uid


def iso(days):
    return (date.today() + timedelta(days=days)).isoformat()


def test_exam_set_get_and_validation(path):
    uid = make_user(path)
    assert db.get_exam(uid, path) is None
    assert db.set_exam(uid, iso(10), ["Физика", "Физика", "Информатика"], path=path)[0]
    exam = db.get_exam(uid, path)
    assert exam["days_left"] == 10 and exam["subjects"] == ["Физика", "Информатика"]
    for bad_date in ["2020-01-01", "31.12.2030", "abc", iso(3 * 365 + 5), iso(-1)]:
        assert not db.set_exam(uid, bad_date, [], path=path)[0]
    assert not db.set_exam(uid, iso(5), ["Астрономия"], path=path)[0]
    assert db.get_exam(uid, path)["days_left"] == 10  # плохие вводы ничего не меняют
    assert db.set_exam(uid, "", [], path=path)[0]
    assert db.get_exam(uid, path) is None


def test_exam_route_guest_csrf_and_isolation(path, make_client):
    guest = make_client(); guest.get("/auth/login")
    assert post(guest, "/auth/exam", exam_date=iso(5)).status_code in (303, 401, 403)
    client, uid = login(path, make_client)
    other = make_user(path, "other")
    assert client.post("/auth/exam", data={"exam_date": iso(5)}).status_code == 403
    assert post(client, "/auth/exam", exam_date=iso(5), subjects=["Физика"], user_id=str(other)).status_code == 303
    assert db.get_exam(uid, path)["subjects"] == ["Физика"]
    assert db.get_exam(other, path) is None
    assert post(client, "/auth/exam", exam_date="bad").status_code == 400
    page = client.get("/auth/profile").text
    assert "До экзамена 5 дней" in page and "Мой экзамен" in page


def test_exam_days_wording():
    import server
    assert server._days_text(1) == "До экзамена 1 день"
    assert server._days_text(2) == "До экзамена 2 дня"
    assert server._days_text(11) == "До экзамена 11 дней"
    assert server._days_text(21) == "До экзамена 21 день"
    assert server._days_text(0) == "Экзамен сегодня"


def test_favorite_note_rules(path):
    a, b = make_user(path, "usera"), make_user(path, "userb")
    m = first_material(path)
    assert not db.set_favorite_note(a, m["id"], "заметка", path=path)[0]  # не в избранном
    db.add_favorite(a, m["id"], path=path)
    assert db.set_favorite_note(a, m["id"], "  повторить  ", path=path)[0]
    assert db.get_favorites(a, path)[0]["note"] == "повторить"
    assert db.set_favorite_note(a, m["id"], "x" * 500, path=path)[0]
    assert not db.set_favorite_note(a, m["id"], "x" * 501, path=path)[0]
    assert not db.set_favorite_note(a, m["id"], "bad\x00", path=path)[0]
    assert not db.set_favorite_note(a, "abc", "x", path=path)[0]
    db.add_favorite(b, m["id"], path=path)
    assert db.get_favorites(b, path)[0]["note"] == ""  # чужая заметка не видна
    db.set_favorite_note(b, m["id"], "моя", path=path)
    assert db.get_favorites(a, path)[0]["note"] == "x" * 500


def test_note_route_escapes_and_requires_csrf(path, make_client):
    client, uid = login(path, make_client)
    m = first_material(path)
    db.add_favorite(uid, m["id"], path=path)
    assert client.post("/auth/favorite-note", data={"material_id": str(m["id"]), "note": "x"}).status_code == 403
    assert post(client, "/auth/favorite-note", material_id=str(m["id"]), note="<script>alert(1)</script>").status_code == 303
    page = client.get("/auth/profile").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert post(client, "/auth/favorite-note", material_id=str(m["id"]), note="y" * 501).status_code == 400
    assert post(client, "/auth/favorite-note", material_id="99999", note="z").status_code == 400


def test_resume_block_in_profile(path, make_client):
    client, uid = login(path, make_client)
    page = client.get("/auth/profile").text
    assert "Продолжить" in page and "Откройте материал из каталога" in page
    m = first_material(path)
    assert client.get(f"/go/{m['id']}", headers={"sec-fetch-site": "same-origin"}).status_code == 302
    assert m["title"] in client.get("/auth/profile").text
    assert len(db.get_history(uid, limit=4, path=path)) == 1


def test_admin_counters_require_admin(path):
    admin = make_user(path, "boss", "admin")
    user = make_user(path, "pupil")
    sess_admin = db.create_session(admin, path=path)
    sess_user = db.create_session(user, path=path)
    sid = lambda s: s[0] if isinstance(s, tuple) else s
    counters = db.get_admin_counters(sid(sess_admin), path=path)
    assert counters["users"] == 2 and counters["pending"] == 0 and counters["approved"] == 3
    with pytest.raises(PermissionError):
        db.get_admin_counters(sid(sess_user), path=path)
    with pytest.raises(PermissionError):
        db.get_admin_counters(None, path=path)


def test_migration_v6_from_v5_keeps_favorites(tmp_path):
    target = tmp_path / "live.db"
    db.init_db(target)
    ok, _, _ = db.register_user("keeper", PASSWORD, PASSWORD, path=target)
    uid = sqlite3.connect(target).execute("SELECT id FROM users").fetchone()[0]
    m = db.get_materials("Информатика", 1, path=target)[0]
    db.add_favorite(uid, m["id"], path=target)
    with sqlite3.connect(target) as c:
        c.execute("DROP TABLE exam_settings")
        c.execute("ALTER TABLE favorites DROP COLUMN note")
        c.execute("PRAGMA user_version = 5")
    db.init_db(target)
    assert len(list((tmp_path / "backups").glob(f"live-before-v{db.SCHEMA_VERSION}-*.db"))) == 1
    with sqlite3.connect(target) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 1
    assert db.get_favorites(uid, target)[0]["note"] == ""
    db.init_db(target)
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_account_deletion_removes_exam(path):
    uid = make_user(path)
    db.set_exam(uid, iso(5), ["Физика"], path=path)
    ok, _ = db.delete_account(uid, PASSWORD, "127.0.0.1", path=path)[:2]
    assert ok
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT COUNT(*) FROM exam_settings").fetchone()[0] == 0
