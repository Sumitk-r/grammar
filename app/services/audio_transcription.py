from __future__ import annotations

import subprocess
from dataclasses import dataclass
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from yt_dlp import YoutubeDL

from app.config import settings
from app.services.yt_dlp_options import add_youtube_network_options


class AudioTranscriptionUnavailable(RuntimeError):
    """Raised when audio download or faster-whisper transcription cannot run."""


@dataclass
class AudioTranscriptionResult:
    plain_text: str
    language_code: str
    segments: list[dict[str, Any]]


ProgressCallback = Callable[[str, int], None]


YOUTUBE_PLAYER_CLIENT_STRATEGIES = (
    ("android_vr",),
    ("android",),
    ("ios",),
    ("web",),
)
YOUTUBE_BOT_CHECK_MESSAGE = (
    "YouTube blocked media access from the transcription server. "
    "The transcript could not be generated for this video."
)


def youtube_blocked_media_access(error_text: str) -> bool:
    normalized = error_text.lower()
    return (
        "sign in to confirm" in normalized
        and "not a bot" in normalized
    ) or "confirm you're not a bot" in normalized


class FasterWhisperTranscriber:
    def __init__(
        self,
        model_name: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
        max_duration_seconds: int | None = None,
        beam_size: int | None = None,
        language: str | None = None,
        vad_filter: bool | None = None,
    ):
        self.model_name = model_name or settings.faster_whisper_model
        self.device = device or settings.faster_whisper_device
        self.compute_type = compute_type or settings.faster_whisper_compute_type
        self.beam_size = beam_size if beam_size is not None else settings.faster_whisper_beam_size
        configured_language = language if language is not None else settings.faster_whisper_language
        self.language = configured_language.strip() if configured_language else None
        self.vad_filter = (
            vad_filter if vad_filter is not None else settings.faster_whisper_vad_filter
        )
        self.max_duration_seconds = (
            max_duration_seconds
            if max_duration_seconds is not None
            else settings.audio_transcription_max_duration_seconds
        )

    def transcribe_video(
        self,
        video_url: str,
        progress_callback: ProgressCallback | None = None,
    ) -> AudioTranscriptionResult:
        with TemporaryDirectory(prefix="aveti-audio-") as temp_dir:
            self._notify(progress_callback, "Downloading source audio", 20)
            audio_path = self._download_audio(video_url, Path(temp_dir))
            prepared_path = self._prepare_audio_for_whisper(
                audio_path,
                Path(temp_dir),
                progress_callback,
                progress_percent=35,
            )
            return self._transcribe_audio_path(
                prepared_path,
                progress_callback,
                loading_progress=45,
                transcribing_progress=60,
            )

    def transcribe_file(
        self,
        audio_path: str | Path,
        progress_callback: ProgressCallback | None = None,
    ) -> AudioTranscriptionResult:
        path = Path(audio_path)
        if not path.exists():
            raise AudioTranscriptionUnavailable("Uploaded audio file was not found.")
        self._notify(progress_callback, "Preparing uploaded audio", 10)
        with TemporaryDirectory(prefix="aveti-upload-audio-") as temp_dir:
            prepared_path = self._prepare_audio_for_whisper(
                path,
                Path(temp_dir),
                progress_callback,
                progress_percent=20,
            )
            return self._transcribe_audio_path(
                prepared_path,
                progress_callback,
                loading_progress=35,
                transcribing_progress=50,
            )

    def _prepare_audio_for_whisper(
        self,
        source_path: Path,
        temp_dir: Path,
        progress_callback: ProgressCallback | None,
        progress_percent: int,
    ) -> Path:
        self._notify(progress_callback, "Normalizing audio for transcription", progress_percent)
        output_path = temp_dir / "whisper-input.wav"
        command = [
            "ffmpeg",
            "-y",
            "-i",
            str(source_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            str(output_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise AudioTranscriptionUnavailable(
                "FFmpeg is not installed or not in PATH. Install FFmpeg before audio transcription."
            ) from exc
        except subprocess.CalledProcessError as exc:
            error_text = (exc.stderr or exc.stdout or "").strip()
            raise AudioTranscriptionUnavailable(
                f"FFmpeg could not prepare audio for transcription: {error_text}"
            ) from exc
        return output_path

    def _transcribe_audio_path(
        self,
        audio_path: Path,
        progress_callback: ProgressCallback | None,
        loading_progress: int,
        transcribing_progress: int,
    ) -> AudioTranscriptionResult:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise AudioTranscriptionUnavailable(
                "faster-whisper is not installed. Run `pip install -r requirements.txt`."
            ) from exc

        self._notify(progress_callback, "Loading faster-whisper model", loading_progress)
        model = WhisperModel(
            self.model_name,
            device=self.device,
            compute_type=self.compute_type,
        )
        self._notify(progress_callback, "Transcribing audio", transcribing_progress)
        transcribe_options: dict[str, Any] = {
            "beam_size": self.beam_size,
            "vad_filter": self.vad_filter,
            "condition_on_previous_text": False,
        }
        if self.language:
            transcribe_options["language"] = self.language
        segments_iter, info = model.transcribe(str(audio_path), **transcribe_options)
        duration = getattr(info, "duration_after_vad", None) or getattr(info, "duration", None)
        last_progress = transcribing_progress
        segments = []
        text_parts = []
        for index, segment in enumerate(segments_iter):
            text = segment.text.strip()
            if not text:
                continue
            if duration:
                progress_span = 95 - transcribing_progress
                segment_progress = min(
                    95,
                    transcribing_progress
                    + round((float(segment.end) / float(duration)) * progress_span),
                )
                if segment_progress > last_progress:
                    last_progress = segment_progress
                    self._notify(progress_callback, "Transcribing audio", segment_progress)
            text_parts.append(text)
            segments.append(
                {
                    "segment_index": index,
                    "start_time_seconds": float(segment.start),
                    "end_time_seconds": float(segment.end),
                    "text": text,
                }
            )

        plain_text = "\n".join(text_parts).strip()
        if not plain_text:
            raise AudioTranscriptionUnavailable("faster-whisper returned an empty transcript.")

        return AudioTranscriptionResult(
            plain_text=plain_text,
            language_code=getattr(info, "language", None) or "unknown",
            segments=segments,
        )

    @staticmethod
    def _notify(
        progress_callback: ProgressCallback | None,
        step: str,
        progress_percent: int,
    ) -> None:
        if progress_callback is not None:
            progress_callback(step, progress_percent)

    def _download_audio(self, video_url: str, temp_dir: Path) -> Path:
        probe_options = self._yt_dlp_options()
        try:
            with YoutubeDL(probe_options) as ydl:
                info = ydl.extract_info(video_url, download=False)
        except Exception as exc:
            error_text = str(exc)
            if youtube_blocked_media_access(error_text):
                raise AudioTranscriptionUnavailable(YOUTUBE_BOT_CHECK_MESSAGE) from exc
            raise AudioTranscriptionUnavailable(
                "Unable to inspect source audio."
            ) from exc

        duration = info.get("duration")
        if (
            self.max_duration_seconds
            and duration
            and int(duration) > self.max_duration_seconds
        ):
            raise AudioTranscriptionUnavailable(
                f"Video is longer than the configured {self.max_duration_seconds} second limit."
            )

        errors = []
        for strategy_index, player_clients in enumerate(YOUTUBE_PLAYER_CLIENT_STRATEGIES, 1):
            download_options = self._yt_dlp_options(
                outtmpl=str(temp_dir / f"audio-{strategy_index}.%(ext)s"),
                player_clients=player_clients,
            )
            try:
                with YoutubeDL(download_options) as ydl:
                    ydl.extract_info(video_url, download=True)
            except Exception as exc:
                errors.append(f"{'/'.join(player_clients)}: {exc}")
                continue

            audio_files = [
                path
                for path in temp_dir.iterdir()
                if path.is_file() and path.suffix != ".part"
            ]
            if audio_files:
                return max(audio_files, key=lambda path: path.stat().st_mtime)

        error_text = "; ".join(errors) if errors else "no audio file was created"
        if youtube_blocked_media_access(error_text):
            raise AudioTranscriptionUnavailable(YOUTUBE_BOT_CHECK_MESSAGE)
        hint = ""
        if "403" in error_text or "Forbidden" in error_text:
            hint = " Update yt-dlp and retry; YouTube may have blocked an older extractor route."
        raise AudioTranscriptionUnavailable(
            f"Unable to download source audio: {error_text}.{hint}"
        )

    def _yt_dlp_options(
        self,
        outtmpl: str | None = None,
        player_clients: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "format": "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best",
            "quiet": True,
            "noprogress": True,
            "no_warnings": True,
            "noplaylist": True,
            "proxy": "",
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
        }
        if outtmpl is not None:
            options["outtmpl"] = outtmpl
        if player_clients is not None:
            options["extractor_args"] = {
                "youtube": {
                    "player_client": list(player_clients),
                }
            }
        return add_youtube_network_options(options)
