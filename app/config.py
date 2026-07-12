from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Aveti Transcripts"
    database_url: str = "sqlite:///./grammar.db"
    khan_country_code: str = "US"
    khan_cookie: str | None = None
    request_delay_seconds: float = 0.25
    worker_poll_seconds: float = 2.0
    auto_start_worker: bool = False
    max_videos_per_job: int | None = None
    youtube_fallback_enabled: bool = True
    youtube_languages: str = "en,en-IN,hi"
    youtube_data_api_key: str | None = None
    youtube_proxy_url: str | None = None
    youtube_proxy_urls: str | None = None
    youtube_transcript_proxy_type: str | None = None
    webshare_proxy_username: str | None = None
    webshare_proxy_password: str | None = None
    webshare_proxy_locations: str | None = None
    webshare_proxy_retries: int = 10
    webshare_proxy_domain: str = "p.webshare.io"
    webshare_proxy_port: int = 80
    yt_dlp_cookies_file: str | None = None
    audio_transcription_enabled: bool = True
    youtube_audio_download_enabled: bool = False
    youtube_audio_wait_min_seconds: float = 30.0
    youtube_audio_wait_max_seconds: float = 40.0
    audio_transcription_max_duration_seconds: int = 1800
    audio_upload_dir: str = "uploads/transcripts"
    audio_upload_max_megabytes: int = 500
    faster_whisper_model: str = "tiny"
    faster_whisper_device: str = "cpu"
    faster_whisper_compute_type: str = "int8"
    faster_whisper_beam_size: int = 5
    faster_whisper_language: str | None = None
    faster_whisper_vad_filter: bool = True
    embedding_dimensions: int = 128
    pgvector_enabled: bool = False
    display_timezone: str = "Asia/Kolkata"
    admin_key: str = "admin"

    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
