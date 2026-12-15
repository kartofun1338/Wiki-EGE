"""Правки по итогам аудита: общий лимит входа по IP, ротация бэкапов, requirements."""
import sqlite3
from pathlib import Path

import db
from tests.test_cabinet import path, make_user, PASSWORD  # noqa: F401


def test_ip_wide_login_limit_blocks_login_spraying(path, monkeypatch):
    make_user(path, "target")
    monkeypatch.setattr(db, "MAX_LOGIN_FAILURES_PER_IP", 6)
    for i in range(6):  # разные логины с одного адреса — пер-логин лимит не срабатывает
        db.record_login_attempt(f"guess{i}", "203.0.113.7", False, path=path)
    assert not db.login_attempt_allowed("target", "203.0.113.7", path=path)
    assert db.login_attempt_allowed("target", "198.51.100.9", path=path)  # другой адрес не задет


def test_successful_logins_do_not_count_toward_ip_limit(path, monkeypatch):
    monkeypatch.setattr(db, "MAX_LOGIN_FAILURES_PER_IP", 3)
    for _ in range(10):
        db.record_login_attempt("fine", "203.0.113.8", True, path=path)
    assert db.login_attempt_allowed("fine", "203.0.113.8", path=path)


def test_old_backups_are_rotated(tmp_path, monkeypatch):
    target = tmp_path / "live.db"
    db.init_db(target)
    backups = tmp_path / "backups"
    backups.mkdir()
    for n in range(8):
        (backups / f"live-before-v{n}-2020010{n}-000000.db").write_bytes(b"x")
    (backups / "other-before-v1-20200101-000000.db").write_bytes(b"x")
    with sqlite3.connect(target) as c:
        c.execute("PRAGMA user_version = 4")
    db.init_db(target)
    kept = sorted(p.name for p in backups.glob("live-before-*.db"))
    assert len(kept) == db.BACKUPS_TO_KEEP
    assert any(f"v{db.SCHEMA_VERSION}-" in name for name in kept)  # свежая копия сохранена
    assert (backups / "other-before-v1-20200101-000000.db").exists()  # чужие файлы не трогаем


def test_requirements_split():
    root = Path(__file__).resolve().parent.parent
    runtime = (root / "requirements.txt").read_text(encoding="utf-8")
    dev = (root / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest" not in runtime and "httpx" not in runtime
    assert "-r requirements.txt" in dev and "pytest" in dev and "httpx" in dev
