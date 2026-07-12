# Aveti Transcripts

A database-backed web application for scraping, browsing, searching, and
exporting transcripts from Khan Academy courses and YouTube playlists. It includes:

- FastAPI API and server-rendered responsive UI
- PostgreSQL or SQLite storage through SQLAlchemy
- Separate database-backed background worker
- Idempotent course, unit, lesson, video, and transcript upserts
- Job progress, event history, cancellation, and per-video failures
- Hybrid transcript search, timestamped results, and CSV/JSON exports
- Dashboard global search across all categories, courses, and playlists
- Admin job dashboard with retry controls
- Import support for the existing scraper CSV
- YouTube playlist support using available manual or auto-generated captions
- Admin-triggered faster-whisper audio transcription for YouTube videos without captions

## Quick Start

Create a virtual environment and install the dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

Import the included 123 Grammar transcripts:

```powershell
python -m app.cli import-csv khan_grammar_transcripts.csv
```

On Windows, you can start both required processes together:

```powershell
.\run-local.ps1
```

This starts the API with `AUTO_START_WORKER=true`, so queued scrape jobs are
picked up automatically while the local UI is running.

Or start the API and worker in separate terminals:

```powershell
uvicorn app.main:app --reload
```

```powershell
python -m app.worker
```

Open `http://localhost:8000`. API documentation is available at
`http://localhost:8000/docs`.

SQLite is the default, so no database setup is required. To use PostgreSQL,
set `DATABASE_URL`:

```text
DATABASE_URL=postgresql+psycopg://user:password@localhost/grammar
```

Hybrid search uses PostgreSQL full-text search plus pgvector when PostgreSQL
has the `vector` extension installed. When pgvector is not available, the app
uses local hybrid search over stored JSON embeddings plus keyword/fuzzy ranking,
so search remains useful in local development and on smaller VMs.

## Docker

Run the API, worker, and PostgreSQL together:

```powershell
docker compose up --build
```

Then import the included CSV into PostgreSQL:

```powershell
docker compose exec api python -m app.cli import-csv khan_grammar_transcripts.csv
```

## Configuration

Copy `.env.example` to `.env` and adjust values as needed.

- `DATABASE_URL`: SQLAlchemy database URL
- `KHAN_COUNTRY_CODE`: country code for Khan Academy GraphQL requests
- `KHAN_COOKIE`: optional admin-provided Cookie header when a client challenge occurs
- `REQUEST_DELAY_SECONDS`: delay between video requests
- `WORKER_POLL_SECONDS`: idle worker polling interval
- `AUTO_START_WORKER`: start a worker inside the API process; useful for local development, keep `false` in production when using a separate worker service
- `MAX_VIDEOS_PER_JOB`: optional cap useful during development
- `YOUTUBE_FALLBACK_ENABLED`: try YouTube captions when Khan subtitles are absent
- `YOUTUBE_LANGUAGES`: preferred YouTube caption language codes
- `YOUTUBE_DATA_API_KEY`: optional YouTube Data API v3 key used for playlist-to-video ID resolution; this avoids using `yt-dlp` just to list playlist videos
- `YOUTUBE_PROXY_URL`: optional generic HTTP/HTTPS/SOCKS proxy URL used by `yt-dlp` and `youtube-transcript-api`
- `YOUTUBE_PROXY_URLS`: optional comma-separated proxy list for rotation; supports full proxy URLs or Webshare `IP:PORT:USERNAME:PASSWORD` entries
- `YOUTUBE_TRANSCRIPT_PROXY_TYPE`: optional proxy mode for `youtube-transcript-api`; use `webshare` or `generic`, or leave blank to auto-detect from configured values
- `WEBSHARE_PROXY_USERNAME` / `WEBSHARE_PROXY_PASSWORD`: optional Webshare rotating residential proxy credentials for `youtube-transcript-api` and `yt-dlp`
- `WEBSHARE_PROXY_LOCATIONS`: optional comma-separated country/location codes for Webshare, for example `US,IN`
- `WEBSHARE_PROXY_RETRIES`: retry count for transcript API requests when a proxy IP is blocked
- `WEBSHARE_PROXY_DOMAIN` / `WEBSHARE_PROXY_PORT`: Webshare proxy endpoint, defaults to `p.webshare.io:80`
- `YT_DLP_COOKIES_FILE`: optional path to an exported YouTube cookies.txt file for VMs that hit bot checks
- `AUDIO_TRANSCRIPTION_ENABLED`: allow admin-triggered audio transcription jobs
- `YOUTUBE_AUDIO_DOWNLOAD_ENABLED`: allow server-side YouTube audio download fallback; keep `false` on VMs that hit YouTube bot checks
- `YOUTUBE_AUDIO_WAIT_MIN_SECONDS` / `YOUTUBE_AUDIO_WAIT_MAX_SECONDS`: random wait range between playlist videos when server-side YouTube audio fallback is enabled
- `AUDIO_TRANSCRIPTION_MAX_DURATION_SECONDS`: max video length for audio transcription
- `AUDIO_UPLOAD_DIR`: server folder used for temporary admin audio/video uploads
- `AUDIO_UPLOAD_MAX_MEGABYTES`: max upload size for admin audio/video transcription
- `FASTER_WHISPER_MODEL`: faster-whisper model name, defaults to `tiny`
- `FASTER_WHISPER_DEVICE`: faster-whisper device, defaults to `cpu`
- `FASTER_WHISPER_COMPUTE_TYPE`: faster-whisper compute type, defaults to `int8`
- `FASTER_WHISPER_BEAM_SIZE`: decoding beam size; higher is slower but usually better
- `FASTER_WHISPER_LANGUAGE`: optional fixed language code like `en` or `hi`; leave blank for auto-detect
- `FASTER_WHISPER_VAD_FILTER`: remove silence before transcription
- `EMBEDDING_DIMENSIONS`: vector dimensions used for free local embeddings
- `PGVECTOR_ENABLED`: set to `true` only after the Postgres pgvector extension is installed
- `DISPLAY_TIMEZONE`: timezone used for timestamps in the web UI
- `ADMIN_KEY`: admin key required to create categories

