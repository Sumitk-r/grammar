from __future__ import annotations

import json
import random
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from yt_dlp import YoutubeDL

from app.config import settings
from app.services.audio_transcription import FasterWhisperTranscriber
from app.services.youtube_client import YouTubeCaptionClient, YouTubeCaptionUnavailable
from app.services.youtube_playlist_client import YouTubePlaylistClient
from app.services.yt_dlp_options import add_youtube_network_options


class LocalYouTubeTranscriptError(RuntimeError):
    pass


@dataclass(frozen=True)
class LocalTranscriptExport:
    video_id: str
    title: str
    source_url: str
    transcript_source: str
    output_dir: Path
    transcript_txt: Path
    transcript_json: Path
    transcript_srt: Path
    downloaded_video: Path | None = None
    extracted_audio: Path | None = None


@dataclass(frozen=True)
class LocalPlaylistTranscriptExport:
    playlist_id: str
    title: str
    source_url: str
    output_dir: Path
    manifest_path: Path
    processed: int
    failed: int
    results: list[dict[str, Any]]


def youtube_video_id_from_url(value: str) -> str:
    parsed = urlparse(value.strip())
    hostname = (parsed.hostname or "").lower()
    if hostname in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/").split("/")[0]
    elif hostname in {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
    }:
        if parsed.path == "/watch":
            video_id = (parse_qs(parsed.query).get("v") or [""])[0]
        elif parsed.path.startswith("/shorts/") or parsed.path.startswith("/embed/"):
            video_id = parsed.path.strip("/").split("/")[1]
        else:
            video_id = ""
    else:
        video_id = ""
    if video_id.upper() == "VIDEO_ID":
        raise LocalYouTubeTranscriptError("Replace VIDEO_ID with a real YouTube video ID.")
    if not re.fullmatch(r"[-_A-Za-z0-9]{6,}", video_id or ""):
        raise LocalYouTubeTranscriptError("Please enter a valid YouTube video URL.")
    return video_id


def youtube_playlist_id_from_url(value: str) -> str:
    parsed = urlparse(value.strip())
    hostname = (parsed.hostname or "").lower()
    if hostname not in {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
    }:
        raise LocalYouTubeTranscriptError("Please enter a valid YouTube playlist URL.")
    playlist_id = (parse_qs(parsed.query).get("list") or [""])[0].strip()
    if playlist_id.upper() == "PLAYLIST_ID":
        raise LocalYouTubeTranscriptError(
            "Replace PLAYLIST_ID with a real YouTube playlist ID."
        )
    if not re.fullmatch(r"[-_A-Za-z0-9]{6,}", playlist_id or ""):
        raise LocalYouTubeTranscriptError("Please enter a valid YouTube playlist URL.")
    return playlist_id


def safe_filename(value: str, fallback: str = "youtube-video") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
    return cleaned[:120] or fallback


