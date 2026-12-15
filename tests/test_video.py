import io
import json
import sqlite3
from pathlib import Path
from urllib.error import URLError

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import db
import video


YOUTUBE_ID = "dQw4w9WgXcQ"


def test_youtube_links_extract_ids_from_supported_formats():
    urls = [
        f"https://youtu.be/{YOUTUBE_ID}?si=share",
        f"https://www.youtube.com/watch?v={YOUTUBE_ID}&list=playlist",
        f"https://youtube.com/embed/{YOUTUBE_ID}",
        f"https://m.youtube.com/shorts/{YOUTUBE_ID}",
        f"https://www.youtube.com/live/{YOUTUBE_ID}",
        f"https://music.youtube.com/v/{YOUTUBE_ID}",
        f"https://www.youtube-nocookie.com/embed/{YOUTUBE_ID}",
    ]

    for url in urls:
        info = video.video_info(url)
        assert info["platform"] == "youtube"
        assert info["video_id"] == YOUTUBE_ID
        assert info["embed_url"].startswith(
            f"https://www.youtube-nocookie.com/embed/{YOUTUBE_ID}"
        )


def test_video_info_supports_vimeo_and_dailymotion_formats():
    cases = [
        ("https://vimeo.com/123456789", "vimeo", "123456789"),
        ("https://player.vimeo.com/video/123456789", "vimeo", "123456789"),
        (
            "https://www.dailymotion.com/video/x8abcde_title",
            "dailymotion",
            "x8abcde",
        ),
        ("https://www.dailymotion.com/embed/video/x8abcde", "dailymotion", "x8abcde"),
        ("https://dai.ly/x8abcde", "dailymotion", "x8abcde"),
    ]

    for url, platform, video_id in cases:
        info = video.video_info(url)
        assert info["platform"] == platform
        assert info["video_id"] == video_id
        assert info["embed_url"].startswith("https://")


def test_video_info_rejects_malformed_ids_and_untrusted_hosts():
    urls = [
        "https://youtube.com.evil.example/watch?v=" + YOUTUBE_ID,
        "https://youtu.be/not-a-valid-id",
        "https://youtube.com/watch?v=short",
        "https://vimeo.com/not-a-number",
        "https://dailymotion.com.evil.example/video/x8abcde",
        "javascript://youtube.com/watch?v=" + YOUTUBE_ID,
    ]

    for url in urls:
        assert video.video_info(url) is None


def test_youtube_thumbnail_urls_fall_back_through_quality_levels():
    urls = video.video_thumbnail_urls(f"https://youtu.be/{YOUTUBE_ID}")

    assert [url.rsplit("/", 1)[-1] for url in urls] == [
        "maxresdefault.jpg",
        "sddefault.jpg",
        "hqdefault.jpg",
        "mqdefault.jpg",
        "default.jpg",
    ]


