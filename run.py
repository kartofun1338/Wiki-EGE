"""Полный запуск «Вики-ЕГЭ» одной командой.

Что делает:
1. создаёт виртуальное окружение .venv рядом с проектом (один раз);
2. ставит зависимости из requirements.txt (повторно — только если файл изменился);
3. создаёт или обновляет базу (с копией в backups/) и загружает подборку материалов;
4. если администратора ещё нет — предлагает создать его;
5. запускает сайт и открывает его в браузере.

Запуск: двойной клик по start.bat (Windows) или ./start.sh (macOS/Linux),
либо вручную: python run.py [--port 8765] [--no-browser] [--no-admin]
Остановить сайт: Ctrl+C в окне консоли.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import threading
import time
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
MARKER = VENV / ".requirements.sha256"


def say(text):
    print(f"[Вики-ЕГЭ] {text}", flush=True)


def venv_python():
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def inside_venv():
    return Path(sys.prefix).resolve() == VENV.resolve()


def ensure_venv():
    """Создаёт .venv и ставит зависимости, затем перезапускает скрипт уже из .venv."""
    if sys.version_info < (3, 10):
        sys.exit("Нужен Python 3.10 или новее. Скачайте его с https://www.python.org/downloads/")
    if not venv_python().exists():
        say("Создаю виртуальное окружение .venv (один раз)...")
        venv.EnvBuilder(with_pip=True).create(VENV)
    wanted = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not MARKER.exists() or MARKER.read_text().strip() != wanted:
        say("Устанавливаю зависимости (нужен интернет, 1–3 минуты)...")
        py = str(venv_python())
        subprocess.check_call([py, "-m", "pip", "install", "--upgrade", "pip", "-q"])
        subprocess.check_call([py, "-m", "pip", "install", "-r", str(REQUIREMENTS), "-q"])
        MARKER.write_text(wanted)
    if not inside_venv():
        result = subprocess.call([str(venv_python()), str(ROOT / "run.py"), *sys.argv[1:], "--in-venv"])
        sys.exit(result)


def prepare_database():
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import db
    say(f"База данных: {db.DB_PATH}")
    db.init_db()
    added = db.ensure_default_catalog()
    if added:
        import style
        say(f"Загружена стартовая подборка: {added} "
            f"{style.plural(added, 'материал', 'материала', 'материалов')}.")
    return db


def has_admin(db):
    from contextlib import closing
    with closing(db._connect()) as conn:
        return conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone() is not None


def offer_admin(db):
    if has_admin(db) or not sys.stdin.isatty():
        return
    say("Администратора пока нет. Он нужен, чтобы проверять новые материалы и жалобы.")
    login = input("Логин администратора (Enter — пропустить): ").strip()
    if not login:
        say("Пропускаю. Создать позже: python manage_admin.py <логин>")
        return
    subprocess.call([sys.executable, str(ROOT / "manage_admin.py"), login], cwd=ROOT)


def open_browser_later(url):
    def worker():
        time.sleep(4)
        webbrowser.open(url)
    threading.Thread(target=worker, daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description="Запуск Вики-ЕГЭ")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    parser.add_argument("--no-admin", action="store_true", help="не предлагать создать администратора")
    parser.add_argument("--in-venv", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    ensure_venv()
    db = prepare_database()
    if not args.no_admin:
        offer_admin(db)

    url = f"http://{args.host}:{args.port}/"
    say(f"Сайт запускается: {url}")
    say("Остановить: Ctrl+C в этом окне.")
    if not args.no_browser:
        open_browser_later(url)
    import uvicorn
    uvicorn.run("server:streamlit_app", host=args.host, port=args.port, app_dir=str(ROOT))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("Сайт остановлен.")
    except subprocess.CalledProcessError:
        sys.exit("Не удалось установить зависимости. Проверьте интернет и запустите снова.")
