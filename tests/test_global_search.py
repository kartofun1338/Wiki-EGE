"""Общий поиск по всему каталогу: db.search_materials и интерфейс."""
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest
from pathlib import Path

import db
from tests.test_search import path, run_app  # noqa: F401  (данные и запуск приложения)


def found(path, query, **kw):
    rows, total = db.search_materials(query, path=path, **kw)
    return [r["title"] for r in rows], total


def test_search_spans_all_subjects_and_tasks(path):
    titles, total = found(path, "разбор")
    assert total == 3
    assert set(titles) == {"Разбор задания про ФИПИ", "Разбор другого задания", "Разбор по физике"}


def test_cyrillic_case_and_description(path):
    assert found(path, "РАЗБОР ПО ФИЗИКЕ")[0] == ["Разбор по физике"]  # заглавные кириллические буквы
    assert "Видеоурок по Python" in found(path, "ЦИКЛ")[0]           # описание, регистр
    assert "Разбор по физике" in found(path, "рАзБоР")[0]            # название, регистр
    assert found(path, "разбор физик")[0] == ["Разбор по физике"]    # слова не подряд, подстроки


def test_subject_and_kind_narrowing(path):
    assert found(path, "разбор", subject="Физика")[0] == ["Разбор по физике"]
    assert found(path, "разбор", subject="Информатика")[1] == 2
    assert found(path, "разбор", kind="Видео")[0] == []
    assert found(path, "python", kind="Видео")[0] == ["Видеоурок по Python"]
    assert found(path, "разбор", subject="Химия") == ([], 0)


def test_empty_query_and_unapproved_are_not_found(path):
    assert found(path, "") == ([], 0) and found(path, "   ") == ([], 0) and found(path, None) == ([], 0)
    assert found(path, "скрытый") == ([], 0)  # pending
    with sqlite3.connect(path) as c:
        c.execute("UPDATE materials SET status='rejected' WHERE title='Разбор по физике'")
    assert "Разбор по физике" not in found(path, "физике")[0]


@pytest.mark.parametrize("query,expected", [
    ("100%", ["100% готов_к экзамену"]), ("%", ["100% готов_к экзамену"]),
    ("_", ["100% готов_к экзамену"]), ("готов_к", ["100% готов_к экзамену"]),
    ("готовxк", []), ("'", []), ('" OR 1=1 --', []), ("'; DROP TABLE materials; --", []), ("\\", []),
])
def test_special_characters_are_literal(path, query, expected):
    assert found(path, query)[0] == expected
    assert db.search_materials("разбор", path=path)[1] == 3  # таблица цела


def test_sorting_by_likes_and_date(path):
    with sqlite3.connect(path) as c:
        c.execute("UPDATE materials SET likes = 7 WHERE title = 'Разбор по физике'")
        c.execute("UPDATE materials SET added_at = '2026-02-01 10:00' WHERE title = 'Разбор другого задания'")
    assert found(path, "разбор", order="likes")[0][0] == "Разбор по физике"
    assert found(path, "разбор", order="date")[0][0] == "Разбор другого задания"


def test_limit_offset_total_and_clamping(path):
    with sqlite3.connect(path) as c:
        c.executemany(
            "INSERT INTO materials(subject,task_no,title,url,description,kind,added_at,status,likes) "
            "VALUES('Физика',1,?,?,'', 'статья','2026-01-01 10:00','approved',0)",
            [(f"Массовый {i}", f"https://example.test/m{i}") for i in range(30)],
        )
    rows, total = db.search_materials("массовый", limit=12, path=path)
    assert (len(rows), total) == (12, 30)
    rows2, _ = db.search_materials("массовый", limit=12, offset=24, path=path)
    assert len(rows2) == 6
    assert len(db.search_materials("массовый", limit=10_000, path=path)[0]) == 30  # потолок 100 > 30
    assert len(db.search_materials("массовый", limit=0, path=path)[0]) == 1        # минимум 1
    assert db.search_materials("массовый", limit="x", path=path) == ([], 0)


