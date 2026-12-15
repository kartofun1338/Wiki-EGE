"""Новые предметы и стартовая подборка материалов ЕГЭ-2027."""
import sqlite3
from contextlib import closing
from pathlib import Path

import catalog_2027
import db


def fresh(tmp_path, name="cat.db"):
    path = tmp_path / name
    db.init_db(path)
    return path


def test_subjects_match_fipi_2027():
    assert db.SUBJECTS["Профильная математика"] == 19
    assert db.SUBJECTS["История"] == 22
    assert db.SUBJECTS["Химия"] == 34
    assert db.SUBJECTS["Биология"] == 28
    assert db.SUBJECTS["Базовая математика"] == 21
    assert len(db.SUBJECTS) == 12


def test_every_row_is_valid_and_unique():
    seen = set()
    for row in catalog_2027.MATERIALS:
        assert db.validate_material(*row) == [], row
        key = (row[0], row[1], db.normalize_url(row[3]))
        assert key not in seen, row
        seen.add(key)


def test_every_subject_has_official_demo_and_several_materials():
    for subject in db.SUBJECTS:
        rows = [r for r in catalog_2027.MATERIALS if r[0] == subject]
        assert len(rows) >= 3, subject
        assert any("doc.fipi.ru" in r[3] and "2027" in r[3] for r in rows), subject


def test_videos_are_single_clips_and_playlists_are_links():
    for subject, _, title, url, _, kind in catalog_2027.MATERIALS:
        if "playlist?list=" in url:
            assert kind == "ссылка", title
        if "watch?v=" in url:
            assert kind == "видео", title


def test_seed_is_applied_once_and_respects_deletions(tmp_path):
    path = fresh(tmp_path)
    before = sum(db.count_by_subject(path).values())
    added = db.apply_catalog_seed(catalog_2027.SEED_NAME, catalog_2027.MATERIALS, path)
    assert added == len(catalog_2027.MATERIALS)
    counts = db.count_by_subject(path)
    assert set(counts) == set(db.SUBJECTS)
    assert sum(counts.values()) == before + added

    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM materials WHERE subject = 'Химия'")
    assert db.apply_catalog_seed(catalog_2027.SEED_NAME, catalog_2027.MATERIALS, path) == 0
    assert "Химия" not in db.count_by_subject(path)


def test_seed_makes_backup_of_existing_database(tmp_path):
    path = fresh(tmp_path, "live.db")
    db.apply_catalog_seed(catalog_2027.SEED_NAME, catalog_2027.MATERIALS, path)
    backups = list((tmp_path / "backups").glob("live-before-seed-*.db"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as copy:
        assert copy.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 3


def test_seeded_materials_are_found_by_global_search(tmp_path):
    path = fresh(tmp_path)
    db.apply_catalog_seed(catalog_2027.SEED_NAME, catalog_2027.MATERIALS, path)
    rows, total = db.search_materials("ОВР", path=path)
    assert total >= 2 and all(r["subject"] == "Химия" for r in rows)


def test_bad_row_is_rejected_before_writing(tmp_path):
    path = fresh(tmp_path)
    bad = [("Химия", 35, "Нет такого задания", "https://example.test/x", "", "статья")]
    try:
        db.apply_catalog_seed("broken", bad, path)
    except ValueError:
        pass
    else:
        raise AssertionError("строка с номером 35 по химии должна отклоняться")
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_seeds").fetchone()[0] == 0


def test_ensure_default_catalog_can_be_disabled(tmp_path, monkeypatch):
    path = fresh(tmp_path)
    monkeypatch.setenv("WIKIEGE_SKIP_CATALOG_SEED", "1")
    assert db.ensure_default_catalog(path) == 0
    monkeypatch.delenv("WIKIEGE_SKIP_CATALOG_SEED")
    assert db.ensure_default_catalog(path) == len(catalog_2027.MATERIALS)
    assert db.ensure_default_catalog(path) == 0


def test_migration_v7_to_v8_keeps_data(tmp_path):
    path = fresh(tmp_path, "old.db")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE catalog_seeds")
        conn.execute("PRAGMA user_version = 7")
    db.init_db(path)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 8
        assert conn.execute("SELECT COUNT(*) FROM catalog_seeds").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 3
    assert list(Path(tmp_path, "backups").glob("old-before-v8-*.db"))


def test_no_playlists_only_single_videos():
    assert not [r for r in catalog_2027.MATERIALS if "playlist?list=" in r[3]]
    videos = [r for r in catalog_2027.MATERIALS if "watch?v=" in r[3]]
    assert len(videos) > 300
    assert all(r[5] == "видео" for r in videos)


def test_upgrade_from_v1_replaces_playlists_with_videos(tmp_path, monkeypatch):
    monkeypatch.delenv("WIKIEGE_SKIP_CATALOG_SEED", raising=False)
    path = fresh(tmp_path)
    old = catalog_2027.RETIRED_URLS[0]
    v1 = [("Информатика", 1, "Плейлист ЕГЭ информатика 2027", old, "", "ссылка")]
    db.apply_catalog_seed("catalog-ege-2027-v1", v1, path)
    # ссылку на тот же плейлист добавил ученик — её трогать нельзя
    db.register_user("pupil01", "StrongPass123!", "StrongPass123!", path=path)
    with closing(sqlite3.connect(path)) as conn, conn:
        user = conn.execute("SELECT id FROM users WHERE login = 'pupil01'").fetchone()[0]
        conn.execute(
            "INSERT INTO materials (subject, task_no, title, url, description, kind, added_at, status, user_id) "
            "VALUES ('Физика', 1, 'Мой плейлист', ?, '', 'ссылка', '2026-12-08 12:00', 'approved', ?)",
            (db.normalize_url(old), user))

    added = db.ensure_default_catalog(path)
    assert added == len(catalog_2027.MATERIALS)
    with closing(sqlite3.connect(path)) as conn:
        left = conn.execute("SELECT subject, user_id FROM materials WHERE url = ?",
                            (db.normalize_url(old),)).fetchall()
    assert left == [("Физика", user)]
