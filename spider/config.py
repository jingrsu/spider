"""Central configuration loaded from environment / .env / CLI overrides.

All tunables live here so the CLI, workers, ingest, and reaper share one
source of truth. Every field maps to an env var prefixed ``SPIDER_``.
"""
from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="SPIDER_", extra="ignore"
    )

    # --- Queue / state database ---
    # The queue + dedup + resume state. SQLite (default) is portable and needs
    # no setup; point at Postgres for many workers across machines.
    database_url: str = "sqlite:///spider.db"

    # --- Where downloaded files go ---
    # "local"  -> write into output_dir/<video_id>/   (default; works anywhere)
    # "s3"     -> upload to an S3 bucket (requires the optional 'boto3' extra)
    storage: str = "local"
    output_dir: str = "./downloads"

    # S3 backend (only used when storage == "s3")
    s3_bucket: str = ""
    s3_prefix: str = "videos"
    aws_region: str = "us-east-1"
    s3_endpoint_url: str | None = None

    # --- Download behaviour ---
    video_format: str = "bestvideo+bestaudio/best"
    max_height: int | None = 1080          # cap resolution; None = no cap
    write_subtitles: bool = False
    work_dir: str = "/tmp/spider_work"     # scratch; cleaned after each item
    limit_rate: str | None = None          # e.g. "2M" -> yt-dlp ratelimit

    # --- Auth: cookies (optional) ---
    # Public videos need none. For age-restricted/members content, point at a
    # single Netscape cookies.txt, OR a directory of them to rotate per video.
    cookies_file: str | None = None
    cookies_dir: str | None = None

    # --- Worker / queue tuning ---
    worker_poll_interval: float = 2.0
    max_attempts: int = 5
    claim_timeout_seconds: int = 1800

    # --- Proxy pool (comma-separated; empty = direct) ---
    # YouTube blocks datacenter IPs (AWS/GCP/etc.); route through residential or
    # otherwise un-flagged egress IPs here. One entry per video (round-robin).
    proxies: str = ""

    @property
    def proxy_list(self) -> list[str]:
        return [p.strip() for p in self.proxies.split(",") if p.strip()]


settings = Settings()
