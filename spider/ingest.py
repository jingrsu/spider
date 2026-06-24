"""Ingest the rolling feed of videos into the queue.

The external source (API or file) hands us URLs or 11-char video IDs. We
normalise to (video_id, url) and bulk-upsert with ON CONFLICT DO NOTHING so:
  * brand-new videos enter the queue as `pending`
  * anything already seen (any status) is silently ignored

This is what makes the constantly-changing feed safe to replay repeatedly.
"""
from __future__ import annotations

import re
from typing import Iterable

from sqlalchemy import insert as sa_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import SessionLocal, engine
from .models import Status, Video

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL_ID_RE = re.compile(r"(?:v=|/shorts/|youtu\.be/|/embed/|/v/)([A-Za-z0-9_-]{11})")


def extract_video_id(token: str) -> str | None:
    """Accept a bare 11-char ID or any common YouTube URL form."""
    token = token.strip()
    if not token:
        return None
    if _ID_RE.match(token):
        return token
    m = _URL_ID_RE.search(token)
    return m.group(1) if m else None


def _canonical_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def ingest(tokens: Iterable[str], source: str | None = None) -> int:
    """Upsert tokens (IDs or URLs). Returns the count of newly-inserted rows."""
    rows = {}
    for tok in tokens:
        vid = extract_video_id(tok)
        if vid:
            rows[vid] = {
                "video_id": vid,
                "url": _canonical_url(vid),
                "status": Status.pending.value,
                "source": source,
            }
    if not rows:
        return 0

    values = list(rows.values())
    dialect = engine.dialect.name

    if dialect == "postgresql":
        stmt = pg_insert(Video).values(values)
        stmt = stmt.on_conflict_do_nothing(index_elements=["video_id"])
    elif dialect == "sqlite":
        stmt = sqlite_insert(Video).values(values)
        stmt = stmt.on_conflict_do_nothing(index_elements=["video_id"])
    else:
        # Generic fallback: filter existing ids first, then plain insert.
        with SessionLocal() as s:
            existing = {
                r[0]
                for r in s.query(Video.video_id)
                .filter(Video.video_id.in_(rows.keys()))
                .all()
            }
        values = [v for v in values if v["video_id"] not in existing]
        if not values:
            return 0
        stmt = sa_insert(Video).values(values)

    with SessionLocal() as session:
        result = session.execute(stmt)
        session.commit()
        # rowcount reflects actually-inserted rows for PG/SQLite upserts.
        return result.rowcount if result.rowcount is not None else len(values)


def ingest_file(path: str, source: str | None = None) -> int:
    """Ingest one token per line from a file (the 'file feed' adapter)."""
    with open(path, "r", encoding="utf-8") as fh:
        return ingest((line for line in fh), source=source or f"file:{path}")
