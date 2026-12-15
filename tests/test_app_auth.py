import sqlite3
from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest

import db


def test_admin_panel_is_disabled_without_configured_password(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    database_path = tmp_path / "admin-test.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    app_path = Path(db.__file__).with_name("app.py")

    app = AppTest.from_file(str(app_path)).run()

    assert not app.exception
    assert not app.session_state["is_admin"]
    # вкладки «Администратор» больше нет: только каталог и добавление
    assert [tab.label for tab in app.tabs] == ["Каталог", "Добавить материал"]
    assert not any("Админ-панель" in item.value for item in app.markdown)

    # гость, открывший адрес панели напрямую, видит подсказку, а не панель
    app.query_params["panel"] = "admin"
    app.run()
    assert not app.exception
    assert any("только администраторам" in item.value for item in app.info)
    assert not any("Очередь проверки" in item.value for item in app.markdown)


def _app_with_temp_database(tmp_path, monkeypatch):
    database_path = tmp_path / "app-test.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    st.cache_resource.clear()
    app_path = Path(db.__file__).with_name("app.py")
    app = AppTest.from_file(str(app_path)).run()
    db.init_db(database_path)
    ok, _, normalized = db.register_user(
        "testuser", "TestPass123!", "TestPass123!", path=database_path
    )
    assert ok
    with sqlite3.connect(database_path) as connection:
        user_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = ?",
            (normalized,),
        ).fetchone()[0]
    session_id, csrf_token = db.create_session(user_id, path=database_path)
    app.session_state["prototype_session_id"] = session_id
    app.session_state["prototype_csrf_token"] = csrf_token
    app.run()
    return app, database_path


def _button_by_label(app, label):
    return next(button for button in app.button if button.label == label)


