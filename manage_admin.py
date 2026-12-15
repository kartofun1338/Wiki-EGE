"""Create the first administrator without exposing admin registration."""
import argparse
import getpass
import os

import db


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    parser.add_argument("--password-env", default="WIKIEGE_BOOTSTRAP_ADMIN_PASSWORD")
    parser.add_argument(
        "--reset-password", action="store_true",
        help="задать существующему пользователю новый пароль и завершить его сессии",
    )
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    if not password:
        password = getpass.getpass("Пароль администратора: ")
    errors = db.validate_registration(args.login, password, password)
    if errors:
        raise SystemExit(" ".join(errors))
    normalized = db.normalize_login(args.login)
    db.init_db()
    import sqlite3
    from contextlib import closing
    with closing(db._connect()) as conn, conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE login_normalized = ?",
            (normalized,),
        ).fetchone()
        if existing and args.reset_password:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (db._password_hasher.hash(password), existing["id"]),
            )
            conn.execute(
                "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (db._now_iso(), existing["id"]),
            )
            print("Password reset; all sessions revoked.")
            return
        if args.reset_password:
            raise SystemExit("User not found.")
        if existing:
            conn.execute(
                "UPDATE users SET role = 'admin' WHERE id = ?",
                (existing["id"],),
            )
            print("Existing user promoted to admin.")
            return
        conn.execute(
            "INSERT INTO users(login, login_normalized, password_hash, role, created_at) "
            "VALUES (?, ?, ?, 'admin', ?)",
            (args.login.strip(), normalized, db._password_hasher.hash(password), db._now_iso()),
        )
    print("Administrator created.")


if __name__ == "__main__":
    main()
