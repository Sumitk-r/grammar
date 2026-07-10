from datetime import datetime, timezone

from app.database import SessionLocal
from app.models import Category, Course, Lesson, Unit, Video
from app.routes.web import local_datetime


def test_local_datetime_renders_ist_label():
    rendered = local_datetime(datetime(2026, 6, 17, 9, 57, tzinfo=timezone.utc))

    assert rendered == "Jun 17, 2026 15:27 IST"


def test_home_page_includes_global_search(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Search every transcript" in response.text
    assert 'id="global-search"' in response.text


def test_home_page_asks_for_category_when_submitting_url(client):
    with SessionLocal() as db:
        db.add(Category(name="Coding", slug="coding"))
        db.commit()

    response = client.get("/")

    assert response.status_code == 200
    assert 'id="job-category"' in response.text
    assert '<option value="">Uncategorized</option>' in response.text
    assert "Coding" in response.text


def test_video_page_explains_missing_khan_transcript_without_youtube_id(client):
    with SessionLocal() as db:
        course = Course(
            title="Khan Course",
            slug="khan-course",
            relative_url="/science/course",
            source_url="https://www.khanacademy.org/science/course",
        )
        unit = Unit(course=course, unit_index=1, title="Unit")
        lesson = Lesson(unit=unit, lesson_index=1, title="Lesson")
        video = Video(
            lesson=lesson,
            video_index=1,
            title="Khan only video",
            relative_url="/science/course/unit/lesson/v/khan-only",
            full_url="https://www.khanacademy.org/science/course/unit/lesson/v/khan-only",
            youtube_id=None,
            scrape_status="no_transcript",
        )
        db.add(course)
        db.commit()
        video_id = video.id

    response = client.get(f"/videos/{video_id}")

    assert response.status_code == 200
    assert (
        "No transcript is available because Khan Academy did not provide subtitles "
        "for this lecture, and no YouTube video ID was found."
    ) in response.text
    assert 'id="upload-transcript-form"' not in response.text
    assert 'id="generate-transcript-form"' not in response.text
    assert "Audio or video file" not in response.text


def test_video_page_shows_admin_generate_for_missing_youtube_transcript(client):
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
            title="Missing YouTube transcript",
            relative_url="youtube:playlist:PL123:video:abc123",
            full_url="https://www.youtube.com/watch?v=abc123",
            youtube_id="abc123",
            content_kind="YouTubeVideo",
            scrape_status="no_transcript",
        )
        db.add(course)
        db.commit()
        video_id = video.id

    response = client.get(f"/videos/{video_id}")

    assert response.status_code == 200
    assert 'id="generate-transcript-form"' in response.text
    assert "Generate transcript" in response.text
    assert 'id="upload-transcript-form"' not in response.text
    assert "Audio or video file" not in response.text
