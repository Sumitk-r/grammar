from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse


class InvalidCourseUrl(ValueError):
    pass


@dataclass(frozen=True)
class SourceUrl:
    submitted_url: str
    normalized_path: str
    source_type: str


YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
}
YOUTUBE_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}


def _youtube_video_id_from_parts(hostname: str, path: str, query: dict[str, list[str]]) -> str:
    if hostname in YOUTUBE_SHORT_HOSTS:
        return path.strip("/").split("/")[0]
    if hostname not in YOUTUBE_HOSTS:
        return ""
    if path == "/watch":
        return (query.get("v") or [""])[0].strip()
    if path.startswith("/shorts/") or path.startswith("/embed/"):
        parts = path.strip("/").split("/")
        return parts[1] if len(parts) > 1 else ""
    return ""


def validate_course_url(value: str) -> SourceUrl:
    value = value.strip()
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise InvalidCourseUrl(
            "Please enter a valid Khan Academy course, YouTube playlist, or YouTube video URL."
        ) from exc

    hostname = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"}:
        raise InvalidCourseUrl(
            "Please enter a valid Khan Academy course, YouTube playlist, or YouTube video URL."
        )

    if hostname in YOUTUBE_HOSTS or hostname in YOUTUBE_SHORT_HOSTS:
        query = parse_qs(parsed.query)
        playlist_id = (query.get("list") or [""])[0].strip()
        if playlist_id and parsed.path != "/watch":
            return SourceUrl(
                submitted_url=value,
                normalized_path=f"youtube_playlist:{playlist_id}",
                source_type="youtube_playlist",
            )
        video_id = _youtube_video_id_from_parts(hostname, parsed.path, query)
        if video_id:
            return SourceUrl(
                submitted_url=value,
                normalized_path=f"youtube_video:{video_id}",
                source_type="youtube_video",
            )
        if playlist_id:
            return SourceUrl(
                submitted_url=value,
                normalized_path=f"youtube_playlist:{playlist_id}",
                source_type="youtube_playlist",
            )
        raise InvalidCourseUrl("Please enter a valid YouTube playlist or video URL.")

    if not (hostname == "khanacademy.org" or hostname.endswith(".khanacademy.org")):
        raise InvalidCourseUrl(
            "Please enter a valid Khan Academy course, YouTube playlist, or YouTube video URL."
        )

    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2 or parts[0] not in {"humanities", "math", "science", "computing", "economics-finance-domain", "test-prep"}:
        raise InvalidCourseUrl(
            "This URL does not appear to be a supported Khan Academy course page."
        )

    path = "/" + "/".join(parts)
    return SourceUrl(
        submitted_url=value,
        normalized_path=path.rstrip("/"),
        source_type="khan_course",
    )


def is_youtube_playlist_path(value: str) -> bool:
    return value.startswith("youtube_playlist:")


def youtube_playlist_id_from_path(value: str) -> str:
    return value.split(":", 1)[1]


def is_youtube_video_path(value: str) -> bool:
    return value.startswith("youtube_video:")


def youtube_video_id_from_path(value: str) -> str:
    return value.split(":", 1)[1]
