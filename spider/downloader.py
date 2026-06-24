"""yt-dlp wrapper: download video + audio + metadata into a temp dir.

One network download per video: yt-dlp fetches bestvideo+bestaudio and merges
to an mp4, then an FFmpeg post-processor extracts the audio track while keeping
the video (keepvideo). `writeinfojson` dumps full metadata. Requires the
`ffmpeg` system binary to be installed.

Errors are classified so the worker can decide retry vs skip:
  * FatalUnavailable  -> private/deleted/age-gated/geo-blocked -> mark skipped
  * TransientError    -> rate limit / network / 5xx            -> requeue + retry
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError, ExtractorError

from .config import settings
from .cookies import pool as cookie_pool
from .proxies import pool as proxy_pool


class FatalUnavailable(Exception):
    """Video will never be downloadable — do not retry."""


class TransientError(Exception):
    """Temporary failure (block / network) — safe to retry later."""


@dataclass
class DownloadResult:
    video_id: str
    work_dir: Path
    video_path: Path | None
    audio_path: Path | None
    meta_path: Path | None
    info: dict


# Substrings that indicate a permanent failure. Matched case-insensitively
# against yt-dlp's error message.
_FATAL_MARKERS = (
    "private video",
    "video unavailable",
    "has been removed",
    "this video is not available",
    "removed by the uploader",
    "account associated with this video has been terminated",
    "who has blocked it",
    "not available in your country",
    "sign in to confirm your age",
    "age-restricted",
    "members-only",
    "this video has been removed",
)


def _classify(err: Exception) -> Exception:
    msg = str(err).lower()
    if any(marker in msg for marker in _FATAL_MARKERS):
        return FatalUnavailable(str(err))
    return TransientError(str(err))


def _build_opts(video_dir: Path) -> dict:
    fmt = settings.video_format
    if settings.max_height:
        # Constrain both streams to the cap so we never pull 4K by accident.
        fmt = (
            f"bestvideo[height<={settings.max_height}]+bestaudio/"
            f"best[height<={settings.max_height}]/best"
        )

    postprocessors = [
        # Keep the merged video AND emit a standalone m4a audio file.
        {"key": "FFmpegExtractAudio", "preferredcodec": "m4a", "nopostoverwrites": False},
    ]

    opts: dict = {
        "format": fmt,
        "merge_output_format": "mp4",
        "outtmpl": str(video_dir / "%(id)s.%(ext)s"),
        "writeinfojson": True,
        "keepvideo": True,          # ExtractAudio would otherwise delete the video
        "postprocessors": postprocessors,
        "writesubtitles": settings.write_subtitles,
        "writeautomaticsub": settings.write_subtitles,
        "subtitleslangs": ["en.*"] if settings.write_subtitles else [],
        "retries": 5,
        "fragment_retries": 5,
        "noprogress": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
    }
    if settings.limit_rate:
        opts["ratelimit"] = _parse_rate(settings.limit_rate)

    cookie = cookie_pool.next()
    if cookie:
        opts["cookiefile"] = cookie

    proxy = proxy_pool.next()
    if proxy:
        opts["proxy"] = proxy
    return opts


def _parse_rate(rate: str) -> int:
    rate = rate.strip().upper()
    mult = 1
    if rate.endswith("K"):
        mult, rate = 1024, rate[:-1]
    elif rate.endswith("M"):
        mult, rate = 1024 * 1024, rate[:-1]
    return int(float(rate) * mult)


def _find(video_dir: Path, video_id: str, exts: tuple[str, ...]) -> Path | None:
    for ext in exts:
        p = video_dir / f"{video_id}.{ext}"
        if p.exists():
            return p
    # Fallback: any file with one of the extensions.
    for p in video_dir.iterdir():
        if p.suffix.lstrip(".").lower() in exts:
            return p
    return None


def download(video_id: str, url: str) -> DownloadResult:
    """Download one video into a fresh temp dir. Raises Fatal/Transient on error."""
    video_dir = Path(settings.work_dir) / video_id
    if video_dir.exists():
        shutil.rmtree(video_dir, ignore_errors=True)
    video_dir.mkdir(parents=True, exist_ok=True)

    opts = _build_opts(video_dir)
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except (DownloadError, ExtractorError) as err:
        raise _classify(err) from err
    except Exception as err:  # network, ffmpeg, disk, ...
        raise TransientError(str(err)) from err

    video_path = _find(video_dir, video_id, ("mp4", "mkv", "webm"))
    audio_path = _find(video_dir, video_id, ("m4a", "mp3", "opus", "aac"))
    meta_path = _find(video_dir, video_id, ("info.json",)) or _info_json(video_dir, video_id)

    return DownloadResult(
        video_id=video_id,
        work_dir=video_dir,
        video_path=video_path,
        audio_path=audio_path,
        meta_path=meta_path,
        info=info or {},
    )


def _info_json(video_dir: Path, video_id: str) -> Path | None:
    p = video_dir / f"{video_id}.info.json"
    return p if p.exists() else None


def cleanup(result: DownloadResult) -> None:
    """Remove the temp dir once everything is safely in S3."""
    shutil.rmtree(result.work_dir, ignore_errors=True)
