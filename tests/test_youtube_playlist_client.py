from app.config import settings
from app.services.youtube_playlist_client import (
    YouTubePlaylistClient,
    _parse_iso8601_duration,
)


def test_parse_iso8601_duration():
    assert _parse_iso8601_duration("PT1H2M3S") == 3723
    assert _parse_iso8601_duration("PT45S") == 45
    assert _parse_iso8601_duration("P1DT2H") == 93600
    assert _parse_iso8601_duration("not-a-duration") is None


def test_playlist_client_uses_data_api_when_key_configured(monkeypatch):
    original = settings.youtube_data_api_key
    settings.youtube_data_api_key = "fake-key"
    calls = []

    def fake_get(resource, params):
        calls.append((resource, params))
        if resource == "playlists":
            return {
                "items": [
                    {
                        "snippet": {
                            "title": "API playlist",
                            "description": "Loaded with Data API",
                        }
                    }
                ]
            }
        if resource == "playlistItems":
            return {
                "items": [
                    {
                        "contentDetails": {"videoId": "abc123"},
                        "snippet": {"title": "First video"},
                    }
                ]
            }
        if resource == "videos":
            return {
                "items": [
                    {
                        "id": "abc123",
                        "contentDetails": {"duration": "PT2M5S"},
                    }
                ]
            }
        raise AssertionError(resource)

    monkeypatch.setattr(YouTubePlaylistClient, "_data_api_get", staticmethod(fake_get))
    try:
        playlist = YouTubePlaylistClient().fetch_playlist("PL123")
    finally:
        settings.youtube_data_api_key = original

    assert playlist.title == "API playlist"
    assert playlist.description == "Loaded with Data API"
    assert playlist.videos[0].video_id == "abc123"
    assert playlist.videos[0].title == "First video"
    assert playlist.videos[0].duration_seconds == 125
    assert calls[0][0] == "playlists"
    assert calls[1][0] == "playlistItems"
    assert calls[2][0] == "videos"
