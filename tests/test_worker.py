from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.models import (
    Category,
    Course,
    JobStatus,
    Lesson,
    ScrapeJob,
    Transcript,
    TranscriptEmbedding,
    TranscriptSegment,
    Unit,
    Video,
)
from app.services.job_processor import process_job, process_local_transcription_queue
import app.services.job_processor as job_processor_module
from app.services.audio_transcription import AudioTranscriptionResult
from app.services.job_processor import (
    audio_transcript_path,
    uploaded_audio_transcript_path,
)
from app.services.khan_client import VideoCandidate
from app.services.youtube_client import YouTubeCaptionResult
from app.services.youtube_backfill import backfill_missing_youtube_captions
from app.services.youtube_playlist_client import YouTubePlaylistData, YouTubePlaylistVideo


class FakeKhanClient:
    def fetch_course(self, path):
        assert path == "/humanities/grammar"
        return {"response": "course"}

    def course_payload(self, response):
        assert response == {"response": "course"}
        return {
            "id": "course-1",
            "translatedTitle": "Grammar",
            "slug": "grammar",
            "relativeUrl": "/humanities/grammar",
            "translatedDescription": "Learn grammar.",
            "unitChildren": [
                {
                    "id": "unit-1",
                    "translatedTitle": "Nouns",
                    "slug": "nouns",
                    "relativeUrl": "/humanities/grammar/nouns",
                    "allOrderedChildren": [
                        {
                            "__typename": "Lesson",
                            "id": "lesson-1",
                            "translatedTitle": "Introduction",
                            "slug": "introduction",
                            "relativeUrl": "/humanities/grammar/nouns/introduction",
                        }
                    ],
                }
            ],
        }

    def video_candidates(self, response):
        return [
            VideoCandidate(
                unit_index=1,
                unit_title="Nouns",
                lesson_index=1,
                lesson_title="Introduction",
                video_index=1,
                title="Introduction to nouns",
                path="/humanities/grammar/nouns/introduction/v/intro-to-nouns",
                content_kind="Video",
            )
        ]

    def fetch_content(self, path):
        return {
            "id": "video-1",
            "translatedTitle": "Introduction to nouns",
            "contentKind": "Video",
            "youtubeId": "abc123",
            "duration": 30,
        }

    def transcript(self, content):
        return (
            "A noun names a person, place, thing, or idea.",
            [
                {
                    "segment_index": 0,
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 4.0,
                    "text": "A noun names a person, place, thing, or idea.",
                }
            ],
        )


class FakeKhanClientWithoutTranscript(FakeKhanClient):
    def transcript(self, content):
        return "", []


class FakeYouTubeClient:
    def fetch(self, video_id):
        assert video_id == "abc123"
        return YouTubeCaptionResult(
            plain_text="A caption supplied by YouTube.",
            language_code="en",
            segments=[
                {
                    "segment_index": 0,
                    "start_time_seconds": 1.5,
                    "end_time_seconds": 3.75,
                    "text": "A caption supplied by YouTube.",
                }
            ],
        )


class FakeMissingYouTubeClient:
    def fetch(self, video_id):
        from app.services.youtube_client import YouTubeCaptionUnavailable

        raise YouTubeCaptionUnavailable("captions disabled")


class ExplodingYouTubeClient:
    def fetch(self, video_id):
        raise AssertionError("YouTube should not be called when transcript is cached")


class FakeYouTubePlaylistClient:
    def fetch_playlist(self, playlist_id):
        assert playlist_id == "PL123"
        return YouTubePlaylistData(
            playlist_id="PL123",
            title="Grammar playlist",
            source_url="https://www.youtube.com/playlist?list=PL123",
            description="A playlist for grammar.",
            videos=[
                YouTubePlaylistVideo(
                    video_index=1,
                    video_id="abc123",
                    title="Playlist video",
                    full_url="https://www.youtube.com/watch?v=abc123",
                    duration_seconds=42,
                )
            ],
        )


