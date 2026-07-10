from app.services.local_youtube_transcriber import (
    LocalPlaylistTranscriptExport,
    LocalTranscriptExport,
    LocalYouTubePlaylistTranscriptExporter,
    LocalYouTubeTranscriptExporter,
    format_srt_timestamp,
    segments_to_srt,
    youtube_playlist_id_from_url,
    youtube_video_id_from_url,
)
from app.services.youtube_playlist_client import YouTubePlaylistData, YouTubePlaylistVideo


def test_youtube_video_id_from_url_supports_common_url_shapes():
    assert youtube_video_id_from_url("https://www.youtube.com/watch?v=abc123XYZ_9") == "abc123XYZ_9"
    assert youtube_video_id_from_url("https://youtu.be/abc123XYZ_9") == "abc123XYZ_9"
    assert youtube_video_id_from_url("https://www.youtube.com/shorts/abc123XYZ_9") == "abc123XYZ_9"


def test_youtube_playlist_id_from_url_reads_list_param():
    assert (
        youtube_playlist_id_from_url(
            "https://www.youtube.com/playlist?list=PLGjplNEQ1it8-0CmoljS5yeV-GlKSUEt0"
        )
        == "PLGjplNEQ1it8-0CmoljS5yeV-GlKSUEt0"
    )


def test_srt_formatting():
    assert format_srt_timestamp(65.432) == "00:01:05,432"
    assert segments_to_srt(
        [
            {
                "start_time_seconds": 1.0,
                "end_time_seconds": 2.5,
                "text": "Hello transcript.",
            }
        ]
    ) == "1\n00:00:01,000 --> 00:00:02,500\nHello transcript.\n"


def test_write_outputs_creates_txt_json_and_srt(tmp_path):
    exporter = LocalYouTubeTranscriptExporter()

    result = exporter._write_outputs(
        output_path=tmp_path,
        video_id="abc123",
        title="Demo",
        source_url="https://www.youtube.com/watch?v=abc123",
        transcript_source="youtube_captions",
        plain_text="Hello transcript.",
        language_code="en",
        segments=[
            {
                "segment_index": 0,
                "start_time_seconds": 1.0,
                "end_time_seconds": 2.5,
                "text": "Hello transcript.",
            }
        ],
        metadata={"id": "abc123", "title": "Demo"},
    )

    assert result.transcript_txt.read_text(encoding="utf-8") == "Hello transcript.\n"
    assert '"transcript_source": "youtube_captions"' in result.transcript_json.read_text(
        encoding="utf-8"
    )
    assert "00:00:01,000 --> 00:00:02,500" in result.transcript_srt.read_text(
        encoding="utf-8"
    )


class FakePlaylistClient:
    def fetch_playlist(self, playlist_id):
        assert playlist_id == "PL12345"
        return YouTubePlaylistData(
            playlist_id="PL12345",
            title="Demo playlist",
            source_url="https://www.youtube.com/playlist?list=PL12345",
            description=None,
            videos=[
                YouTubePlaylistVideo(
                    video_index=1,
                    video_id="video001",
                    title="First video",
                    full_url="https://www.youtube.com/watch?v=video001",
                ),
                YouTubePlaylistVideo(
                    video_index=2,
                    video_id="video002",
                    title="Second video",
                    full_url="https://www.youtube.com/watch?v=video002",
                ),
                YouTubePlaylistVideo(
                    video_index=3,
                    video_id="video003",
                    title="Third video",
                    full_url="https://www.youtube.com/watch?v=video003",
                ),
            ],
        )


class FakeVideoExporter:
    def export(self, url, output_dir):
        output_dir.mkdir(parents=True, exist_ok=True)
        txt = output_dir / "transcript.txt"
        json_path = output_dir / "transcript.json"
        srt = output_dir / "transcript.srt"
        txt.write_text(f"Transcript for {url}\n", encoding="utf-8")
        json_path.write_text("{}", encoding="utf-8")
        srt.write_text("", encoding="utf-8")
        video_id = url.rsplit("=", 1)[-1]
        return LocalTranscriptExport(
            video_id=video_id,
            title=video_id,
            source_url=url,
            transcript_source="youtube_captions",
            output_dir=output_dir,
            transcript_txt=txt,
            transcript_json=json_path,
            transcript_srt=srt,
        )


def test_playlist_export_processes_limited_videos_and_writes_manifest(tmp_path):
    sleeps = []
    exporter = LocalYouTubePlaylistTranscriptExporter(
        video_exporter=FakeVideoExporter(),
        playlist_client=FakePlaylistClient(),
        sleeper=sleeps.append,
    )

    result = exporter.export_playlist(
        "https://www.youtube.com/playlist?list=PL12345",
        tmp_path,
        limit=2,
        sleep_min_seconds=0,
        sleep_max_seconds=0,
    )

    assert isinstance(result, LocalPlaylistTranscriptExport)
    assert result.processed == 2
    assert result.failed == 0
    assert len(result.results) == 2
    assert sleeps == [0]
    assert (tmp_path / "001-First-video" / "transcript.txt").exists()
    assert (tmp_path / "002-Second-video" / "transcript.txt").exists()
    manifest = result.manifest_path.read_text(encoding="utf-8")
    assert '"requested_videos": 2' in manifest
    assert '"processed": 2' in manifest
