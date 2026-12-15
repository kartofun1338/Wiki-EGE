"""Правила добавления материалов на сайте."""
import pytest

import db

GOOD_TITLE = "Задание 5: все типы за 20 минут"
GOOD_DESC = "Короткий разбор всех типов задания 5, удобно повторить перед пробником; теории мало."


@pytest.fixture
def session(tmp_path):
    path = tmp_path / "rules.db"
    db.init_db(path)
    ok, _, normalized = db.register_user("rules01", "StrongPass123!", "StrongPass123!", path=path)
    assert ok
    user, _ = db.authenticate_login("rules01", "StrongPass123!", path=path)
    session_id, csrf = db.create_session(user["id"], path=path)
    return path, session_id, csrf


def submit(session, title=GOOD_TITLE, url="https://example.test/zadanie-5", desc=GOOD_DESC,
           accepted=True, collection=False, task=5):
    path, sid, csrf = session
    return db.add_material("Информатика", task, title, url, desc, "видео", path=path,
                           session_id=sid, csrf_token=csrf, rules_accepted=accepted,
                           is_collection=collection)


def test_good_material_is_accepted(session):
    ok, message = submit(session)
    assert ok, message


@pytest.mark.parametrize("kwargs, part", [
    ({"desc": ""}, "описание"),
    ({"desc": "норм видео"}, "описание"),
    ({"title": "смотри"}, "короткое"),
    ({"title": "https://example.test/x"}, "словами"),
    ({"title": "ЛУЧШИЙ РАЗБОР ЗАДАНИЯ ПЯТЬ"}, "капса"),
    ({"url": "https://example.test/"}, "главную"),
    ({"accepted": False}, "правилам"),
])
def test_rule_violations_are_explained(session, kwargs, part):
    ok, message = submit(session, **kwargs)
    assert not ok
    assert part in message.lower()


def test_collection_may_link_to_site_but_must_list_tasks(session):
    ok, message = submit(session, url="https://example.test/", collection=True,
                         title="Сборник задач по информатике с ответами",
                         desc="Большая подборка задач с ответами и решениями, без видео.")
    assert not ok and "какие задания" in message
    ok, message = submit(session, url="https://example.test/", collection=True, task=1,
                         title="Сборник задач по информатике с ответами",
                         desc="Задания 1–27, по 30 задач на номер, с ответами; видео нет.")
    assert ok, message


def test_service_calls_skip_site_rules(session):
    path, sid, csrf = session
    ok, _ = db.add_material("Физика", 2, "Т", "https://example.test/", "", "статья",
                            path=path, session_id=sid, csrf_token=csrf)
    assert ok


def test_rules_text_is_complete():
    names = [name for name, _ in db.RULES]
    assert "Описание обязательно" in names
    assert any("Сборник" in name for name in names)
    assert "не пропустит" in db.RULES_MODERATION