class FakeAudioTranscriber:
    def transcribe_video(self, video_url, progress_callback=None):
        assert video_url == "https://www.youtube.com/watch?v=abc123"
        if progress_callback is not None:
            progress_callback("Downloading source audio", 20)
            progress_callback("Transcribing audio", 75)
        return AudioTranscriptionResult(
            plain_text="Generated from audio.",
            language_code="en",
            segments=[
                {
                    "segment_index": 0,
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 2.5,
                    "text": "Generated from audio.",
                }
            ],
        )

    def transcribe_file(self, audio_path, progress_callback=None):
        assert str(audio_path).endswith(".mp3")
        if progress_callback is not None:
            progress_callback("Preparing uploaded audio", 10)
            progress_callback("Transcribing audio", 75)
        return AudioTranscriptionResult(
            plain_text="Generated from uploaded audio.",
            language_code="en",
            segments=[
                {
                    "segment_index": 0,
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 3.0,
                    "text": "Generated from uploaded audio.",
                }
            ],
        )


def test_khan_subtitle_times_are_converted_from_milliseconds():
    from app.services.khan_client import KhanClient

    text, segments = KhanClient.transcript(
        {
            "subtitles": [
                {
                    "startTime": 2153,
                    "endTime": 4220,
                    "text": "A short subtitle.",
                }
            ]
        }
    )

    assert text == "A short subtitle."
    assert segments[0]["start_time_seconds"] == 2.153
    assert segments[0]["end_time_seconds"] == 4.22


def test_worker_processes_a_job_end_to_end():
    with SessionLocal() as db:
        category = Category(name="Grammar", slug="grammar")
        db.add(category)
        db.flush()
        job = ScrapeJob(
            submitted_url="https://www.khanacademy.org/humanities/grammar",
            normalized_path="/humanities/grammar",
            category=category,
        )
        db.add(job)
        db.commit()
        job_id = job.id
        category_id = category.id

    process_job(job_id, client=FakeKhanClient())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        assert job.status == JobStatus.completed
        assert job.progress_percent == 100
        assert job.total_videos == 1
        assert job.processed_videos == 1
        assert db.scalar(select(func.count(Course.id))) == 1
        assert db.scalar(select(Course.category_id)) == category_id
        assert db.scalar(select(func.count(Unit.id))) == 1
        assert db.scalar(select(func.count(Video.id))) == 1
        assert db.scalar(select(func.count(Transcript.id))) == 1
        assert db.scalar(select(func.count(TranscriptSegment.id))) == 1
        assert db.scalar(select(func.count(TranscriptEmbedding.id))) == 1


