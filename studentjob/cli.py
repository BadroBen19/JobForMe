import argparse
import asyncio
import fcntl
import json
import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from .backup import Checkpoint
from .documents import master_preview
from .models import Settings
from datetime import datetime
from .pipeline import PARIS, run
from .profile import initialize, load_profile
from .store import Store


@contextmanager
def locked(root):
    state = root / "state"
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "agent.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="studentjob")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path, default=Path("settings.yaml"))
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("master", type=Path)
    sub.add_parser("preview")
    launch = sub.add_parser("run")
    launch.add_argument("--inbox-only", action="store_true")
    sub.add_parser("status")
    jobs = sub.add_parser("jobs")
    jobs.add_argument(
        "--stage",
        choices=["review", "prepared", "rejected", "deferred", "needs_recheck", "discovered", "duplicate"],
    )
    resolve = sub.add_parser("resolve-delivery")
    resolve.add_argument("id")
    resolve.add_argument("observed", choices=["received", "absent"])
    args = parser.parse_args(argv)
    root = args.root.resolve()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        with locked(root):
            if args.command == "init":
                initialize(args.master, root)
                return 0
            if args.command == "preview":
                master_preview(root, load_profile(root))
                return 0
            backup = Checkpoint(root)
            backup.restore()
            store = Store(root / "state")
            try:
                if args.command == "run":
                    cfg = Settings.load(args.config)
                    if os.getenv("STUDENTJOB_TELEGRAM") == "1":
                        cfg.telegram = True

                    async def timed():
                        async with asyncio.timeout(cfg.max_run_minutes * 60):
                            return await run(
                                root, cfg, load_profile(root), store, backup, args.inbox_only
                            )

                    try:
                        report = asyncio.run(timed())
                    except TimeoutError:
                        backup()
                        raise
                    network = [
                        v
                        for k, v in report["sources"].items()
                        if k != "inbox" and "skipped" not in v
                    ]
                    # One flaky site is normal; fail only when nothing could be collected.
                    blind = bool(network) and all("error" in v for v in network)
                    return 2 if blind or report["deferred"] or report["delivery_errors"] else 0
                if args.command == "status":
                    print(
                        json.dumps(
                            {
                                "jobs": store.stats(),
                                "deliveries": dict(
                                    store.db.execute(
                                        "SELECT delivery,count(*) FROM jobs GROUP BY delivery"
                                    )
                                ),
                            }
                        )
                    )
                elif args.command == "jobs":
                    for r, j in store.entries(datetime.now(PARIS).date()):
                        if not args.stage or r["stage"] == args.stage:
                            print(
                                json.dumps(
                                    {
                                        "id": r["id"],
                                        "stage": r["stage"],
                                        "delivery": r["delivery"],
                                        "company": j.company,
                                        "title": j.title,
                                        "location": j.location,
                                        "url": j.url,
                                        "assessment": json.loads(r["assessment"] or "null"),
                                    },
                                    ensure_ascii=False,
                                )
                            )
                else:
                    row = store.db.execute(
                        "SELECT delivery FROM jobs WHERE id=?", (args.id,)
                    ).fetchone()
                    if not row or row[0] not in ("uncertain", "in_flight", "failed", "retry_later"):
                        raise ValueError("No ambiguous delivery for this ID")
                    store.update(
                        args.id, delivery="sent" if args.observed == "received" else "pending"
                    )
                    backup()
            finally:
                store.db.close()
        return 0
    except BlockingIOError:
        print(json.dumps({"event": "already_running", "lock": "state/agent.lock"}), file=sys.stderr)
        return 75  # EX_TEMPFAIL: another run holds the lock; try again later
    except Exception as exc:
        # Never print HTTP URLs, tokens, validation inputs or CV text in runner logs.
        print(json.dumps({"event": "command_failed", "error": type(exc).__name__}), file=sys.stderr)
        return 1
