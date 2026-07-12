import subprocess

import pytest

from app.services.audio_transcription import (
    AudioTranscriptionUnavailable,
    FasterWhisperTranscriber,
    YOUTUBE_BOT_CHECK_MESSAGE,
    youtube_blocked_media_access,
)


def test_prepare_audio_for_whisper_uses_clean_wav_settings(tmp_path, monkeypatch):
    source = tmp_path / "lecture.mp4"
    source.write_bytes(b"fake video")
    commands = []

    def fake_run(command, check, capture_output, text):
        commands.append(command)
        output_path = tmp_path / "whisper-input.wav"
        output_path.write_bytes(b"fake wav")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = FasterWhisperTranscriber()._prepare_audio_for_whisper(
        source,
        tmp_path,
        progress_callback=None,
        progress_percent=20,
    )

    assert result == tmp_path / "whisper-input.wav"
    command = commands[0]
    assert command[:4] == ["ffmpeg", "-y", "-i", str(source)]
    assert "-vn" in command
    assert command[command.index("-ac") + 1] == "1"
    assert command[command.index("-ar") + 1] == "16000"
    assert "loudnorm" in command[command.index("-af") + 1]


def test_prepare_audio_reports_missing_ffmpeg(tmp_path, monkeypatch):
    source = tmp_path / "lecture.mp4"
    source.write_bytes(b"fake video")

    def fake_run(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(AudioTranscriptionUnavailable) as exc:
        FasterWhisperTranscriber()._prepare_audio_for_whisper(
            source,
            tmp_path,
            progress_callback=None,
            progress_percent=20,
        )

    assert "FFmpeg is not installed" in str(exc.value)


def test_transcriber_accepts_quality_options():
    transcriber = FasterWhisperTranscriber(
        model_name="base",
        device="cpu",
        compute_type="int8",
        beam_size=7,
        language="hi",
        vad_filter=False,
    )

    assert transcriber.model_name == "base"
    assert transcriber.beam_size == 7
    assert transcriber.language == "hi"
    assert transcriber.vad_filter is False


def test_youtube_bot_check_error_is_detected():
    assert youtube_blocked_media_access(
        "ERROR: [youtube] abc123: Sign in to confirm you're not a bot."
    )


def test_download_audio_hides_raw_bot_error(monkeypatch, tmp_path):
    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def extract_info(self, video_url, download=False):
            raise RuntimeError(
                "ERROR: [youtube] abc123: Sign in to confirm you're not a bot."
            )

    monkeypatch.setattr(
        "app.services.audio_transcription.YoutubeDL",
        FakeYoutubeDL,
    )

    with pytest.raises(AudioTranscriptionUnavailable) as exc:
        FasterWhisperTranscriber()._download_audio(
            "https://www.youtube.com/watch?v=abc123",
            tmp_path,
        )

    assert str(exc.value) == YOUTUBE_BOT_CHECK_MESSAGE