def test_worker_uses_youtube_when_khan_has_no_transcript():
    with SessionLocal() as db:
        job = ScrapeJob(
            submitted_url="https://www.khanacademy.org/humanities/grammar",
            normalized_path="/humanities/grammar",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(
        job_id,
        client=FakeKhanClientWithoutTranscript(),
        youtube_client=FakeYouTubeClient(),
    )

    with SessionLocal() as db:
        video = db.scalar(select(Video))
        assert video.scrape_status == "completed"
        assert video.transcript.plain_text == "A caption supplied by YouTube."
        assert video.transcript.source == "youtube_captions"
        assert video.transcript.segments[0].start_time_seconds == 1.5
        assert video.transcript.embeddings[0].model == "local-hash-v1"
        assert len(video.transcript.embeddings[0].vector) == 128


def test_worker_processes_youtube_playlist_job():
    with SessionLocal() as db:
        job = ScrapeJob(
            submitted_url="https://www.youtube.com/playlist?list=PL123",
            normalized_path="youtube_playlist:PL123",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(
        job_id,
        youtube_client=FakeYouTubeClient(),
        youtube_playlist_client=FakeYouTubePlaylistClient(),
    )

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        course = db.scalar(select(Course))
        video = db.scalar(select(Video))

        assert job.status == JobStatus.completed
        assert job.progress_percent == 100
        assert job.total_videos == 1
        assert job.processed_videos == 1
        assert course.relative_url == "youtube_playlist:PL123"
        assert course.source_url == "https://www.youtube.com/playlist?list=PL123"
        assert video.content_kind == "YouTubeVideo"
        assert video.youtube_id == "abc123"
        assert video.transcript.plain_text == "A caption supplied by YouTube."
        assert video.transcript.source == "youtube_captions"
        assert len(video.transcript.embeddings) == 1


def test_worker_processes_single_youtube_video_job():
    with SessionLocal() as db:
        job = ScrapeJob(
            submitted_url="https://www.youtube.com/watch?v=abc123",
            normalized_path="youtube_video:abc123",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id, youtube_client=FakeYouTubeClient())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        course = db.scalar(select(Course))
        video = db.scalar(select(Video))

        assert job.status == JobStatus.completed
        assert job.progress_percent == 100
        assert job.total_videos == 1
        assert job.processed_videos == 1
        assert course.relative_url == "youtube_video:abc123"
        assert course.source_url == "https://www.youtube.com/watch?v=abc123"
        assert video.content_kind == "YouTubeVideo"
        assert video.youtube_id == "abc123"
        assert video.transcript.plain_text == "A caption supplied by YouTube."
        assert video.transcript.source == "youtube_captions"
        assert len(video.transcript.embeddings) == 1


def test_worker_reuses_cached_single_youtube_transcript():
    with SessionLocal() as db:
        course = Course(
            title="YouTube video abc123",
            slug="youtube-video-abc123",
            relative_url="youtube_video:abc123",
            source_url="https://www.youtube.com/watch?v=abc123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube video")
        lesson = Lesson(unit=unit, lesson_index=1, title="Transcript")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="YouTube video abc123",
            relative_url="youtube_video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="completed",
        )
        transcript = Transcript(
            video=video,
            plain_text="Cached transcript.",
            language_code="en",
            source="youtube_captions",
        )
        db.add(course)
        db.add(transcript)
        db.flush()
        job = ScrapeJob(
            submitted_url="https://www.youtube.com/watch?v=abc123",
            normalized_path="youtube_video:abc123",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id, youtube_client=ExplodingYouTubeClient())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))
        assert job.status == JobStatus.completed
        assert job.current_step == "Used cached transcript"
        assert video.transcript.plain_text == "Cached transcript."


def test_worker_marks_youtube_playlist_video_for_local_transcription_when_caption_api_fails():
    with SessionLocal() as db:
        job = ScrapeJob(
            submitted_url="https://www.youtube.com/playlist?list=PL123",
            normalized_path="youtube_playlist:PL123",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(
        job_id,
        youtube_client=FakeMissingYouTubeClient(),
        youtube_playlist_client=FakeYouTubePlaylistClient(),
    )

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))

        assert job.status == JobStatus.completed
        assert video.scrape_status == "needs_local_transcription"
        assert video.transcript is None
        assert db.scalar(select(func.count(TranscriptEmbedding.id))) == 0


def test_worker_uses_audio_fallback_for_youtube_playlist_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "youtube_audio_download_enabled", True)
    monkeypatch.setattr(settings, "youtube_audio_wait_min_seconds", 0)
    monkeypatch.setattr(settings, "youtube_audio_wait_max_seconds", 0)
    with SessionLocal() as db:
        job = ScrapeJob(
            submitted_url="https://www.youtube.com/playlist?list=PL123",
            normalized_path="youtube_playlist:PL123",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(
        job_id,
        youtube_client=FakeMissingYouTubeClient(),
        youtube_playlist_client=FakeYouTubePlaylistClient(),
        audio_transcriber=FakeAudioTranscriber(),
    )

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))

        assert job.status == JobStatus.completed
        assert video.scrape_status == "completed"
        assert video.transcript.source == "whisper_generated"
        assert video.transcript.plain_text == "Generated from audio."
        assert len(video.transcript.embeddings) == 1