def test_unavailable_platform_thumbnail_uses_styled_placeholder(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise URLError("thumbnail service unavailable")

    monkeypatch.setattr(video, "urlopen", unavailable)
    video._oembed_thumbnail.clear()

    assert video.video_thumbnail_urls("https://vimeo.com/123456789") == []
    markup = video.video_thumbnail_html("https://vimeo.com/123456789", "Видеоурок")

    assert "Видеоурок" in markup
    assert "background-image:linear-gradient" in markup
    assert 'role="img"' in markup


@pytest.mark.parametrize(
    ("source_url", "thumbnail_url", "endpoint"),
    [
        (
            "https://vimeo.com/123456789",
            "https://i.vimeocdn.com/video/123456789_640x360.jpg",
            "https://vimeo.com/api/oembed.json",
        ),
        (
            "https://dailymotion.com/video/x8abcde",
            "https://s1.dmcdn.net/v/example.jpg",
            "https://www.dailymotion.com/services/oembed",
        ),
    ],
)
def test_platform_thumbnail_comes_from_oembed_metadata(
    monkeypatch, source_url, thumbnail_url, endpoint
):
    response = io.BytesIO(
        json.dumps({"thumbnail_url": thumbnail_url}).encode("utf-8")
    )
    requests = []

    def open_request(request, **_kwargs):
        requests.append(request)
        return response

    monkeypatch.setattr(video, "urlopen", open_request)
    video._oembed_thumbnail.clear()

    assert video.video_thumbnail_urls(source_url) == [thumbnail_url]
    assert requests[0].full_url.startswith(endpoint)


def test_youtube_preview_layers_lower_quality_images_for_fallback():
    markup = video.video_thumbnail_html(
        f"https://youtu.be/{YOUTUBE_ID}", "Проверка превью"
    )

    assert "maxresdefault.jpg" in markup
    assert "sddefault.jpg" in markup
    assert "hqdefault.jpg" in markup
    assert "background-image:" in markup


def test_play_button_opens_supported_player_and_is_video_only(tmp_path, monkeypatch):
    database_path = tmp_path / "videos.db"
    monkeypatch.setenv("WIKIEGE_DB_PATH", str(database_path))
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db(database_path)
    db.register_user("video", "TestPass123!", "TestPass123!", path=database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute("UPDATE users SET role = 'admin' WHERE login_normalized = 'video'")
        connection.commit()
        user_id = connection.execute(
            "SELECT id FROM users WHERE login_normalized = 'video'"
        ).fetchone()[0]
    session_id, csrf_token = db.create_session(user_id, path=database_path)
    success, _ = db.add_material(
        "Информатика",
        1,
        "YouTube-видео",
        f"https://youtu.be/{YOUTUBE_ID}",
        "",
        "видео",
        path=database_path,
        session_id=session_id,
        csrf_token=csrf_token,
    )
    assert success
    success, _ = db.add_material(
        "Информатика",
        1,
        "Внешнее видео",
        "https://videos.example/watch?id=123",
        "",
        "видео",
        path=database_path,
        session_id=session_id,
        csrf_token=csrf_token,
    )
    assert success
    pending = db.get_pending(path=database_path, session_id=session_id, csrf_token=csrf_token)
    material_ids = {material["title"]: material["id"] for material in pending}
    material_id = material_ids["YouTube-видео"]
    external_video_id = material_ids["Внешнее видео"]
    for pending_material in pending:
        db.approve(pending_material["id"], path=database_path,
                   session_id=session_id, csrf_token=csrf_token)
    st.cache_resource.clear()

    app_path = Path(db.__file__).with_name("app.py")
    app = AppTest.from_file(str(app_path)).run()
    article_ids = {
        material["id"]
        for material in db.get_materials("Информатика", 1, path=database_path)
        if material["kind"] != "видео"
    }

    assert not app.exception
    assert f"play_{material_id}" in {button.key for button in app.button}
    assert all(
        f"play_{article_id}" not in {button.key for button in app.button}
        for article_id in article_ids
    )

    app.button(key=f"play_{material_id}").click().run()

    assert not app.exception
    assert app.session_state["playing_video_id"] == material_id
    assert app.get("iframe")

    app.button(key=f"play_{external_video_id}").click().run()

    assert not app.exception
    assert any("нельзя встроить" in item.value for item in app.info)
    assert any(
        button.label == "Открыть на исходном сайте" for button in app.link_button
    )


def test_each_video_preview_keeps_its_own_thumbnail():
    """Раньше общий <style> делал у всех карточек превью последней карточки."""
    first = video.video_thumbnail_html("https://youtu.be/dQw4w9WgXcQ", "Первое")
    second = video.video_thumbnail_html("https://youtu.be/9bZkp7q19f0", "Второе")
    for markup, own, other in ((first, "dQw4w9WgXcQ", "9bZkp7q19f0"), (second, "9bZkp7q19f0", "dQw4w9WgXcQ")):
        style_block = markup[markup.index("<style>"):markup.index("</style>")]
        assert own not in style_block and other not in style_block
        thumb = markup[markup.index('<div class="thumb"'):]
        assert own in thumb and other not in thumb
