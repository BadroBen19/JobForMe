"""Encrypted per-file snapshots on an isolated private Git branch checkout."""

import gzip
import hashlib
import os
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet

BRANCH = "studentjob-state"


class BackupError(Exception):
    pass


class Checkpoint:
    def __init__(self, root):
        self.root = root
        path = os.getenv("STATE_CHECKOUT")
        self.remote = Path(path).resolve() if path else None
        if self.remote:
            if os.getenv("GITHUB_REPOSITORY_VISIBILITY") != "private":
                raise BackupError("private_repository_required")
            self.cipher = Fernet(os.environ["STATE_ENCRYPTION_KEY"].encode())
        self.known = {}

    def restore(self):
        if not self.remote:
            return
        for enc in sorted(self.remote.rglob("*.enc")):
            rel = enc.relative_to(self.remote).with_suffix("")
            if rel != Path("state/jobs.sqlite") and not (
                len(rel.parts) == 3 and rel.parts[0] == "applications"
            ):
                raise BackupError("unexpected_snapshot_path")
            data = gzip.decompress(self.cipher.decrypt(enc.read_bytes()))
            dest = self.root / rel
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if dest.exists() and dest.read_bytes()!=data:
                raise BackupError("restore_requires_fresh_directory")
            dest.write_bytes(data)
            self.known[rel] = hashlib.sha256(data).digest()

    def __call__(self):
        if not self.remote:
            return
        # The single process holds the run lock. SQLite uses rollback-journal mode
        # and all transactions have committed before this function is called.
        db = self.root / "state/jobs.sqlite"
        if db.with_name("jobs.sqlite-journal").exists():
            raise BackupError("active_sqlite_transaction")
        changed = False
        for src in [db, *sorted((self.root / "applications").glob("*/*"))]:
            if not src.is_file() or any(
                part.startswith(".") for part in src.relative_to(self.root).parts
            ):
                continue
            data = src.read_bytes()
            rel = src.relative_to(self.root)
            fingerprint = hashlib.sha256(data).digest()
            if self.known.get(rel) == fingerprint:
                continue
            target = self.remote / (str(rel) + ".enc")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.cipher.encrypt(gzip.compress(data, mtime=0)))
            self.known[rel] = fingerprint
            changed = True
        if changed:
            for args in (
                ["add", "--", "."],
                ["commit", "-q", "-m", "Save private agent state"],
                ["push", "-q", "origin", "HEAD:refs/heads/" + BRANCH],
            ):
                res = subprocess.run(
                    ["git", "-C", str(self.remote), *args],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=90,
                )
                if res.returncode:
                    raise BackupError("checkpoint_failed")
