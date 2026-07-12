import argparse

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database import SessionLocal, create_tables
from app.importer import import_transcript_csv
from app.models import Transcript
from app.services.job_processor import process_local_transcription_queue
from app.services.local_youtube_transcriber import (
    LocalYouTubeTranscriptError,
    LocalYouTubePlaylistTranscriptExporter,
    LocalYouTubeTranscriptExporter,
    youtube_playlist_id_from_url,
)
from app.services.youtube_backfill import backfill_missing_youtube_captions
from app.services.youtube_client import YouTubeCaptionClient, YouTubeCaptionUnavailable
from app.services.youtube_proxy import configured_proxy_urls, webshare_proxy_url
from app.worker import run_worker


def repair_timestamps() -> tuple[int, int]:
    repaired_transcripts = 0
    repaired_segments = 0
    with SessionLocal() as db:
        transcripts = db.scalars(
            select(Transcript).options(
                selectinload(Transcript.video),
                selectinload(Transcript.segments),
            )
        ).all()
        for transcript in transcripts:
            end_times = [
                segment.end_time_seconds
                for segment in transcript.segments
                if segment.end_time_seconds is not None
            ]
            if not end_times:
                continue
            duration = transcript.video.duration_seconds
            looks_like_milliseconds = (
                max(end_times) > duration * 10
                if duration
                else max(end_times) > 36000
            )
            if not looks_like_milliseconds:
                continue
            for segment in transcript.segments:
                if segment.start_time_seconds is not None:
                    segment.start_time_seconds /= 1000
                if segment.end_time_seconds is not None:
                    segment.end_time_seconds /= 1000
                repaired_segments += 1
            repaired_transcripts += 1
        db.commit()
    return repaired_transcripts, repaired_segments


