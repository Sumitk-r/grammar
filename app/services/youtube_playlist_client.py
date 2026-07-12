from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode
from urllib.request import urlopen

from yt_dlp import YoutubeDL

from app.config import settings
from app.services.yt_dlp_options import add_youtube_network_options


@dataclass(frozen=True)
class YouTubePlaylistVideo:
    video_index: int
    video_id: str
    title: str
    full_url: str
    duration_seconds: int | None = None


@dataclass(frozen=True)
class YouTubePlaylistData:
    playlist_id: str
    title: str
    source_url: str
    description: str | None
    videos: list[YouTubePlaylistVideo]


class YouTubePlaylistClient:
    def fetch_playlist(self, playlist_id: str) -> YouTubePlaylistData:
        if settings.youtube_data_api_key:
            return self._fetch_playlist_with_data_api(playlist_id)
        return self._fetch_playlist_with_ytdlp(playlist_id)

    def _fetch_playlist_with_data_api(self, playlist_id: str) -> YouTubePlaylistData:
        playlist = self._data_api_get(
            "playlists",
            {
                "part": "snippet",
                "id": playlist_id,
                "maxResults": "1",
            },
        )
        playlist_items = playlist.get("items") or []
        playlist_snippet = (
            playlist_items[0].get("snippet") if playlist_items else {}
        ) or {}

        videos: list[YouTubePlaylistVideo] = []
        page_token = ""
        while True:
            payload = self._data_api_get(
                "playlistItems",
                {
                    "part": "snippet,contentDetails",
                    "playlistId": playlist_id,
                    "maxResults": "50",
                    **({"pageToken": page_token} if page_token else {}),
                },
            )
            for item in payload.get("items") or []:
                content_details = item.get("contentDetails") or {}
                snippet = item.get("snippet") or {}
                video_id = content_details.get("videoId")
                if not video_id:
                    continue
                title = snippet.get("title") or f"YouTube video {video_id}"
                if title == "Deleted video":
                    continue
                videos.append(
                    YouTubePlaylistVideo(
                        video_index=len(videos) + 1,
                        video_id=video_id,
                        title=title,
                        full_url=f"https://www.youtube.com/watch?v={video_id}",
                    )
                )

            page_token = payload.get("nextPageToken") or ""
            if not page_token:
                break

        if not videos:
            raise RuntimeError("No videos were found in this YouTube playlist.")

        durations = self._fetch_video_durations([video.video_id for video in videos])
        videos = [
            YouTubePlaylistVideo(
                video_index=video.video_index,
                video_id=video.video_id,
                title=video.title,
                full_url=video.full_url,
                duration_seconds=durations.get(video.video_id),
            )
            for video in videos
        ]

        return YouTubePlaylistData(
            playlist_id=playlist_id,
            title=playlist_snippet.get("title") or f"YouTube playlist {playlist_id}",
            source_url=f"https://www.youtube.com/playlist?list={playlist_id}",
            description=playlist_snippet.get("description"),
            videos=videos,
        )

    def _fetch_video_durations(self, video_ids: list[str]) -> dict[str, int]:
        durations: dict[str, int] = {}
        for index in range(0, len(video_ids), 50):
            payload = self._data_api_get(
                "videos",
                {
                    "part": "contentDetails",
                    "id": ",".join(video_ids[index : index + 50]),
                    "maxResults": "50",
                },
            )
            for item in payload.get("items") or []:
                video_id = item.get("id")
                duration = ((item.get("contentDetails") or {}).get("duration") or "")
                parsed = _parse_iso8601_duration(duration)
                if video_id and parsed is not None:
                    durations[video_id] = parsed
        return durations

    @staticmethod
    def _data_api_get(resource: str, params: dict[str, str]) -> dict:
        query = urlencode({**params, "key": settings.youtube_data_api_key})
        url = f"https://www.googleapis.com/youtube/v3/{resource}?{query}"
        try:
            with urlopen(url, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise RuntimeError(
                f"Unable to read YouTube playlist with YouTube Data API: {exc}"
            ) from exc

    def _fetch_playlist_with_ytdlp(self, playlist_id: str) -> YouTubePlaylistData:
        source_url = f"https://www.youtube.com/playlist?list={playlist_id}"
        options = {
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
        }
        try:
            with YoutubeDL(add_youtube_network_options(options)) as ydl:
                info = ydl.extract_info(source_url, download=False)
        except Exception as exc:
            raise RuntimeError(
                f"Unable to read YouTube playlist {playlist_id}: {exc}"
            ) from exc

        if not info:
            raise RuntimeError(
                f"Unable to read YouTube playlist {playlist_id}. "
                "yt-dlp did not return playlist data."
            )

        entries = []
        for entry in info.get("entries") or []:
            if not entry:
                continue
            video_id = entry.get("id") or entry.get("url")
            if not video_id:
                continue
            video_id = str(video_id)
            full_url = entry.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}"
            duration = entry.get("duration")
            entries.append(
                YouTubePlaylistVideo(
                    video_index=len(entries) + 1,
                    video_id=video_id,
                    title=entry.get("title") or f"YouTube video {video_id}",
                    full_url=full_url,
                    duration_seconds=int(duration) if duration is not None else None,
                )
            )

        if not entries:
            raise RuntimeError("No videos were found in this YouTube playlist.")

        return YouTubePlaylistData(
            playlist_id=playlist_id,
            title=info.get("title") or f"YouTube playlist {playlist_id}",
            source_url=source_url,
            description=info.get("description"),
            videos=entries,
        )


def _parse_iso8601_duration(value: str) -> int | None:
    match = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?"
        r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?",
        value,
    )
    if not match:
        return None
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds
