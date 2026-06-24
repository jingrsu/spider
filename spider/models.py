"""ORM model for the `videos` table — the single source of truth.

This one table serves four roles at once:
  * dedup    — video_id is the primary key; duplicate feed entries are no-ops
  * queue    — status='pending' rows are claimable work
  * state    — status machine tracks each video's lifecycle
  * resume   — claimed_at lets the reaper recover crashed workers
"""
from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Status(str, enum.Enum):
    pending = "pending"          # waiting to be claimed
    claimed = "claimed"          # a worker is downloading it
    done = "done"                # uploaded to S3 successfully
    failed = "failed"            # exceeded max_attempts
    skipped = "skipped"          # permanently unavailable (private/deleted/etc.)


class Video(Base):
    __tablename__ = "videos"

    video_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[Status] = mapped_column(
        Enum(Status, name="video_status", native_enum=False),
        nullable=False,
        default=Status.pending,
        server_default=Status.pending.value,
    )
    source: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempts: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))

    # Final locations of the artifacts: a local path or an s3:// key,
    # depending on the configured storage backend.
    video_loc: Mapped[str | None] = mapped_column(Text)
    audio_loc: Mapped[str | None] = mapped_column(Text)
    meta_loc: Mapped[str | None] = mapped_column(Text)

    error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        # Efficient FIFO dequeue of pending work.
        Index("ix_videos_status_created", "status", "created_at"),
        # Reaper scans claimed rows by age.
        Index("ix_videos_status_claimed", "status", "claimed_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"<Video {self.video_id} {self.status.value}>"