def format_srt_timestamp(seconds: float | None) -> str:
    total_ms = max(0, round(float(seconds or 0) * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


def segments_to_srt(segments: list[dict[str, Any]]) -> str:
    blocks = []
    for index, segment in enumerate(segments, 1):
        start = format_srt_timestamp(segment.get("start_time_seconds"))
        end_value = segment.get("end_time_seconds")
        if end_value is None:
            end_value = (segment.get("start_time_seconds") or 0) + 3
        end = format_srt_timestamp(end_value)
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        blocks.append(f"{index}\n{start} --> {end}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


class LocalYouTubeTranscriptExporter:
    def __init__(
        self,
        languages: list[str] | None = None,
        transcriber: FasterWhisperTranscriber | None = None,
    ) -> None:
        self.languages = languages or [
            language.strip()
            for language in settings.youtube_languages.split(",")
            if language.strip()
        ]
        self.transcriber = transcriber or FasterWhisperTranscriber()

    def export(self, url: str, output_dir: str | Path) -> LocalTranscriptExport:
        video_id = youtube_video_id_from_url(url)
        source_url = f"https://www.youtube.com/watch?v={video_id}"
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        metadata = self._video_metadata(source_url, video_id)
        title = metadata.get("title") or video_id

        try:
            caption_result = YouTubeCaptionClient(self.languages).fetch(video_id)
        except YouTubeCaptionUnavailable:
            caption_result = None

        if caption_result is not None:
            return self._write_outputs(
                output_path=output_path,
                video_id=video_id,
                title=title,
                source_url=source_url,
                transcript_source="youtube_captions",
                plain_text=caption_result.plain_text,
                language_code=caption_result.language_code,
                segments=caption_result.segments,
                metadata=metadata,
            )

        downloaded_video = self._download_video(source_url, output_path, title)
        extracted_audio = self._extract_wav(downloaded_video, output_path)
        generated = self.transcriber.transcribe_file(extracted_audio)
        return self._write_outputs(
            output_path=output_path,
            video_id=video_id,
            title=title,
            source_url=source_url,
            transcript_source="whisper_generated",
            plain_text=generated.plain_text,
            language_code=generated.language_code,
            segments=generated.segments,
            metadata=metadata,
            downloaded_video=downloaded_video,
            extracted_audio=extracted_audio,
        )

    def _video_metadata(self, source_url: str, video_id: str) -> dict[str, Any]:
        options = add_youtube_network_options(
            {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
            }
        )
        try:
            with YoutubeDL(options) as ydl:
                info = ydl.extract_info(source_url, download=False)
        except Exception:
            return {"id": video_id, "title": video_id, "webpage_url": source_url}
        return {
            "id": info.get("id") or video_id,
            "title": info.get("title") or video_id,
            "webpage_url": info.get("webpage_url") or source_url,
            "duration": info.get("duration"),
            "channel": info.get("channel") or info.get("uploader"),
        }

    def _download_video(self, source_url: str, output_path: Path, title: str) -> Path:
        base_name = safe_filename(title)
        options = add_youtube_network_options(
            {
                "format": "bv*+ba/best",
                "merge_output_format": "mp4",
                "outtmpl": str(output_path / f"{base_name}.%(ext)s"),
                "quiet": False,
                "noplaylist": True,
            }
        )
        before = {path.resolve() for path in output_path.glob("*") if path.is_file()}
        try:
            with YoutubeDL(options) as ydl:
                info = ydl.extract_info(source_url, download=True)
        except Exception as exc:
            raise LocalYouTubeTranscriptError(f"Unable to download video: {exc}") from exc

        requested = info.get("requested_downloads") or []
        for item in requested:
            filepath = item.get("filepath")
            if filepath and Path(filepath).exists():
                return Path(filepath)

        after = [
            path
            for path in output_path.glob("*")
            if path.is_file() and path.resolve() not in before
        ]
        if after:
            return max(after, key=lambda path: path.stat().st_mtime)

        prepared = Path(YoutubeDL(options).prepare_filename(info))
        if prepared.exists():
            return prepared
        raise LocalYouTubeTranscriptError(
            "yt-dlp finished but no downloaded video file was found."
        )

    def _extract_wav(self, video_path: Path, output_path: Path) -> Path:
        wav_path = output_path / f"{video_path.stem}.wav"
        command = [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(wav_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise LocalYouTubeTranscriptError("FFmpeg is not installed or not in PATH.") from exc
        except subprocess.CalledProcessError as exc:
            raise LocalYouTubeTranscriptError(
                f"FFmpeg could not extract audio: {exc.stderr.strip()}"
            ) from exc
        return wav_path

    def _write_outputs(
        self,
        output_path: Path,
        video_id: str,
        title: str,
        source_url: str,
        transcript_source: str,
        plain_text: str,
        language_code: str,
        segments: list[dict[str, Any]],
        metadata: dict[str, Any],
        downloaded_video: Path | None = None,
        extracted_audio: Path | None = None,
    ) -> LocalTranscriptExport:
        txt_path = output_path / "transcript.txt"
        json_path = output_path / "transcript.json"
        srt_path = output_path / "transcript.srt"

        txt_path.write_text(plain_text.strip() + "\n", encoding="utf-8")
        srt_path.write_text(segments_to_srt(segments), encoding="utf-8")
        payload = {
            "video_id": video_id,
            "title": title,
            "source_url": source_url,
            "transcript_source": transcript_source,
            "language_code": language_code,
            "metadata": metadata,
            "downloaded_video": str(downloaded_video) if downloaded_video else None,
            "extracted_audio": str(extracted_audio) if extracted_audio else None,
            "plain_text": plain_text,
            "segments": segments,
        }
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return LocalTranscriptExport(
            video_id=video_id,
            title=title,
            source_url=source_url,
            transcript_source=transcript_source,
            output_dir=output_path,
            transcript_txt=txt_path,
            transcript_json=json_path,
            transcript_srt=srt_path,
            downloaded_video=downloaded_video,
            extracted_audio=extracted_audio,
        )


class LocalYouTubePlaylistTranscriptExporter:
    def __init__(
        self,
        languages: list[str] | None = None,
        video_exporter: LocalYouTubeTranscriptExporter | None = None,
        playlist_client: YouTubePlaylistClient | None = None,
        rng: random.Random | None = None,
        sleeper=time.sleep,
    ) -> None:
        self.video_exporter = video_exporter or LocalYouTubeTranscriptExporter(
            languages=languages
        )
        self.playlist_client = playlist_client or YouTubePlaylistClient()
        self.rng = rng or random.Random()
        self.sleeper = sleeper

    def export_playlist(
        self,
        playlist_url: str,
        output_dir: str | Path,
        limit: int = 5,
        sleep_min_seconds: float = 30,
        sleep_max_seconds: float = 40,
    ) -> LocalPlaylistTranscriptExport:
        if limit < 1:
            raise LocalYouTubeTranscriptError("Limit must be at least 1.")
        if sleep_min_seconds < 0 or sleep_max_seconds < 0:
            raise LocalYouTubeTranscriptError("Sleep values cannot be negative.")
        if sleep_min_seconds > sleep_max_seconds:
            raise LocalYouTubeTranscriptError("Minimum sleep cannot exceed maximum sleep.")

        playlist_id = youtube_playlist_id_from_url(playlist_url)
        playlist = self.playlist_client.fetch_playlist(playlist_id)
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        selected_videos = playlist.videos[:limit]
        results: list[dict[str, Any]] = []
        for index, video in enumerate(selected_videos, 1):
            video_folder = output_path / f"{index:03d}-{safe_filename(video.title, video.video_id)}"
            video_folder.mkdir(parents=True, exist_ok=True)
            try:
                export = self.video_exporter.export(video.full_url, video_folder)
                results.append(
                    {
                        "index": index,
                        "video_id": video.video_id,
                        "title": video.title,
                        "url": video.full_url,
                        "status": "completed",
                        "transcript_source": export.transcript_source,
                        "output_dir": str(export.output_dir),
                        "transcript_txt": str(export.transcript_txt),
                        "transcript_json": str(export.transcript_json),
                        "transcript_srt": str(export.transcript_srt),
                    }
                )
            except Exception as exc:
                error_path = video_folder / "error.txt"
                error_path.write_text(str(exc) + "\n", encoding="utf-8")
                results.append(
                    {
                        "index": index,
                        "video_id": video.video_id,
                        "title": video.title,
                        "url": video.full_url,
                        "status": "failed",
                        "error": str(exc),
                        "output_dir": str(video_folder),
                    }
                )

            if index < len(selected_videos):
                wait_seconds = self.rng.uniform(sleep_min_seconds, sleep_max_seconds)
                results[-1]["sleep_after_seconds"] = round(wait_seconds, 3)
                self._write_manifest(output_path, playlist, selected_videos, results)
                self.sleeper(wait_seconds)

        manifest_path = self._write_manifest(
            output_path,
            playlist,
            selected_videos,
            results,
        )
        return LocalPlaylistTranscriptExport(
            playlist_id=playlist.playlist_id,
            title=playlist.title,
            source_url=playlist.source_url,
            output_dir=output_path,
            manifest_path=manifest_path,
            processed=sum(1 for result in results if result["status"] == "completed"),
            failed=sum(1 for result in results if result["status"] == "failed"),
            results=results,
        )

    @staticmethod
    def _write_manifest(
        output_path: Path,
        playlist,
        selected_videos,
        results: list[dict[str, Any]],
    ) -> Path:
        manifest_path = output_path / "manifest.json"
        payload = {
            "playlist_id": playlist.playlist_id,
            "title": playlist.title,
            "source_url": playlist.source_url,
            "requested_videos": len(selected_videos),
            "processed": sum(1 for result in results if result["status"] == "completed"),
            "failed": sum(1 for result in results if result["status"] == "failed"),
            "results": results,
        }
        manifest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return manifest_path