def test_query_length_and_word_limits(path):
    long_word = "а" * 500
    assert found(path, long_word) == ([], 0)  # обрезается до SEARCH_MAX_LENGTH, ничего не ломается
    many = " ".join(["разбор"] * 50)
    assert found(path, many)[1] == 3  # учитываются только первые SEARCH_MAX_WORDS слов


def test_index_exists_and_migration_v7_makes_backup(tmp_path):
    target = tmp_path / "live.db"
    db.init_db(target)
    with sqlite3.connect(target) as c:
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name='idx_materials_search'").fetchone()
        c.execute("DROP INDEX idx_materials_search")
        c.execute("PRAGMA user_version = 6")
    db.init_db(target)
    assert len(list((tmp_path / "backups").glob(f"live-before-v{db.SCHEMA_VERSION}-*.db"))) == 1
    with sqlite3.connect(target) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name='idx_materials_search'").fetchone()
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    db.init_db(target)
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


# ---------- интерфейс ----------
def like_keys(app):
    return [b.key for b in app.button if b.key.startswith("like_")]


def test_ui_results_show_place_and_filters_work(path):
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("разбор").run()
    assert not app.exception and len(like_keys(app)) == 3
    html = " ".join(m.value for m in app.markdown)
    assert "Информатика · задание 5" in html and "Физика · задание 5" in html and "Информатика · задание 6" in html
    assert len([b for b in app.button if b.key.startswith("goto_")]) == 3
    app.pills(key="search_subject").set_value("Физика").run()
    assert len(like_keys(app)) == 1
    app.pills(key="search_subject").set_value("Все предметы").run()
    app.text_input(key="catalog_search").set_value("python").run()
    assert len(like_keys(app)) == 1


def test_ui_show_more_and_empty_message(path):
    with sqlite3.connect(path) as c:
        c.executemany(
            "INSERT INTO materials(subject,task_no,title,url,description,kind,added_at,status,likes) "
            "VALUES('Физика',2,?,?,'', 'статья','2026-01-01 10:00','approved',0)",
            [(f"Массовый {i}", f"https://example.test/m{i}") for i in range(30)],
        )
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("массовый").run()
    assert len(like_keys(app)) == db.SEARCH_PAGE_SIZE  # не сотни карточек сразу
    app.button(key="search_more").click().run()
    assert len(like_keys(app)) == 2 * db.SEARCH_PAGE_SIZE
    app.text_input(key="catalog_search").set_value("nothing-here").run()
    assert any("ничего не найдено" in i.value for i in app.info)


def test_ui_goto_task_resets_search_and_opens_task(path):
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("физике").run()
    goto = next(b for b in app.button if b.key.startswith("goto_"))
    goto.click().run()
    assert not app.exception
    assert app.session_state["subject"] == "Физика"
    assert app.session_state["catalog_search"] == ""
    assert app.pills(key="task_Физика").value == 5
    assert any("Задание 5 · Физика" in m.value for m in app.markdown)


def test_ui_show_more_goes_past_page_cap(path):
    """Ревью: выдача упиралась в SEARCH_MAX_PAGE_SIZE (100), а «Показать ещё» оставалась."""
    n = db.SEARCH_MAX_PAGE_SIZE + 10
    with sqlite3.connect(path) as c:
        c.executemany(
            "INSERT INTO materials(subject,task_no,title,url,description,kind,added_at,status,likes) "
            "VALUES('Физика',2,?,?,'', 'статья','2026-01-01 10:00','approved',0)",
            [(f"Массовый {i}", f"https://example.test/m{i}") for i in range(n)],
        )
    app = run_app(path)
    app.text_input(key="catalog_search").set_value("массовый").run()
    app.session_state["search_limit"] = n - 2  # больше 100, как после нескольких нажатий
    app.run()
    assert not app.exception and len(like_keys(app)) == n - 2
    app.button(key="search_more").click().run()
    assert len(like_keys(app)) == n                       # дошли до конца выдачи
    assert not [b for b in app.button if b.key == "search_more"]  # кнопка исчезла
    assert any(f"Найдено: {n}. Показано: {n}." in m.value for m in app.markdown)
