# spider — YouTube list crawler

Feed it a file of YouTube URLs and it downloads each video's **video + audio +
metadata** into a directory you choose. Runs on any machine; resumable; scales
from one process to many across hosts via a shared queue.

```bash
uv sync
uv run spider crawl urls.txt -o ./downloads --workers 6
```

`urls.txt` = one YouTube URL or 11-char video id per line. Output lands in
`./downloads/<video_id>/{video.*, audio.*, metadata.json}`.

## How it works

One table (`videos`) is the single source of truth and does four jobs at once:

| concern | mechanism |
|---|---|
| **dedup** | `video_id` primary key + insert-or-ignore — re-running a list is safe |
| **queue** | `pending` rows, claimed with `SELECT … FOR UPDATE SKIP LOCKED` (Postgres) |
| **state** | `pending → claimed → done / failed / skipped` |
| **resume** | `claimed_at` lets the reaper requeue jobs from a crashed worker |

`crawl` ingests the list and runs N worker threads until the queue drains.
For long-running or multi-machine setups, run the pieces separately (below).

## Requirements

- **uv** — `uv sync`
- **ffmpeg** + **ffprobe** on `PATH` — required by yt-dlp to merge video+audio
  and extract the audio track (`apt install ffmpeg`, `dnf install ffmpeg`, …).

Optional extras:
- `uv sync --extra s3` — S3 storage backend (`--storage s3`)
- `uv sync --extra postgres` — Postgres queue + Alembic migrations

## Commands

```bash
spider crawl urls.txt -o DIR [--workers N]   # one-shot: list -> directory
spider ingest urls.txt                       # just enqueue (use '-' for stdin)
spider worker                                # long-lived worker (distributed)
spider reaper [--once]                       # recover crashed jobs
spider status                                # queue counts
```

Common flags (override env / `.env`): `--output-dir`, `--database-url`,
`--storage {local,s3}`, `--proxies`, `--cookies-file`, `--cookies-dir`,
`--max-height`, `--work-dir`.

## Proxies — YouTube blocks datacenter IPs

YouTube serves no media to flagged datacenter ranges (AWS, GCP, …): requests
get "Sign in to confirm you're not a bot", and **cookies, player-client tweaks,
and PO tokens do not fix it** — the block is at the IP level. What works:

- run from a **residential / un-flagged IP** (e.g. a home machine), or
- route egress through such an IP via `--proxies` (one entry per video, rotated).

For a sticky residential pool, give many proxy URLs; each video keeps one IP
for its whole download (needed so the stream isn't fetched from a different IP).

Cookies are **not needed for public videos** and can even suppress media
formats on an authenticated session — only use them (`--cookies-file` /
`--cookies-dir` to rotate accounts) for age-restricted / members / private
videos.

## Scaling across machines

Point every machine at one Postgres queue and run `spider worker`:

```bash
uv sync --extra postgres
export SPIDER_DATABASE_URL=postgresql+psycopg2://spider:spider@db-host:5432/spider
uv run alembic upgrade head        # once
uv run spider ingest urls.txt      # once, from anywhere
uv run spider worker               # on each (non-blocked) machine
uv run spider reaper               # one, for crash recovery
```

Workers claim disjoint videos with `SKIP LOCKED`; add or remove machines freely.

## Configuration

All settings are `SPIDER_`-prefixed env vars (see `.env.example`): database URL,
storage backend + output dir, S3 settings, video format + `MAX_HEIGHT`, subtitle
toggle, work dir, `LIMIT_RATE`, `PROXIES`, `COOKIES_FILE`/`COOKIES_DIR`, and
worker/queue tuning. CLI flags override them.
