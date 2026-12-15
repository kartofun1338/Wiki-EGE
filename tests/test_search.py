"""Этап 1: поиск по каталогу и устойчивость /go."""
import sqlite3
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.testclient import TestClient

import db
import server


@pytest.fixture
def path(tmp_path, monkeypatch):
    database = tmp_path / "search.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database))
    monkeypatch.setattr(db, "DB_PATH", database)
    db.init_db(database)
    rows = [
        ("Информатика", 5, "Разбор задания про ФИПИ", "https://example.test/a", "Подробный РАЗБОР", "статья", "approved", 3),
        ("Информатика", 5, "Видеоурок по Python", "https://example.test/b", "Цикл и условия", "видео", "approved", 9),
        ("Информатика", 5, "100% готов_к экзамену", "https://example.test/c", "Спецсимволы", "ссылка", "approved", 1),
        ("Информатика", 5, "Скрытый разбор", "https://example.test/d", "", "статья", "pending", 0),
        ("Информатика", 6, "Разбор другого задания", "https://example.test/e", "", "статья", "approved", 0),
        ("Физика", 5, "Разбор по физике", "https://example.test/f", "", "статья", "approved", 0),
    ]
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO materials(subject, task_no, title, url, description, kind, added_at, status, likes) "
            "VALUES (?, ?, ?, ?, ?, ?, '2026-01-01 10:00', ?, ?)",
            [(s, t, ti, u, d, k, st_, lk) for s, t, ti, u, d, k, st_, lk in rows],
        )
    return database


def titles(path, query, kind="all", task=5, subject="Информатика", order="likes"):
    return [r["title"] for r in db.get_materials(subject, task, order, kind, path=path, search=query)]


def test_search_is_case_insensitive_for_cyrillic_in_title_and_description(path):
    assert titles(path, "фипи") == ["Разбор задания про ФИПИ"]
    assert titles(path, "ФИПИ") == ["Разбор задания про ФИПИ"]
    assert titles(path, "разбор") == ["Разбор задания про ФИПИ"]  # в названии и описании; черновик скрыт
    assert titles(path, "ЦИКЛ") == ["Видеоурок по Python"]  # только в описании


def test_search_requires_all_words_and_keeps_filters(path):
    assert titles(path, "разбор фипи") == ["Разбор задания про ФИПИ"]
    assert titles(path, "разбор python") == []
    assert titles(path, "python", kind="Видео") == ["Видеоурок по Python"]
    assert titles(path, "python", kind="Статьи") == []
    assert titles(path, "разбор", task=6) == ["Разбор другого задания"]
    assert titles(path, "разбор", subject="Физика") == ["Разбор по физике"]


def test_search_keeps_sorting(path):
    assert titles(path, "о", order="likes")[0] == "Видеоурок по Python"  # больше лайков
    assert titles(path, "о", order="date") != []


def test_search_ignores_pending_and_rejected(path):
    assert titles(path, "скрытый") == []


@pytest.mark.parametrize("query,expected", [
    ("100%", ["100% готов_к экзамену"]),
    ("%", ["100% готов_к экзамену"]),
    ("_", ["100% готов_к экзамену"]),
    ("готов_к", ["100% готов_к экзамену"]),
    ("готовxк", []),
    ("\\", []),
    ("'", []),
    ('" OR 1=1 --', []),
    ("'; DROP TABLE materials; --", []),
    ("%%%%", []),
])
def test_search_treats_special_characters_literally(path, query, expected):
    assert titles(path, query) == expected
    with sqlite3.connect(path) as connection:  # таблица жива
        assert connection.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 9  # 3 стартовых + 6 тестовых


@pytest.mark.parametrize("query", [None, "", "   ", 123, ["a"]])
def test_empty_or_invalid_query_returns_everything(path, query):
    assert len(titles(path, query)) == 3


def test_query_is_limited(path):
    assert len(db.search_words("слово " * 50)) == db.SEARCH_MAX_WORDS
    assert len(db.search_words("я" * 500)[0]) == db.SEARCH_MAX_LENGTH


def run_app(path):
    st.cache_resource.clear()
    return AppTest.from_file(str(Path(db.__file__).with_name("app.py"))).run()


def test_catalog_search_box_is_global_and_shows_empty_message(path):
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("фипи").run()
    assert not app.exception
    # поиск идёт по всем заданиям: два стартовых материала задания 1 и «Разбор задания про ФИПИ»
    assert len([b for b in app.button if b.key.startswith("like_")]) == 3
    app.text_input(key="catalog_search").set_value("несуществующее").run()
    assert any("ничего не найдено" in i.value and "несуществующее" in i.value for i in app.info)
    assert not [b for b in app.button if b.key.startswith("like_")]


def test_search_query_is_not_rendered_as_markup(path):
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("<script>alert(1)</script> **x**").run()
    assert not app.exception
    message = next(i.value for i in app.info if "ничего не найдено" in i.value)
    assert "<script>" not in message and "\\<script\\>" in message


def test_go_still_redirects_when_history_write_fails(path, monkeypatch):
    db.register_user("tester", "StrongPass123!", "StrongPass123!", path=path)
    client = TestClient(
        Starlette(routes=server.ROUTES, middleware=[Middleware(server.SecurityHeadersMiddleware)]),
        follow_redirects=False,
    )
    client.get("/auth/login")
    client.post("/auth/login", data={"_csrf": client.cookies.get("wiki_ege_csrf"),
                                     "login": "tester", "password": "StrongPass123!"})

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "record_view", broken)
    material = db.get_materials("Информатика", 5, path=path)[0]
    response = client.get(f"/go/{material['id']}")
    assert response.status_code == 302 and response.headers["location"] == material["url"]