Cookies and proxy credentials are read only from server configuration and are
never accepted through the public API or shown in the UI.

The YouTube caption integration supports manual and auto-generated captions. It uses an
undocumented YouTube web endpoint, so it may stop working when YouTube changes
its internals. YouTube also frequently blocks cloud-provider IP addresses; a
local worker is generally more reliable than an Azure-hosted worker for this
caption fetching.

For YouTube playlists, set `YOUTUBE_DATA_API_KEY` to use the official YouTube
Data API v3 for playlist-to-video ID resolution. This does not fetch
transcripts; it only lists the playlist videos. Transcript fetching still uses
`youtube-transcript-api` first, then the existing `yt-dlp` caption fallback.

For blocked VMs, prefer a trusted rotating residential proxy. Set Webshare
credentials with `WEBSHARE_PROXY_USERNAME` and `WEBSHARE_PROXY_PASSWORD`, or set
`YOUTUBE_PROXY_URL` / `YOUTUBE_PROXY_URLS` for another provider. If Webshare
gives you a proxy list like `IP:PORT:USERNAME:PASSWORD`, paste the entries into
`YOUTUBE_PROXY_URLS` separated by commas and set
`YOUTUBE_TRANSCRIPT_PROXY_TYPE=generic`. Free public proxies are not recommended
because they are often already blocked and may expose cookies or traffic to an
unknown server.

When a transcript is found, the app stores it in the database. Later jobs reuse
that stored transcript instead of calling YouTube, proxy-backed services, or
audio transcription again.

If a VM shows "Sign in to confirm you're not a bot" from YouTube, export
YouTube cookies from a browser into a Netscape-format `cookies.txt`, copy it to
the VM, set `YT_DLP_COOKIES_FILE=/home/ubuntu/grammar/cookies.txt`, and restart
the API and worker. Keep this file private.

When YouTube captions are unavailable, admins can generate transcripts with the
local CLI workflow below. This keeps the heavy YouTube download/transcription
work on the local machine, stores reusable transcript files, and avoids relying
on a VM IP that YouTube may challenge. Install `ffmpeg` on the local machine
before using this workflow.

Search results are grouped by video and include matching transcript timestamps.
Opening a timestamped result jumps to the closest transcript segment on the
video page.

For admin/local transcript preparation, use:

```bash
python -m app.cli youtube-local "https://www.youtube.com/watch?v=VIDEO_ID" ./exports/video-1
```

The command first tries existing YouTube captions. If captions are unavailable,
it downloads the video locally with `yt-dlp`, extracts a mono 16 kHz WAV with
FFmpeg, runs faster-whisper, and writes `transcript.txt`, `transcript.json`, and
`transcript.srt` in the output folder.

For playlist testing, process a few videos locally one by one:

```bash
python -m app.cli youtube-playlist-local "https://www.youtube.com/playlist?list=PLAYLIST_ID" ./exports/playlist-1 --limit 5
```

The playlist command tries captions first, falls back to local download plus
faster-whisper when captions are unavailable, saves each video in its own folder,
writes a `manifest.json`, and waits a random 30-40 seconds between videos by
default.

For the hybrid VM + laptop workflow, keep the public VM online for submissions
and caption fetching. When a YouTube video has no usable captions, the VM marks
it as `needs_local_transcription`. Later, run a local worker from a laptop/home
network against the same database:

```bash
python -m app.cli local-transcription-worker --limit 5
```

If the VM PostgreSQL server is not publicly exposed, open an SSH tunnel from the
laptop first and point `DATABASE_URL` at the tunnel, for example
`postgresql+psycopg://grammar:PASSWORD@127.0.0.1:5433/grammar`.

```bash
ssh -i PATH_TO_KEY -L 5433:127.0.0.1:5432 ubuntu@20.219.139.254
```

The local worker downloads/transcribes one queued video at a time, stores the
generated transcript back into the VM database, and waits 30-40 seconds between
videos by default.

Production deployment helpers are in `deploy/`:

- `deploy/grammar-api.service`
- `deploy/grammar-worker.service`
- `deploy/nginx-aveti.conf`
- `.env.production.example`

## API

Core endpoints:

- `POST /api/jobs`
- `GET /api/jobs`
- `GET /api/jobs/{job_id}`
- `POST /api/jobs/{job_id}/cancel`
- `POST /api/jobs/{job_id}/retry`
- `GET /api/jobs/{job_id}/course`
- `GET /api/courses/{course_id}`
- `GET /api/search?course_id=...&q=...`
- `GET /api/system/search-status`
- `GET /api/videos/{video_id}/transcript`
- `POST /api/videos/{video_id}/generate-transcript`
- `POST /api/videos/{video_id}/upload-transcript-audio`
- `POST /api/courses/{course_id}/generate-missing-transcripts`
- `GET /api/courses/{course_id}/export.csv`
- `GET /api/courses/{course_id}/export.json`

## Tests

```powershell
pytest
```

The original `scrape_khan_grammar.py` remains available as a standalone CSV
scraper. The web worker imports its current Khan Academy GraphQL operations and
parsing helpers so both workflows use the same integration logic.
