from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import settings
from app.services.youtube_proxy import yt_dlp_proxy_url


def add_cookiefile(options: dict[str, Any]) -> dict[str, Any]:
    cookiefile = (settings.yt_dlp_cookies_file or "").strip()
    if not cookiefile:
        return options

    path = Path(cookiefile).expanduser()
    if path.exists():
        options["cookiefile"] = str(path)
    return options


def add_youtube_network_options(options: dict[str, Any]) -> dict[str, Any]:
    add_cookiefile(options)
    proxy_url = yt_dlp_proxy_url()
    if proxy_url:
        options["proxy"] = proxy_url
    else:
        options.setdefault("proxy", "")
    return options
