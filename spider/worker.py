"""Worker main loop: claim -> download -> upload -> mark done.

Stateless and horizontally scalable — run as many as you have egress capacity
for. All coordination happens through the `videos` table.
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import time

from .claim import claim_one, mark_done, mark_skipped, requeue_or_fail
from .config import settings
from .downloader import FatalUnavailable, TransientError, cleanup, download

log = logging.getLogger("spider.worker")

_stop = False
_storage_singleton = None


def _storage():
    """Build the storage backend once per process."""
    global _storage_singleton
    if _storage_singleton is None:
        from .storage import get_storage

        _storage_singleton = get_storage()
    return _storage_singleton


def _handle_signal(signum, frame):  # pragma: no cover
    global _stop
    _stop = True
    log.info("received signal %s, finishing current item then exiting", signum)


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def process_one(wid: str) -> bool:
    """Handle a single video. Returns False if the queue was empty."""
    row = claim_one(wid)
    if row is None:
        return False

    vid, url = row.video_id, row.url
    log.info("claimed %s", vid)
    result = None
    try:
        result = download(vid, url)
        locs = _storage().save(result)
        mark_done(vid, locs)
        log.info("done %s -> %s", vid, locs["video_loc"])
    except FatalUnavailable as err:
        mark_skipped(vid, str(err))
        log.warning("skipped %s: %s", vid, err)
    except TransientError as err:
        status = requeue_or_fail(vid, str(err))
        log.warning("transient %s -> %s: %s", vid, status, err)
    except Exception as err:  # unexpected — treat as transient, don't lose the row
        status = requeue_or_fail(vid, f"unexpected: {err}")
        log.exception("unexpected error on %s -> %s", vid, status)
    finally:
        if result is not None:
            cleanup(result)
    return True


def _queue_counts() -> tuple[int, int]:
    """Return (pending, claimed) counts."""
    from sqlalchemy import func, select

    from .db import session_scope
    from .models import Status, Video

    with session_scope() as s:
        pend = s.execute(
            select(func.count()).where(Video.status == Status.pending)
        ).scalar_one()
        claimed = s.execute(
            select(func.count()).where(Video.status == Status.claimed)
        ).scalar_one()
    return pend, claimed


def run_pool(num_workers: int) -> None:
    """Run N worker threads until the queue is fully drained, then return.

    Used by the one-shot ``spider crawl`` command. Each thread claims and
    processes videos; the pool exits once nothing is pending or in-flight.
    """
    import threading

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    stop = threading.Event()

    def _sig(signum, frame):  # pragma: no cover
        log.info("signal %s — stopping pool", signum)
        stop.set()

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)

    base = worker_id()

    def loop(wid: str) -> None:
        while not stop.is_set():
            try:
                had_work = process_one(wid)
            except Exception:
                log.exception("loop error; backing off")
                stop.wait(settings.worker_poll_interval)
                continue
            if not had_work:
                stop.wait(settings.worker_poll_interval)

    threads = [
        threading.Thread(target=loop, args=(f"{base}#{i}",), daemon=True)
        for i in range(num_workers)
    ]
    log.info("starting %d workers", num_workers)
    for t in threads:
        t.start()

    # Coordinator: stop once the queue is empty and nothing is in flight.
    while not stop.is_set():
        stop.wait(settings.worker_poll_interval)
        pend, claimed = _queue_counts()
        if pend == 0 and claimed == 0:
            log.info("queue drained — finishing")
            stop.set()

    for t in threads:
        t.join(timeout=10)
    log.info("pool stopped")


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    wid = worker_id()
    log.info("worker %s starting", wid)
    while not _stop:
        try:
            had_work = process_one(wid)
        except Exception:  # claim-level failure (DB hiccup) — back off, keep going
            log.exception("loop error; backing off")
            time.sleep(settings.worker_poll_interval)
            continue
        if not had_work:
            time.sleep(settings.worker_poll_interval)
    log.info("worker %s stopped", wid)
