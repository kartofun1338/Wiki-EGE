"""Запасной вариант превью: карточка не ломается, если картинка недоступна."""
from urllib.error import URLError

import pytest

import video

GRADIENT = "linear-gradient(135deg,#e9e6ff,#b9b1ff)"


def test_youtube_preview_always_ends_with_gradient_and_solid_color():
    out = video.video_thumbnail_html("https://youtu.be/dQw4w9WgXcQ", "Урок")
    assert GRADIENT in out and "background-color:#e9e6ff" in out
    # самый нижний слой — градиент: если все картинки не загрузятся, он остаётся виден
    assert out.index("default.jpg") < out.index(GRADIENT)
    assert out.count("cover") == out.count("url(") + 1


@pytest.mark.parametrize("failure", [URLError("offline"), TimeoutError(), OSError("boom"), ValueError("bad json")])
def test_oembed_failure_gives_gradient_only(monkeypatch, failure):
    video._oembed_thumbnail.clear()

    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(video, "urlopen", broken)
    out = video.video_thumbnail_html("https://vimeo.com/123456", "Видео")
    assert GRADIENT in out and "url(" not in out.replace(GRADIENT, "")


@pytest.mark.parametrize("url", [
    "https://example.com/not-a-video", "javascript:alert(1)", "https://youtu.be/short", "",
])
def test_unsupported_or_broken_urls_do_not_raise(url):
    out = video.video_thumbnail_html(url, 'Название "с кавычками" <b>')
    assert GRADIENT in out and "<b>" not in out  # название экранировано в aria-label
