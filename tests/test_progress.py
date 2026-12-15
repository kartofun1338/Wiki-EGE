"""Этап 3: прогресс по заданиям, «Изучил», статистика, миграция v5 с копией."""
import sqlite3
from pathlib import Path

import pytest

import db
from tests.test_cabinet import (  # noqa: F401  (фикстуры и хелперы)
    path, make_client, make_user, http_login, post, first_material, PASSWORD,
)


def login(path, make_client, name="pupil"):
    user_id = make_user(path, name)
    client = make_client()
    assert http_login(client, name).status_code == 303
    return client, user_id


def test_task_status_cycle_and_validation(path):
    uid = make_user(path)
    assert db.set_task_status(uid, "Информатика", 3, "learning", path=path)[0]
    assert db.get_task_statuses(uid, path)[("Информатика", 3)] == "learning"
    assert db.set_task_status(uid, "Информатика", 3, "mastered", path=path)[0]
    assert db.get_task_statuses(uid, path)[("Информатика", 3)] == "mastered"
    assert db.set_task_status(uid, "Информатика", 3, "none", path=path)[0]
    assert db.get_task_statuses(uid, path) == {}
    for subject, number, status in [
        ("Астрономия", 1, "learning"), ("Информатика", 0, "learning"),
        ("Информатика", 28, "learning"), ("Информатика", "x", "learning"),
        ("Информатика", 1, "hack"), (None, 1, "learning"),
    ]:
        assert not db.set_task_status(uid, subject, number, status, path=path)[0]
    assert db.get_task_statuses(uid, path) == {}


def test_progress_summary_percent(path):
    uid = make_user(path)
    for n in (1, 2):
        db.set_task_status(uid, "Профильная математика", n, "mastered", path=path)
    db.set_task_status(uid, "Профильная математика", 3, "learning", path=path)
    info = db.get_progress_summary(uid, path)["Профильная математика"]
    assert (info["total"], info["mastered"], info["learning"], info["percent"]) == (19, 2, 1, 11)


def test_progress_is_per_user(path):
    a, b = make_user(path, "usera"), make_user(path, "userb")
    db.set_task_status(a, "Физика", 5, "mastered", path=path)
    assert db.get_task_statuses(b, path) == {}


def test_progress_route_guest_csrf_and_bad_input(path, make_client):
    guest = make_client()
    guest.get("/auth/login")
    assert post(guest, "/auth/progress", subject="Физика", task_no="1", status="learning").status_code in (303, 401, 403)
    client, uid = login(path, make_client)
    bare = client.post("/auth/progress", data={"subject": "Физика", "task_no": "1", "status": "learning"})
    assert bare.status_code == 403
    assert db.get_task_statuses(uid, path) == {}
    ok = post(client, "/auth/progress", subject="Физика", task_no="1", status="learning")
    assert ok.status_code == 303
    assert db.get_task_statuses(uid, path) == {("Физика", 1): "learning"}
    bad = post(client, "/auth/progress", subject="Физика", task_no="99", status="learning")
    assert bad.status_code == 400
    # чужой user_id из формы игнорируется
    other = make_user(path, "other")
    post(client, "/auth/progress", subject="Физика", task_no="2", status="mastered", user_id=str(other))
    assert db.get_task_statuses(other, path) == {}
    page = client.get("/auth/profile").text
    assert "Прогресс подготовки" in page and "усвоено 1 из 26" in page


def test_studied_only_published_and_idempotent(path):
    uid = make_user(path)
    m = first_material(path)
    assert db.mark_studied(uid, m["id"], path=path) is True
    assert db.mark_studied(uid, m["id"], path=path) is False
    assert db.get_studied_ids(uid, [m["id"]], path) == {m["id"]}
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO materials(subject,task_no,title,url,description,kind,added_at,status) "
                  "VALUES('Информатика',1,'черновик','https://e.org/p','','статья','2026-01-01','pending')")
        pending_id = c.execute("SELECT id FROM materials WHERE title='черновик'").fetchone()[0]
    assert db.mark_studied(uid, pending_id, path=path) is False
    assert db.mark_studied(uid, 99999, path=path) is False
    assert [r["id"] for r in db.get_studied(uid, path)] == [m["id"]]
    assert db.unmark_studied(uid, m["id"], path=path) is True
    assert db.unmark_studied(uid, m["id"], path=path) is False


def test_task_fully_studied_and_hint_logic(path):
    uid = make_user(path)
    rows = db.get_materials("Информатика", 1, path=path)
    assert not db.task_fully_studied(uid, "Информатика", 1, path)
    for r in rows[:-1]:
        db.mark_studied(uid, r["id"], path=path)
    assert not db.task_fully_studied(uid, "Информатика", 1, path)
    db.mark_studied(uid, rows[-1]["id"], path=path)
    assert db.task_fully_studied(uid, "Информатика", 1, path)
    assert not db.task_fully_studied(uid, "Физика", 1, path)  # нет материалов


def test_studied_remove_route_and_profile_list(path, make_client):
    client, uid = login(path, make_client)
    m = first_material(path)
    db.mark_studied(uid, m["id"], path=path)
    page = client.get("/auth/profile").text
    assert "Изученные материалы" in page and m["title"] in page
    assert client.post("/auth/studied-remove", data={"material_id": str(m["id"])}).status_code == 403
    assert db.get_studied_ids(uid, [m["id"]], path)
    assert post(client, "/auth/studied-remove", material_id=str(m["id"])).status_code == 303
    assert not db.get_studied_ids(uid, [m["id"]], path)
    assert post(client, "/auth/studied-remove", material_id="abc").status_code == 303


def test_studied_is_private_and_cascades(path):
    a, b = make_user(path, "usera"), make_user(path, "userb")
    m = first_material(path)
    db.mark_studied(a, m["id"], path=path)
    assert db.get_studied(b, path) == []
    db.set_task_status(a, "Физика", 1, "learning", path=path)
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("DELETE FROM users WHERE id=?", (a,))
        assert c.execute("SELECT COUNT(*) FROM material_studied").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM task_progress").fetchone()[0] == 0


def test_stats_include_new_counters(path):
    uid = make_user(path)
    m = first_material(path)
    db.mark_studied(uid, m["id"], path=path)
    db.set_task_status(uid, "Физика", 1, "mastered", path=path)
    db.add_favorite(uid, m["id"], path=path)
    db.record_view(uid, m["id"], path=path)
    s = db.get_user_stats(uid, path=path)
    assert (s["studied"], s["tasks_mastered"], s["viewed_materials"], s["favorites"]) == (1, 1, 1, 1)


def test_migration_v5_backup_and_rerun(tmp_path, monkeypatch):
    target = tmp_path / "live.db"
    db.init_db(target)
    uid_ok, _, _ = db.register_user("oldrunner", PASSWORD, PASSWORD, path=target)
    assert uid_ok
    with sqlite3.connect(target) as c:
        c.execute("DROP TABLE task_progress")
        c.execute("DROP TABLE material_studied")
        c.execute("PRAGMA user_version = 4")
    db.init_db(target)
    backups = list((tmp_path / "backups").glob(f"live-before-v{db.SCHEMA_VERSION}-*.db"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 4
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    with sqlite3.connect(target) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    db.init_db(target)  # повторный запуск: без новой копии и без ошибок
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_fresh_database_makes_no_backup(tmp_path):
    db.init_db(tmp_path / "new.db")
    assert not (tmp_path / "backups").exists()
