import sqlite3
from types import SimpleNamespace

import pytest

import db


@pytest.fixture
def auth_db(tmp_path):
    path = tmp_path / "auth.db"
    db.init_db(path)
    return path


def test_registration_login_logout_and_password_hash(auth_db):
    ok, message, login = db.register_user(
        "Test_Login", "StrongPass123!", "StrongPass123!", path=auth_db
    )
    assert ok
    duplicate, _, _ = db.register_user(
        "test_login", "StrongPass123!", "StrongPass123!", path=auth_db
    )
    assert not duplicate
    with sqlite3.connect(auth_db) as connection:
        password_hash = connection.execute(
            "SELECT password_hash FROM users WHERE login_normalized = ?",
            (login,),
        ).fetchone()[0]
    assert password_hash.startswith("$argon2")
    assert "StrongPass123!" not in password_hash

    user, message = db.authenticate_login(
        "TEST_LOGIN", "StrongPass123!", "127.0.0.1", path=auth_db
    )
    assert user is not None
    wrong, message = db.authenticate_login(
        "test_login", "WrongPass123!", "127.0.0.1", path=auth_db
    )
    assert wrong is None

    session_id, csrf_token = db.create_session(user["id"], path=auth_db)
    assert db.get_session(session_id, csrf_token, path=auth_db) is not None
    db.revoke_session(session_id, path=auth_db)
    assert db.get_session(session_id, csrf_token, path=auth_db) is None


def test_login_attempt_lockout(auth_db):
    db.register_user("brutetest", "StrongPass123!", "StrongPass123!", path=auth_db)
    for _ in range(db.MAX_LOGIN_ATTEMPTS):
        assert db.authenticate_login(
            "brutetest", "WrongPass123!", "10.0.0.8", path=auth_db
        )[0] is None
    assert not db.login_attempt_allowed("brutetest", "10.0.0.8", path=auth_db)


def test_expiration_revoke_all_and_role_permissions(auth_db):
    db.register_user("ordinary", "StrongPass123!", "StrongPass123!", path=auth_db)
    with sqlite3.connect(auth_db) as connection:
        user_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'ordinary'"
        ).fetchone()[0]
    session_id, csrf_token = db.create_session(user_id, path=auth_db)
    identity = db.get_session(session_id, csrf_token, path=auth_db)
    assert identity["role"] == "user"
    with pytest.raises(PermissionError):
        db.require_admin(session_id, path=auth_db, csrf_token=csrf_token)
    with pytest.raises(PermissionError):
        db.approve(1, path=auth_db, session_id=session_id, csrf_token=csrf_token)
    with pytest.raises(PermissionError):
        db.add_material(
            "Информатика", 1, "Guest", "https://example.test/guest",
            "", "статья", path=auth_db
        )

    second_id, second_csrf = db.create_session(user_id, path=auth_db)
    # вход с другого устройства не выбивает первую сессию
    assert db.get_session(session_id, csrf_token, path=auth_db) is not None
    assert db.get_session(second_id, second_csrf, path=auth_db) is not None
    db.revoke_all_sessions(user_id, path=auth_db)
    assert db.get_session(second_id, second_csrf, path=auth_db) is None

    expired_id, expired_csrf = db.create_session(user_id, path=auth_db)
    with sqlite3.connect(auth_db) as connection:
        connection.execute(
            "UPDATE user_sessions SET expires_at = '2000-01-01T00:00:00' "
            "WHERE session_hash = ?",
            (db._hash_secret(expired_id),),
        )
        connection.commit()
    assert db.get_session(expired_id, expired_csrf, path=auth_db) is None


def test_migration_preserves_materials_and_is_idempotent(tmp_path):
    path = tmp_path / "migration.db"
    db.init_db(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE materials SET likes = 42, reports = 2 "
            "WHERE id = (SELECT id FROM materials LIMIT 1)"
        )
        connection.commit()
        before = connection.execute(
            "SELECT id, subject, task_no, title, url, description, kind, added_at, status, likes, reports "
            "FROM materials ORDER BY id"
        ).fetchall()
    db.init_db(path)
    db.init_db(path)
    with sqlite3.connect(path) as connection:
        after = connection.execute(
            "SELECT id, subject, task_no, title, url, description, kind, added_at, status, likes, reports "
            "FROM materials ORDER BY id"
        ).fetchall()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert before == after
    assert version == db.SCHEMA_VERSION
    assert {"users", "user_sessions", "login_attempts"} <= tables


def test_csrf_double_submit_rejects_mismatch():
    import server
    request = SimpleNamespace(cookies={"wiki_ege_csrf": "cookie-token"})
    assert not server._csrf_valid(request, {"_csrf": "different"})
    assert server._csrf_valid(request, {"_csrf": "cookie-token"})


def test_profile_lists_only_owned_sessions_and_revokes_by_owner(auth_db):
    db.register_user("profile_owner", "StrongPass123!", "StrongPass123!", path=auth_db)
    db.register_user("profile_other", "StrongPass123!", "StrongPass123!", path=auth_db)
    with sqlite3.connect(auth_db) as connection:
        owner_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'profile_owner'"
        ).fetchone()[0]
        other_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'profile_other'"
        ).fetchone()[0]

    owner_session, owner_csrf = db.create_session(owner_id, path=auth_db)
    other_session, other_csrf = db.create_session(other_id, path=auth_db)
    owner_identity = db.get_session(owner_session, owner_csrf, path=auth_db)
    other_identity = db.get_session(other_session, other_csrf, path=auth_db)

    owner, owner_sessions = db.get_profile(owner_id, path=auth_db)
    other, other_sessions = db.get_profile(other_id, path=auth_db)
    assert owner["login"] == "profile_owner"
    assert other["login"] == "profile_other"
    assert all(session["id"] in {row["id"] for row in owner_sessions} for session in owner_sessions)

    foreign_row = other_sessions[0]["id"]
    assert not db.revoke_session_row(foreign_row, owner_id, path=auth_db)
    assert db.get_session(other_session, other_csrf, path=auth_db) is not None

    assert db.revoke_session_row(
        owner_sessions[0]["id"], owner_id, path=auth_db
    )
    assert db.get_session(owner_session, owner_csrf, path=auth_db) is None