def test_youtube_backfill_updates_existing_missing_video():
    with SessionLocal() as db:
        course = Course(
            title="Course",
            slug="course",
            relative_url="/math/course",
            source_url="https://www.khanacademy.org/math/course",
        )
        unit = Unit(course=course, unit_index=1, title="Unit")
        from app.models import Lesson

        lesson = Lesson(unit=unit, lesson_index=1, title="Lesson")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Video",
            relative_url="/math/course/unit/lesson/v/video",
            full_url="https://www.khanacademy.org/math/course/unit/lesson/v/video",
            youtube_id="abc123",
            content_kind="Video",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.commit()
        course_id = course.id

    result = backfill_missing_youtube_captions(
        course_id,
        client=FakeYouTubeClient(),
    )

    assert result["fetched"] == 1
    with SessionLocal() as db:
        video = db.scalar(select(Video))
        assert video.scrape_status == "completed"
        assert video.transcript.source == "youtube_captions"


def test_worker_retries_youtube_captions_before_audio_generation(monkeypatch):
    monkeypatch.setattr(
        job_processor_module,
        "YouTubeCaptionClient",
        lambda languages: FakeYouTubeClient(),
    )
    with SessionLocal() as db:
        course = Course(
            title="Playlist",
            slug="playlist",
            relative_url="youtube_playlist:PL123",
            source_url="https://www.youtube.com/playlist?list=PL123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube playlist")
        lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Missing transcript video",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.flush()
        job = ScrapeJob(
            submitted_url=video.full_url,
            normalized_path=audio_transcript_path(video.id),
            course_id=course.id,
            total_videos=1,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id, audio_transcriber=FakeAudioTranscriber())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))
        assert job.status == JobStatus.completed
        assert video.scrape_status == "completed"
        assert video.transcript.source == "youtube_captions"
        assert video.transcript.plain_text == "A caption supplied by YouTube."


def test_worker_skips_audio_download_when_youtube_audio_disabled(monkeypatch):
    monkeypatch.setattr(settings, "youtube_audio_download_enabled", False)
    monkeypatch.setattr(
        job_processor_module,
        "YouTubeCaptionClient",
        lambda languages: FakeMissingYouTubeClient(),
    )
    with SessionLocal() as db:
        course = Course(
            title="Playlist",
            slug="playlist",
            relative_url="youtube_playlist:PL123",
            source_url="https://www.youtube.com/playlist?list=PL123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube playlist")
        lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Missing transcript video",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.flush()
        job = ScrapeJob(
            submitted_url=video.full_url,
            normalized_path=audio_transcript_path(video.id),
            course_id=course.id,
            total_videos=1,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id, audio_transcriber=FakeAudioTranscriber())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))
        assert job.status == JobStatus.completed_with_errors
        assert video.scrape_status == "needs_local_transcription"
        assert video.transcript is None
        assert "waiting for local transcription" in job.error_message


def test_admin_generation_marks_local_transcription_when_captions_fail(monkeypatch):
    monkeypatch.setattr(settings, "youtube_audio_download_enabled", False)
    monkeypatch.setattr(
        job_processor_module,
        "YouTubeCaptionClient",
        lambda languages: FakeMissingYouTubeClient(),
    )
    with SessionLocal() as db:
        course = Course(
            title="Playlist",
            slug="playlist",
            relative_url="youtube_playlist:PL123",
            source_url="https://www.youtube.com/playlist?list=PL123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube playlist")
        lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Missing transcript video",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.flush()
        job = ScrapeJob(
            submitted_url=video.full_url,
            normalized_path=audio_transcript_path(video.id),
            course_id=course.id,
            total_videos=1,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id)

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))
        assert job.status == JobStatus.completed_with_errors
        assert video.scrape_status == "needs_local_transcription"
        assert video.transcript is None
        assert "waiting for local transcription" in job.error_message


