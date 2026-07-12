from app.config import settings
from app.services.youtube_proxy import configured_proxy_urls
from app.services.yt_dlp_options import add_cookiefile, add_youtube_network_options


def test_add_cookiefile_uses_existing_cookie_file(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    original = settings.yt_dlp_cookies_file
    settings.yt_dlp_cookies_file = str(cookie_file)
    try:
        options = add_cookiefile({"quiet": True})
    finally:
        settings.yt_dlp_cookies_file = original

    assert options["cookiefile"] == str(cookie_file)


def test_add_cookiefile_ignores_missing_cookie_file(tmp_path):
    original = settings.yt_dlp_cookies_file
    settings.yt_dlp_cookies_file = str(tmp_path / "missing.txt")
    try:
        options = add_cookiefile({"quiet": True})
    finally:
        settings.yt_dlp_cookies_file = original

    assert "cookiefile" not in options


def test_add_youtube_network_options_adds_generic_proxy():
    originals = (settings.youtube_proxy_url, settings.youtube_proxy_urls)
    settings.youtube_proxy_url = "http://user:pass@example.test:8080"
    settings.youtube_proxy_urls = None
    try:
        options = add_youtube_network_options({"quiet": True})
    finally:
        settings.youtube_proxy_url, settings.youtube_proxy_urls = originals

    assert options["proxy"] == "http://user:pass@example.test:8080"


def test_add_youtube_network_options_disables_system_proxy_when_unconfigured():
    originals = (settings.youtube_proxy_url, settings.youtube_proxy_urls)
    settings.youtube_proxy_url = None
    settings.youtube_proxy_urls = None
    try:
        options = add_youtube_network_options({"quiet": True})
    finally:
        settings.youtube_proxy_url, settings.youtube_proxy_urls = originals

    assert options["proxy"] == ""


def test_configured_proxy_urls_accepts_webshare_proxy_list_format():
    originals = (
        settings.youtube_proxy_url,
        settings.youtube_proxy_urls,
    )
    settings.youtube_proxy_url = None
    settings.youtube_proxy_urls = (
        "123.45.67.89:8080:user1:pass1,"
        "http://user2:pass2@98.76.54.32:8080"
    )
    try:
        urls = configured_proxy_urls()
    finally:
        settings.youtube_proxy_url, settings.youtube_proxy_urls = originals

    assert urls == [
        "http://user1:pass1@123.45.67.89:8080",
        "http://user2:pass2@98.76.54.32:8080",
    ]
