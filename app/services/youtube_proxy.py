from __future__ import annotations

import random
import re

from app.config import settings


def _normalize_proxy_url(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if "://" in value:
        return value

    # Webshare proxy list commonly exports IP:PORT:USERNAME:PASSWORD.
    parts = value.split(":", 3)
    if len(parts) == 4:
        host, port, username, password = parts
        return f"http://{username}:{password}@{host}:{port}"

    return value


def configured_proxy_urls() -> list[str]:
    proxy_values = []
    if settings.youtube_proxy_urls:
        proxy_values.extend(
            item.strip()
            for item in re.split(r"[\s,;]+", settings.youtube_proxy_urls)
            if item.strip()
        )
    if settings.youtube_proxy_url:
        proxy_values.append(settings.youtube_proxy_url)

    normalized = []
    for value in proxy_values:
        proxy_url = _normalize_proxy_url(value)
        if proxy_url:
            normalized.append(proxy_url)
    return normalized


def _webshare_locations() -> list[str]:
    return [
        location.strip().upper()
        for location in (settings.webshare_proxy_locations or "").split(",")
        if location.strip()
    ]


def webshare_proxy_url() -> str | None:
    username = (settings.webshare_proxy_username or "").strip()
    password = (settings.webshare_proxy_password or "").strip()
    if not username or not password:
        return None

    suffix = "-rotate"
    if username.endswith(suffix):
        username = username[: -len(suffix)]
    locations = "".join(f"-{location}" for location in _webshare_locations())
    return (
        f"http://{username}{locations}{suffix}:{password}"
        f"@{settings.webshare_proxy_domain}:{settings.webshare_proxy_port}/"
    )


def yt_dlp_proxy_url() -> str | None:
    proxy_urls = configured_proxy_urls()
    if proxy_urls:
        return random.choice(proxy_urls)
    return webshare_proxy_url()


def youtube_transcript_proxy_config():
    proxy_type = (settings.youtube_transcript_proxy_type or "").strip().lower()

    if proxy_type in {"webshare", ""}:
        username = (settings.webshare_proxy_username or "").strip()
        password = (settings.webshare_proxy_password or "").strip()
        if username and password:
            from youtube_transcript_api.proxies import WebshareProxyConfig

            return WebshareProxyConfig(
                proxy_username=username,
                proxy_password=password,
                filter_ip_locations=_webshare_locations(),
                retries_when_blocked=settings.webshare_proxy_retries,
                domain_name=settings.webshare_proxy_domain,
                proxy_port=settings.webshare_proxy_port,
            )

    proxy_urls = configured_proxy_urls()
    if proxy_urls and proxy_type in {"generic", ""}:
        from youtube_transcript_api.proxies import GenericProxyConfig

        proxy_url = random.choice(proxy_urls)
        return GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)

    return None