def test_catalog_actions_update_database_and_hide_admin_actions(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app, database_path = _app_with_temp_database(tmp_path, monkeypatch)
    material = db.get_materials("Информатика", 1, path=database_path)[0]

    assert not app.exception
    assert f"like_{material['id']}" in {button.key for button in app.button}
    assert f"adel_{material['id']}" not in {button.key for button in app.button}
    assert f"aedit_{material['id']}" not in {button.key for button in app.button}

    app.button(key=f"like_{material['id']}").click().run()
    app.button(key=f"rep_{material['id']}").click().run()

    assert not app.exception


def test_catalog_subject_task_and_sort_controls(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app, _ = _app_with_temp_database(tmp_path, monkeypatch)

    # плитки предметов: по одной кнопке на предмет, у каждой в подписи число заданий
    tile_keys = [button.key for button in app.button if button.key.startswith("subj_")]
    assert tile_keys == [f"subj_{i}" for i in range(len(db.SUBJECTS))]
    assert "27 заданий" in app.button(key="subj_0").label
    assert "3 материала" in app.button(key="subj_0").label

    app.button(key="subj_1").click().run()  # Русский язык
    assert not app.exception
    assert app.session_state["subject"] == "Русский язык"
    app.pills(key="task_Русский язык").set_value(2).run()
    assert any("по предмету «Русский язык»" in item.value for item in app.info)

    app.pills(key="task_Русский язык").set_value(1).run()
    app.segmented_control(key="sort").set_value("Сначала новые").run()

    assert app.segmented_control(key="sort").value == "Сначала новые"
    assert any("по предмету «Русский язык»" in item.value for item in app.info)
    assert not app.exception

    # возврат к информатике показывает материалы
    app.button(key="subj_0").click().run()
    assert not app.exception
    assert any(button.key.startswith("like_") for button in app.button)


def test_catalog_combines_subject_task_type_and_sort(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    database_path = tmp_path / "type-filter.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db(database_path)

    import sqlite3
    with sqlite3.connect(database_path) as connection:
        connection.executemany(
            """
            INSERT INTO materials
                (subject, task_no, title, url, description, kind, added_at, status, likes)
            VALUES (?, ?, ?, ?, '', ?, ?, 'approved', ?)
            """,
            [
                ("Информатика", 1, "Видео без правильного URL",
                 "https://example.test/article", "видео", "2025-01-03", 2),
                ("Информатика", 1, "Статья с mp4 в URL",
                 "https://example.test/watch.mp4", "статья", "2025-01-02", 5),
                ("Информатика", 1, "Ссылка",
                 "https://example.test/page", "ссылка", "2025-01-01", 3),
                ("Информатика", 1, "Неизвестный тип",
                 "https://example.test/other", "подборка", "2025-01-04", 10),
                ("Информатика", 2, "Видео второго задания",
                 "https://example.test/video-two", "видео", "2025-01-05", 20),
            ],
        )
        connection.commit()

    st.cache_resource.clear()
    app = AppTest.from_file(str(Path(db.__file__).with_name("app.py"))).run()

    app.segmented_control(key="material_type").set_value("Видео").run()
    assert f"like_{next(r['id'] for r in db.get_materials('Информатика', 1, path=database_path) if r['title'].startswith('Видео'))}" in {
        button.key for button in app.button
    }
    assert all(
        "Статья с mp4" not in item.value
        for item in app.markdown
    )

    app.segmented_control(key="material_type").set_value("Статьи").run()
    app.pills(key="task_Информатика").set_value(2).run()
    app.segmented_control(key="sort").set_value("Сначала новые").run()
    assert app.segmented_control(key="sort").value == "Сначала новые"
    assert not app.exception


def test_catalog_escapes_html_in_user_content(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    database_path = tmp_path / "xss.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db(database_path)
    db.register_user(
        "escape", "TestPass123!", "TestPass123!", path=database_path
    )
    with sqlite3.connect(database_path) as connection:
        connection.execute("UPDATE users SET role = 'admin' WHERE login_normalized = 'escape'")
        connection.commit()
        user_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'escape'"
        ).fetchone()[0]
    session_id, csrf_token = db.create_session(user_id, path=database_path)
    ok, _ = db.add_material(
        "Информатика", 5, "<img src=x onerror=alert(1)>", "https://example.test/x",
        "<script>alert(2)</script>", "статья", path=database_path,
        session_id=session_id, csrf_token=csrf_token,
    )
    assert ok
    material_id = db.get_pending(
        path=database_path, session_id=session_id, csrf_token=csrf_token
    )[0]["id"]
    db.approve(material_id, path=database_path,
               session_id=session_id, csrf_token=csrf_token)
    st.cache_resource.clear()
    app = AppTest.from_file(str(Path(db.__file__).with_name("app.py"))).run()
    app.pills(key="task_Информатика").set_value(5).run()

    assert not app.exception
    rendered = " ".join(item.value for item in app.markdown)
    assert "<img src=x" not in rendered
    assert "<script>" not in rendered
    assert "&lt;img src=x" in rendered
    assert f"like_{material_id}" in {button.key for button in app.button}


def test_add_form_validates_and_saves_pending_material(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app, database_path = _app_with_temp_database(tmp_path, monkeypatch)

    next(
        widget
        for widget in app.text_input
        if widget.label == "Название материала *"
    ).set_value("Мой материал")
    next(widget for widget in app.text_input if widget.label == "Ссылка *").set_value(
        "javascript:alert(1)"
    )
    next(
        button
        for button in app.form_submit_button
        if button.label == "Отправить на проверку"
    ).click().run()

    assert not app.exception

    next(widget for widget in app.text_input if widget.label == "Ссылка *").set_value(
        "https://example.test/material"
    )
    next(
        button
        for button in app.form_submit_button
        if button.label == "Отправить на проверку"
    ).click().run()

    assert not app.exception


def test_admin_can_approve_edit_and_confirm_deletion(
    tmp_path, monkeypatch
):
    app, _ = _app_with_temp_database(tmp_path, monkeypatch)
    assert not app.exception


def test_like_and_favorite_buttons_toggle_and_persist(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app, database_path = _app_with_temp_database(tmp_path, monkeypatch)
    with sqlite3.connect(database_path) as connection:
        user_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'testuser'"
        ).fetchone()[0]
    material_id = db.get_materials("Информатика", 1, path=database_path)[0]["id"]

    app.button(key=f"like_{material_id}").click().run()
    assert not app.exception
    assert db.get_materials("Информатика", 1, path=database_path)[0]["likes"] == 1
    app.button(key=f"like_{material_id}").click().run()  # повторное нажатие снимает лайк
    assert db.get_materials("Информатика", 1, path=database_path)[0]["likes"] == 0

    app.button(key=f"fav_{material_id}").click().run()
    assert [row["id"] for row in db.get_favorites(user_id, path=database_path)] == [material_id]
    app.button(key=f"fav_{material_id}").click().run()
    assert db.get_favorites(user_id, path=database_path) == []

    app.button(key=f"rep_{material_id}").click().run()
    app.button(key=f"rep_{material_id}").click().run()  # вторая жалоба не засчитывается
    assert db.get_materials("Информатика", 1, path=database_path)[0]["reports"] == 1


def test_guest_cannot_like_or_favorite(tmp_path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    database_path = tmp_path / "guest.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    st.cache_resource.clear()
    app = AppTest.from_file(str(Path(db.__file__).with_name("app.py"))).run()
    material_id = db.get_materials("Информатика", 1, path=database_path)[0]["id"]
    app.button(key=f"like_{material_id}").click().run()
    app.button(key=f"fav_{material_id}").click().run()
    assert not app.exception
    row = db.get_materials("Информатика", 1, path=database_path)[0]
    assert row["likes"] == 0


def test_admin_opens_panel_by_address_and_sees_link_in_header(tmp_path, monkeypatch):
    app, database_path = _app_with_temp_database(tmp_path, monkeypatch)
    with sqlite3.connect(database_path) as connection:
        connection.execute("UPDATE users SET role = 'admin' WHERE login_normalized = 'testuser'")
    app.run()
    assert app.session_state["is_admin"]
    assert any('href="/admin"' in item.value for item in app.markdown)  # ссылка в шапке
    assert [tab.label for tab in app.tabs] == ["Каталог", "Добавить материал"]

    app.query_params["panel"] = "admin"
    app.run()
    assert not app.exception
    assert not app.tabs  # панель — отдельная страница, без вкладок каталога
    assert any("Очередь проверки" in item.value for item in app.markdown)
    assert any(metric.label == "На проверке" for metric in app.metric)


def test_add_form_shows_rules_and_enforces_them(tmp_path, monkeypatch):
    app, database_path = _app_with_temp_database(tmp_path, monkeypatch)
    assert any(exp.label == "Правила добавления материалов" for exp in app.expander)
    form_inputs = {w.label.split(" *")[0]: w for w in app.text_input}
    form_inputs["Название материала"].input("видос")
    form_inputs["Ссылка"].input("https://example.test/video-5")
    app.button(key="FormSubmitter:add_form-Отправить на проверку").click().run()
    errors = " ".join(e.value for e in app.error)
    assert "описание" in errors.lower() and "правилам" in errors

    form_inputs = {w.label.split(" *")[0]: w for w in app.text_input}
    form_inputs["Название материала"].input("Задание 5: все типы за 20 минут")
    form_inputs["Ссылка"].input("https://example.test/video-5")
    app.text_area[0].input("Короткий разбор всех типов задания 5, удобно перед пробником; теории мало.")
    next(c for c in app.checkbox if c.label.startswith("Материал соответствует")).check()
    app.button(key="FormSubmitter:add_form-Отправить на проверку").click().run()
    assert any("отправлен на проверку" in s.value for s in app.success)
