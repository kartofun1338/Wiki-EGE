"""Video URL parsing and thumbnail lookup for supported streaming platforms."""
import html
import json
import re
from http.client import HTTPException
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen

import streamlit as st

YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
DAILYMOTION_ID = re.compile(r"^[A-Za-z0-9]+$")


def video_info(url):
    """Return embed details for supported video URLs, or None if unsupported."""
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
        if (
            parts.scheme.lower() not in ("http", "https")
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (None, 80, 443)
        ):
            return None
    except (AttributeError, ValueError):
        return None

    video_id = None
    if host == "youtu.be":
        video_id = parts.path.strip("/").split("/")[0]
        platform = "youtube"
    elif (
        host == "youtube.com"
        or host.endswith(".youtube.com")
        or host == "youtube-nocookie.com"
        or host.endswith(".youtube-nocookie.com")
    ):
        if parts.path.rstrip("/") == "/watch":
            video_id = parse_qs(parts.query).get("v", [None])[0]
        else:
            path_parts = parts.path.strip("/").split("/")
            if len(path_parts) == 2 and path_parts[0] in (
                "embed",
                "shorts",
                "live",
                "v",
            ):
                video_id = path_parts[1]
        platform = "youtube"
    elif host == "vimeo.com" or host.endswith(".vimeo.com"):
        path_parts = parts.path.strip("/").split("/")
        if host == "player.vimeo.com" and len(path_parts) == 2 and path_parts[0] == "video":
            video_id = path_parts[1]
        elif host != "player.vimeo.com" and path_parts:
            video_id = path_parts[0]
        platform = "vimeo"
    elif host == "dai.ly":
        video_id = parts.path.strip("/").split("/")[0].split("_")[0]
        platform = "dailymotion"
    elif host == "dailymotion.com" or host.endswith(".dailymotion.com"):
        path_parts = parts.path.strip("/").split("/")
        if len(path_parts) >= 2 and path_parts[0] == "video":
            video_id = path_parts[1].split("_")[0]
        elif (
            len(path_parts) == 3
            and path_parts[0] == "embed"
            and path_parts[1] == "video"
        ):
            video_id = path_parts[2].split("_")[0]
        platform = "dailymotion"
    else:
        return None

    if platform == "youtube":
        if not video_id or not YOUTUBE_ID.fullmatch(video_id):
            return None
        embed_url = f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&rel=0"
        thumbnails = [
            f"https://img.youtube.com/vi/{video_id}/{quality}.jpg"
            for quality in (
                "maxresdefault",
                "sddefault",
                "hqdefault",
                "mqdefault",
                "default",
            )
        ]
    elif platform == "vimeo":
        if not video_id or not video_id.isdigit():
            return None
        embed_url = f"https://player.vimeo.com/video/{video_id}?autoplay=1"
        thumbnails = []
    else:
        if not video_id or not DAILYMOTION_ID.fullmatch(video_id):
            return None
        embed_url = f"https://www.dailymotion.com/embed/video/{video_id}?autoplay=1"
        thumbnails = []

    return {
        "platform": platform,
        "video_id": video_id,
        "embed_url": embed_url,
        "thumbnails": thumbnails,
    }


@st.cache_data(ttl=86400, show_spinner=False)
def _oembed_thumbnail(platform, url):
    """Fetch a thumbnail from a known platform's public oEmbed endpoint."""
    endpoints = {
        "vimeo": "https://vimeo.com/api/oembed.json",
        "dailymotion": "https://www.dailymotion.com/services/oembed",
    }
    endpoint = endpoints.get(platform)
    if endpoint is None:
        return None
    request = Request(
        f"{endpoint}?{urlencode({'url': url, 'format': 'json'})}",
        headers={"Accept": "application/json", "User-Agent": "Wiki-EGE/1.0"},
    )
    try:
        with urlopen(request, timeout=3) as response:
            metadata = json.loads(response.read(65536))
    except (HTTPException, OSError, URLError, ValueError, TimeoutError):
        return None

    if not isinstance(metadata, dict):
        return None
    thumbnail = metadata.get("thumbnail_url")
    try:
        thumbnail_parts = urlparse(thumbnail)
    except (TypeError, ValueError):
        return None
    host = (thumbnail_parts.hostname or "").lower()
    allowed_domain = "vimeocdn.com" if platform == "vimeo" else "dmcdn.net"
    if (
        thumbnail_parts.scheme != "https"
        or not (host == allowed_domain or host.endswith(f".{allowed_domain}"))
    ):
        return None
    return thumbnail


def video_thumbnail_urls(url):
    """Return available thumbnail candidates in preferred-to-fallback order."""
    info = video_info(url)
    if info is None:
        return []
    if info["platform"] == "youtube":
        return info["thumbnails"]
    thumbnail = _oembed_thumbnail(info["platform"], url)
    return [thumbnail] if thumbnail else []


def video_thumbnail_html(url, title):
    """Render layered preview images over a themed fallback background."""
    thumbnails = video_thumbnail_urls(url)
    image_layers = [
        f'url("{quote(thumbnail, safe=":/?&=%+#-._~")}")'
        for thumbnail in thumbnails
    ]
    image_layers.append("linear-gradient(135deg,#e9e6ff,#b9b1ff)")
    backgrounds = ", ".join(image_layers)
    background_sizes = ", ".join("cover" for _ in image_layers)
    background_positions = ", ".join("center" for _ in image_layers)
    # Фон задаётся инлайн у каждого превью: общий селектор в <style> заставлял
    # все карточки показывать фон последней из них.
    inline_style = html.escape(
        f"background-image:{backgrounds};background-size:{background_sizes};"
        f"background-position:{background_positions}",
        quote=True,
    )
    return (
        f'<div class="wk-video-preview" role="img" '
        f'aria-label="{html.escape(str(title), quote=True)}">'
        "<style>"
        ".wk-video-preview .thumb{width:100%;height:128px;position:relative;overflow:hidden;"
        "background-color:#e9e6ff;font-family:Nunito,system-ui,sans-serif}"
        ".wk-video-preview .badge{position:absolute;left:16px;top:16px;padding:4px 12px;"
        "border-radius:999px;background:#fff;color:#352ba8;font-size:13px;font-weight:800}"
        "</style>"
        f'<div class="thumb" style="{inline_style}"><span class="badge">Видео</span></div></div>'
    )