def test_local_transcription_worker_processes_needed_video():
    with SessionLocal() as db:
        course = Course(
            title="Playlist",
            slug="playlist",
            relative_url="youtube_playlist:PL123",
            source_url="https://www.youtube.com/playlist?list=PL123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube playlist")
        lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Missing transcript video",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="needs_local_transcription",
        )
        db.add(course)
        db.commit()

    result = process_local_transcription_queue(
        limit=5,
        transcriber=FakeAudioTranscriber(),
        sleep_min_seconds=0,
        sleep_max_seconds=0,
    )

    assert result["found"] == 1
    assert result["completed"] == 1
    with SessionLocal() as db:
        video = db.scalar(select(Video))
        assert video.scrape_status == "completed"
        assert video.transcript.source == "whisper_generated"
        assert video.transcript.plain_text == "Generated from audio."


def test_worker_generates_audio_transcript_for_missing_youtube_video(monkeypatch):
    monkeypatch.setattr(settings, "youtube_audio_download_enabled", True)
    monkeypatch.setattr(
        job_processor_module,
        "YouTubeCaptionClient",
        lambda languages: FakeMissingYouTubeClient(),
    )
    with SessionLocal() as db:
        course = Course(
            title="Playlist",
            slug="playlist",
            relative_url="youtube_playlist:PL123",
            source_url="https://www.youtube.com/playlist?list=PL123",
        )
        unit = Unit(course=course, unit_index=1, title="YouTube playlist")
        from app.models import Lesson

        lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Missing transcript video",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.flush()
        job = ScrapeJob(
            submitted_url=video.full_url,
            normalized_path=audio_transcript_path(video.id),
            course_id=course.id,
            total_videos=1,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    process_job(job_id, audio_transcriber=FakeAudioTranscriber())

    with SessionLocal() as db:
        job = db.get(ScrapeJob, job_id)
        video = db.scalar(select(Video))
        assert job.status == JobStatus.completed
        assert job.progress_percent == 100
        assert video.scrape_status == "completed"
        assert video.transcript.source == "whisper_generated"
        assert video.transcript.plain_text == "Generated from audio."
        assert video.transcript.segments[0].end_time_seconds == 2.5
        assert len(video.transcript.embeddings) == 1


def test_worker_generates_transcript_from_uploaded_audio_file(tmp_path):
    old_upload_dir = settings.audio_upload_dir
    settings.audio_upload_dir = str(tmp_path)
    upload_filename = "uploaded.mp3"
    (tmp_path / upload_filename).write_bytes(b"fake audio")
    try:
        with SessionLocal() as db:
            course = Course(
                title="Playlist",
                slug="playlist",
                relative_url="youtube_playlist:PL123",
                source_url="https://www.youtube.com/playlist?list=PL123",
            )
            unit = Unit(course=course, unit_index=1, title="YouTube playlist")
            lesson = Lesson(unit=unit, lesson_index=1, title="Videos")
            video = Video(
                lesson=lesson,
                video_index=1,
                title="Missing transcript video",
                relative_url="youtube:playlist:PL123:video:abc123",
                full_url="https://www.youtube.com/watch?v=abc123",
                youtube_id="abc123",
                content_kind="YouTubeVideo",
                scrape_status="queued_transcription",
            )
            db.add(course)
            db.flush()
            job = ScrapeJob(
                submitted_url="lecture.mp3",
                normalized_path=uploaded_audio_transcript_path(video.id, upload_filename),
                course_id=course.id,
                total_videos=1,
            )
            db.add(job)
            db.commit()
            job_id = job.id

        process_job(job_id, audio_transcriber=FakeAudioTranscriber())

        with SessionLocal() as db:
            job = db.get(ScrapeJob, job_id)
            video = db.scalar(select(Video))
            assert job.status == JobStatus.completed
            assert job.progress_percent == 100
            assert video.scrape_status == "completed"
            assert video.transcript.source == "whisper_generated"
            assert video.transcript.plain_text == "Generated from uploaded audio."
            assert video.transcript.segments[0].end_time_seconds == 3.0
            assert len(video.transcript.embeddings) == 1
            assert not (tmp_path / upload_filename).exists()
    finally:
        settings.audio_upload_dir = old_upload_dir