def _youtube_languages_from_settings() -> list[str]:
    from app.config import settings

    return [
        language.strip()
        for language in settings.youtube_languages.split(",")
        if language.strip()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Khan transcript application tools")
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser(
        "import-csv", help="Import an existing scraper CSV"
    )
    import_parser.add_argument("path")
    import_parser.add_argument("--title", default="Grammar")
    import_parser.add_argument(
        "--course-url",
        default="https://www.khanacademy.org/humanities/grammar",
    )
    subparsers.add_parser("worker-once", help="Process queued jobs and exit when idle")
    subparsers.add_parser("migrate", help="Create or update database tables")
    subparsers.add_parser(
        "repair-timestamps",
        help="Convert previously stored Khan subtitle milliseconds to seconds",
    )
    backfill_parser = subparsers.add_parser(
        "backfill-youtube",
        help="Fetch YouTube captions for stored videos without transcripts",
    )
    backfill_parser.add_argument("course_id")
    backfill_parser.add_argument("--limit", type=int)
    local_worker_parser = subparsers.add_parser(
        "local-transcription-worker",
        help="Process videos marked needs_local_transcription using this machine",
    )
    local_worker_parser.add_argument("--limit", type=int, default=5)
    local_worker_parser.add_argument("--sleep-min", type=float, default=30)
    local_worker_parser.add_argument("--sleep-max", type=float, default=40)
    youtube_local_parser = subparsers.add_parser(
        "youtube-local",
        help="Export one YouTube video transcript locally to txt/json/srt",
    )
    youtube_local_parser.add_argument("url")
    youtube_local_parser.add_argument("output_dir")
    youtube_local_parser.add_argument(
        "--languages",
        default=None,
        help="Comma-separated caption languages, for example en,en-IN,hi",
    )
    youtube_playlist_local_parser = subparsers.add_parser(
        "youtube-playlist-local",
        help="Export YouTube playlist transcripts locally one video at a time",
    )
    youtube_playlist_local_parser.add_argument("playlist_url")
    youtube_playlist_local_parser.add_argument("output_dir")
    youtube_playlist_local_parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Number of videos to process first; default is 5",
    )
    youtube_playlist_local_parser.add_argument(
        "--sleep-min",
        type=float,
        default=30,
        help="Minimum random wait between videos in seconds; default is 30",
    )
    youtube_playlist_local_parser.add_argument(
        "--sleep-max",
        type=float,
        default=40,
        help="Maximum random wait between videos in seconds; default is 40",
    )
    youtube_playlist_local_parser.add_argument(
        "--languages",
        default=None,
        help="Comma-separated caption languages, for example en,en-IN,hi",
    )
    youtube_test_parser = subparsers.add_parser(
        "youtube-test",
        help="Test YouTube caption fetching with current local .env settings",
    )
    youtube_test_parser.add_argument("url")
    youtube_test_parser.add_argument(
        "--languages",
        default=None,
        help="Comma-separated caption languages, for example en,en-IN,hi",
    )

    args = parser.parse_args()
    if args.command not in {"youtube-local", "youtube-playlist-local", "youtube-test"}:
        create_tables()

    if args.command == "import-csv":
        with SessionLocal() as db:
            course, count = import_transcript_csv(
                db,
                args.path,
                course_title=args.title,
                course_url=args.course_url,
            )
        print(f"Imported {count} transcripts into course {course.id}")
    elif args.command == "migrate":
        print("Database schema is ready.")
    elif args.command == "worker-once":
        run_worker(once=True)
    elif args.command == "repair-timestamps":
        transcripts, segments = repair_timestamps()
        print(f"Repaired {segments} segments across {transcripts} transcripts")
    elif args.command == "backfill-youtube":
        result = backfill_missing_youtube_captions(args.course_id, limit=args.limit)
        print(
            f"Fetched {result['fetched']} captions; "
            f"{result['unavailable']} unavailable; "
            f"{result['skipped']} skipped"
        )
    elif args.command == "local-transcription-worker":
        result = process_local_transcription_queue(
            limit=args.limit,
            sleep_min_seconds=args.sleep_min,
            sleep_max_seconds=args.sleep_max,
        )
        print(
            "Local transcription queue: "
            f"{result['completed']} completed, "
            f"{result['failed']} failed, "
            f"{result['skipped']} skipped "
            f"from {result['found']} found"
        )
        for item in result["results"]:
            line = f"- {item['status']}: {item['title']} ({item['youtube_id']})"
            if item.get("error"):
                line += f" - {item['error']}"
            print(line)
    elif args.command == "youtube-local":
        languages = (
            [language.strip() for language in args.languages.split(",") if language.strip()]
            if args.languages
            else _youtube_languages_from_settings()
        )
        result = LocalYouTubeTranscriptExporter(languages=languages).export(
            args.url,
            args.output_dir,
        )
        print(f"Transcript source: {result.transcript_source}")
        print(f"Video title: {result.title}")
        print(f"Saved TXT: {result.transcript_txt}")
        print(f"Saved JSON: {result.transcript_json}")
        print(f"Saved SRT: {result.transcript_srt}")
        if result.downloaded_video:
            print(f"Downloaded video: {result.downloaded_video}")
        if result.extracted_audio:
            print(f"Extracted WAV: {result.extracted_audio}")
    elif args.command == "youtube-playlist-local":
        languages = (
            [language.strip() for language in args.languages.split(",") if language.strip()]
            if args.languages
            else None
        )
        try:
            playlist_id = youtube_playlist_id_from_url(args.playlist_url)
            print(f"Processing playlist ID: {playlist_id}")
            result = LocalYouTubePlaylistTranscriptExporter(languages=languages).export_playlist(
                args.playlist_url,
                args.output_dir,
                limit=args.limit,
                sleep_min_seconds=args.sleep_min,
                sleep_max_seconds=args.sleep_max,
            )
        except (LocalYouTubeTranscriptError, RuntimeError) as exc:
            raise SystemExit(f"Error: {exc}") from exc
        print(f"Playlist: {result.title}")
        print(f"Processed: {result.processed}")
        print(f"Failed: {result.failed}")
        print(f"Manifest: {result.manifest_path}")
    elif args.command == "youtube-test":
        languages = (
            [language.strip() for language in args.languages.split(",") if language.strip()]
            if args.languages
            else _youtube_languages_from_settings()
        )
        try:
            from app.services.local_youtube_transcriber import youtube_video_id_from_url

            video_id = youtube_video_id_from_url(args.url)
        except LocalYouTubeTranscriptError as exc:
            raise SystemExit(f"Error: {exc}") from exc

        proxy_count = len(configured_proxy_urls())
        if proxy_count:
            print(f"Proxy mode: generic list ({proxy_count} configured)")
        elif webshare_proxy_url():
            print("Proxy mode: Webshare rotating")
        else:
            print("Proxy mode: none")

        try:
            result = YouTubeCaptionClient(languages).fetch(video_id)
        except YouTubeCaptionUnavailable as exc:
            raise SystemExit(f"Caption test failed: {exc}") from exc

        print("Caption test passed")
        print(f"Language: {result.language_code}")
        print(f"Segments: {len(result.segments)}")
        print(f"Characters: {len(result.plain_text)}")
        print(f"Preview: {result.plain_text[:300]}")


if __name__ == "__main__":
    main()
