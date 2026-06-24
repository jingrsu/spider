"""Task claiming + status transitions — the queue mechanics.

On Postgres we use `SELECT ... FOR UPDATE SKIP LOCKED` so many workers can
pull disjoint rows with zero contention. On SQLite (smoke tests only) we fall
back to a coarse UPDATE-guarded claim, which is correct but not concurrent.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select, update

from .config import settings
from .db import session_scope
from .models import Status, Video


def _now() -> datetime:
    return datetime.now(timezone.utc)


def claim_one(worker_id: str) -> Video | None:
    """Atomically grab one pending video and mark it claimed. None if queue empty."""
    with session_scope() as session:
        dialect = session.bind.dialect.name
        if dialect == "postgresql":
            row = session.execute(
                select(Video)
                .where(Video.status == Status.pending)
                .order_by(Video.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).scalar_one_or_none()
            if row is None:
                return None
            row.status = Status.claimed
            row.worker_id = worker_id
            row.claimed_at = _now()
            session.flush()
            session.expunge(row)
            return row

        # SQLite / other: optimistic single-row claim.
        row = session.execute(
            select(Video)
            .where(Video.status == Status.pending)
            .order_by(Video.created_at)
            .limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        result = session.execute(
            update(Video)
            .where(Video.video_id == row.video_id, Video.status == Status.pending)
            .values(status=Status.claimed, worker_id=worker_id, claimed_at=_now())
        )
        if result.rowcount != 1:
            return None  # lost the race; caller retries
        session.refresh(row)
        session.expunge(row)
        return row


def mark_done(
    video_id: str,
    locs: dict[str, str | None],
) -> None:
    with session_scope() as session:
        session.execute(
            update(Video)
            .where(Video.video_id == video_id)
            .values(
                status=Status.done,
                video_loc=locs.get("video_loc"),
                audio_loc=locs.get("audio_loc"),
                meta_loc=locs.get("meta_loc"),
                error=None,
                worker_id=None,
                claimed_at=None,
            )
        )


def mark_skipped(video_id: str, reason: str) -> None:
    """Permanently unavailable — never retry."""
    with session_scope() as session:
        session.execute(
            update(Video)
            .where(Video.video_id == video_id)
            .values(status=Status.skipped, error=reason[:2000],
                    worker_id=None, claimed_at=None)
        )


def requeue_or_fail(video_id: str, error: str) -> str:
    """Bump attempts; requeue if under the cap, else mark failed.

    Returns the resulting status value ('pending' or 'failed').
    """
    with session_scope() as session:
        row = session.get(Video, video_id)
        if row is None:
            return "missing"
        row.attempts += 1
        row.error = error[:2000]
        row.worker_id = None
        row.claimed_at = None
        if row.attempts >= settings.max_attempts:
            row.status = Status.failed
        else:
            row.status = Status.pending
        return row.status.value
