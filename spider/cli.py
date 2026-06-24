"""Command-line interface for the spider crawler.

    spider crawl URLS.txt -o ./out --workers 6      # one-shot: list -> directory
    spider ingest URLS.txt                          # just enqueue
    spider worker                                   # long-running worker (daemon)
    spider reaper [--once]                          # recover crashed jobs
    spider status                                   # show queue counts

URLS.txt holds one YouTube URL or 11-char video id per line. Re-running is
always safe: already-seen videos are skipped (dedup by video id).

Config comes from env / .env (SPIDER_* vars); the flags below override it.
"""
from __future__ import annotations

import argparse
import os
import sys

# Map CLI flags -> SPIDER_ env vars. We set these BEFORE importing the modules
# that build the settings singleton, so flags take effect.
_ENV = {
    "output_dir": "SPIDER_OUTPUT_DIR",
    "database_url": "SPIDER_DATABASE_URL",
    "storage": "SPIDER_STORAGE",
    "proxies": "SPIDER_PROXIES",
    "cookies_file": "SPIDER_COOKIES_FILE",
    "cookies_dir": "SPIDER_COOKIES_DIR",
    "max_height": "SPIDER_MAX_HEIGHT",
    "work_dir": "SPIDER_WORK_DIR",
}


def _apply_overrides(ns: argparse.Namespace) -> None:
    for attr, env in _ENV.items():
        val = getattr(ns, attr, None)
        if val is not None:
            os.environ[env] = str(val)


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-o", "--output-dir", dest="output_dir",
                   help="local directory for downloads (storage=local)")
    p.add_argument("--database-url", dest="database_url",
                   help="queue DB, e.g. sqlite:///spider.db or postgresql+psycopg2://...")
    p.add_argument("--storage", choices=["local", "s3"], help="storage backend")
    p.add_argument("--proxies", help="comma-separated proxy URLs (round-robin)")
    p.add_argument("--cookies-file", dest="cookies_file", help="single cookies.txt")
    p.add_argument("--cookies-dir", dest="cookies_dir",
                   help="directory of cookies.txt files to rotate")
    p.add_argument("--max-height", dest="max_height", type=int,
                   help="cap video resolution (e.g. 480, 1080)")
    p.add_argument("--work-dir", dest="work_dir", help="scratch dir for in-progress downloads")


def cmd_crawl(ns: argparse.Namespace) -> int:
    _apply_overrides(ns)
    from .db import init_db
    from .ingest import ingest_file
    from .worker import run_pool

    init_db()
    n = ingest_file(ns.list_file)
    print(f"ingested {n} new video(s) from {ns.list_file}")
    run_pool(ns.workers)
    _print_status()
    return 0


def cmd_ingest(ns: argparse.Namespace) -> int:
    _apply_overrides(ns)
    from .db import init_db
    from .ingest import ingest, ingest_file

    init_db()
    if ns.list_file == "-":
        n = ingest((line for line in sys.stdin), source="stdin")
    else:
        n = ingest_file(ns.list_file)
    print(f"ingested {n} new video(s)")
    return 0


def cmd_worker(ns: argparse.Namespace) -> int:
    _apply_overrides(ns)
    from .db import init_db
    from .worker import run

    init_db()
    run()
    return 0


def cmd_reaper(ns: argparse.Namespace) -> int:
    _apply_overrides(ns)
    import logging
    import time

    from .config import settings
    from .db import init_db
    from .reaper import reap_once

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    init_db()
    while True:
        n = reap_once()
        if n:
            logging.info("reaped %d stale rows", n)
        if ns.once:
            break
        time.sleep(max(30, settings.claim_timeout_seconds // 4))
    return 0


def cmd_status(ns: argparse.Namespace) -> int:
    _apply_overrides(ns)
    from .db import init_db

    init_db()
    _print_status()
    return 0


def _print_status() -> None:
    from sqlalchemy import func, select

    from .db import session_scope
    from .models import Status, Video

    with session_scope() as s:
        counts = dict(
            s.execute(select(Video.status, func.count()).group_by(Video.status)).all()
        )
    line = "  ".join(f"{st.value}={counts.get(st, 0)}" for st in Status)
    print("queue:", line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spider", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_crawl = sub.add_parser("crawl", help="ingest a URL list and download until done")
    p_crawl.add_argument("list_file", help="file with one URL/video-id per line")
    p_crawl.add_argument("--workers", type=int, default=4, help="concurrent download workers")
    _add_common(p_crawl)
    p_crawl.set_defaults(func=cmd_crawl)

    p_ing = sub.add_parser("ingest", help="enqueue URLs (use '-' for stdin)")
    p_ing.add_argument("list_file", help="file with one URL/video-id per line, or '-'")
    _add_common(p_ing)
    p_ing.set_defaults(func=cmd_ingest)

    p_wrk = sub.add_parser("worker", help="run a long-lived worker (for distributed runs)")
    _add_common(p_wrk)
    p_wrk.set_defaults(func=cmd_worker)

    p_rea = sub.add_parser("reaper", help="recover crashed/stale jobs")
    p_rea.add_argument("--once", action="store_true", help="single pass then exit")
    _add_common(p_rea)
    p_rea.set_defaults(func=cmd_reaper)

    p_st = sub.add_parser("status", help="print queue counts")
    _add_common(p_st)
    p_st.set_defaults(func=cmd_status)

    ns = parser.parse_args(argv)
    return ns.func(ns)


if __name__ == "__main__":
    raise SystemExit(main())
