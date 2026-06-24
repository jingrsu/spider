"""Crash recovery: return stale `claimed` rows to the queue.

If a worker dies mid-download, its row stays `claimed` forever. The reaper
periodically resets rows claimed longer than `claim_timeout_seconds` back to
`pending` (bumping attempts), or to `failed` once they exceed `max_attempts`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .config import settings
from .db import session_scope
from .models import Status, Video


def reap_once() -> int:
    """Reset stale claimed rows. Returns how many were reaped."""
    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=settings.claim_timeout_seconds
    )
    reaped = 0
    with session_scope() as session:
        stale = session.execute(
            select(Video).where(
                Video.status == Status.claimed,
                Video.claimed_at.is_not(None),
                Video.claimed_at < cutoff,
            )
        ).scalars().all()
        for row in stale:
            row.attempts += 1
            row.worker_id = None
            row.claimed_at = None
            row.error = "reaped: claim timed out"
            row.status = (
                Status.failed
                if row.attempts >= settings.max_attempts
                else Status.pending
            )
            reaped += 1
    return reaped
