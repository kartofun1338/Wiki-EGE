"""Тесты не должны трогать рабочую базу wiki_ege.db: подменяем путь до импорта db."""
import os
import tempfile
from pathlib import Path

os.environ["WIKIEGE_DB_PATH"] = str(Path(tempfile.mkdtemp(prefix="wikiege-tests-")) / "default.db")
os.environ.pop("WIKIEGE_HTTPS", None)
# Большая стартовая подборка материалов проверяется отдельным тестом, остальным она мешает.
os.environ["WIKIEGE_SKIP_CATALOG_SEED"] = "1"
