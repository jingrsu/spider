"""Pluggable storage for download artifacts.

Two backends, chosen by ``settings.storage``:
  * ``local`` (default) — move files into ``output_dir/<video_id>/``. Works on
    any machine with no extra dependencies.
  * ``s3`` — upload to an S3 bucket. Requires the optional ``boto3`` extra
    (``uv sync --extra s3`` / ``pip install 'spider[s3]'``).

Both return a dict of {video_loc, audio_loc, meta_loc} recorded in the DB.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import settings
from .downloader import DownloadResult


class Storage:
    def save(self, result: DownloadResult) -> dict[str, str | None]:
        raise NotImplementedError


class LocalStorage(Storage):
    """Move artifacts into output_dir/<video_id>/{video,audio,metadata}."""

    def __init__(self, output_dir: str):
        self.root = Path(output_dir)

    def save(self, result: DownloadResult) -> dict[str, str | None]:
        dest = self.root / result.video_id
        dest.mkdir(parents=True, exist_ok=True)

        def move(src: Path | None, name: str) -> str | None:
            if not src or not src.exists():
                return None
            ext = src.suffix.lstrip(".") or "bin"
            target = dest / f"{name}.{ext}"
            shutil.move(str(src), target)
            return str(target)

        return {
            "video_loc": move(result.video_path, "video"),
            "audio_loc": move(result.audio_path, "audio"),
            "meta_loc": (
                str(_copy(result.meta_path, dest / "metadata.json"))
                if result.meta_path and result.meta_path.exists()
                else None
            ),
        }


def _copy(src: Path, target: Path) -> Path:
    shutil.move(str(src), target)
    return target


class S3Storage(Storage):
    """Upload artifacts to s3://<bucket>/<prefix>/<date>/<video_id>/..."""

    def __init__(self):
        import boto3  # lazy: only needed for the s3 backend
        from botocore.config import Config

        self._s3 = boto3.client(
            "s3",
            region_name=settings.aws_region,
            endpoint_url=settings.s3_endpoint_url,
            config=Config(retries={"max_attempts": 5, "mode": "standard"}),
        )

    @staticmethod
    def _date(info: dict) -> str:
        d = (info or {}).get("upload_date")  # 'YYYYMMDD'
        return f"{d[0:4]}-{d[4:6]}-{d[6:8]}" if d and len(d) == 8 else "unknown"

    def _put(self, path: Path, key: str) -> str:
        self._s3.upload_file(str(path), settings.s3_bucket, key)
        return f"s3://{settings.s3_bucket}/{key}"

    def save(self, result: DownloadResult) -> dict[str, str | None]:
        base = f"{settings.s3_prefix}/{self._date(result.info)}/{result.video_id}"
        out: dict[str, str | None] = {"video_loc": None, "audio_loc": None, "meta_loc": None}
        if result.video_path and result.video_path.exists():
            ext = result.video_path.suffix.lstrip(".") or "mp4"
            out["video_loc"] = self._put(result.video_path, f"{base}/video.{ext}")
        if result.audio_path and result.audio_path.exists():
            ext = result.audio_path.suffix.lstrip(".") or "m4a"
            out["audio_loc"] = self._put(result.audio_path, f"{base}/audio.{ext}")
        if result.meta_path and result.meta_path.exists():
            out["meta_loc"] = self._put(result.meta_path, f"{base}/metadata.json")
        return out


def get_storage() -> Storage:
    if settings.storage == "s3":
        if not settings.s3_bucket:
            raise ValueError("storage=s3 requires SPIDER_S3_BUCKET")
        return S3Storage()
    return LocalStorage(settings.output_dir)
