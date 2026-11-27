"""SQLite commits discoveries independently of rendering, providers and delivery."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import Job
from .text import digest, norm

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, folder TEXT, revision TEXT, delivery TEXT NOT NULL DEFAULT 'pending',
 assessment TEXT, stage TEXT NOT NULL DEFAULT 'discovered', discovered TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listings(
 source TEXT NOT NULL, external_id TEXT NOT NULL, id TEXT NOT NULL REFERENCES jobs(id),
 url TEXT NOT NULL, signature TEXT, payload TEXT NOT NULL, seen TEXT NOT NULL,
 PRIMARY KEY(source,external_id)
);
CREATE INDEX IF NOT EXISTS links ON listings(url);
CREATE INDEX IF NOT EXISTS signatures ON listings(signature);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS budgets(day TEXT PRIMARY KEY, requests INTEGER NOT NULL, tokens INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(job TEXT, time TEXT, event TEXT);
CREATE TABLE IF NOT EXISTS notified(id TEXT PRIMARY KEY REFERENCES jobs(id), time TEXT NOT NULL);
"""


def now():
    return datetime.now(UTC).isoformat()


def canonical(url):
    u = urlsplit(url)
    params = [
        (k, v)
        for k, v in parse_qsl(u.query, keep_blank_values=True)
        if not k.lower().startswith(("utm_", "mtm_"))
    ]
    return urlunsplit(
        (u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), urlencode(sorted(params)), "")
    )


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(folder / "jobs.sqlite")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def event(self, key, event):
        self.db.execute("INSERT INTO events VALUES(?,?,?)", (key, now(), event))

    def put(self, job):
        url = canonical(job.url)
        sig = None
        if job.company and job.location and job.full_description:
            sig = digest("|".join(map(norm, [job.company, job.title, job.location, job.description])))
        row = self.db.execute(
            "SELECT id FROM listings WHERE source=? AND external_id=?", (job.source, job.external_id)
        ).fetchone()
        if not row:
            row = self.db.execute(
                "SELECT id FROM listings WHERE url=? OR (signature=? AND source<>?) ORDER BY url=? DESC LIMIT 1",
                (url, sig, job.source, url),
            ).fetchone()
        key = row["id"] if row else digest(job.source + "\n" + job.external_id)[:20]
        with self.db:
            if not row:
                self.db.execute("INSERT INTO jobs(id,discovered) VALUES(?,?)", (key, now()))
                self.event(key, "discovered")
            self.db.execute(
                """INSERT INTO listings VALUES(?,?,?,?,?,?,?) ON CONFLICT(source,external_id)
                DO UPDATE SET payload=excluded.payload, seen=excluded.seen, url=excluded.url,signature=excluded.signature""",
                (job.source, job.external_id, key, url, sig, job.model_dump_json(), now()),
            )
        return key

    def reconcile(self, source, active):
        # Only valid for a successfully exhausted, authoritative inventory.
        rows = self.db.execute(
            "SELECT external_id,payload FROM listings WHERE source=?", (source,)
        ).fetchall()
        with self.db:
            for r in rows:
                if r["external_id"] not in active:
                    job = Job.model_validate_json(r["payload"])
                    if not job.removed:
                        job.removed = True
                        self.db.execute(
                            "UPDATE listings SET payload=? WHERE source=? AND external_id=?",
                            (job.model_dump_json(), source, r["external_id"]),
                        )

    def entries(self, today):
        for row in self.db.execute("SELECT * FROM jobs ORDER BY discovered,id").fetchall():
            variants = [
                Job.model_validate_json(r[0])
                for r in self.db.execute(
                    "SELECT payload FROM listings WHERE id=? ORDER BY seen DESC", (row["id"],)
                )
            ]

            def priority(j):
                return (
                    not j.removed and (not j.expires or j.expires >= today),
                    j.full_description,
                    j.collected.timestamp(),
                )

            yield row, max(variants, key=priority)

    def update(self, key, **values):
        allowed = {"assessment", "stage", "folder", "revision", "delivery"}
        if not values.keys() <= allowed:
            raise ValueError("Invalid state field")
        with self.db:
            self.db.execute(
                "UPDATE jobs SET " + ",".join(k + "=?" for k in values) + " WHERE id=?",
                (*values.values(), key),
            )
            for col in ("stage", "delivery"):
                if col in values:
                    self.event(key, values[col])

    def reserve(self, day, tokens, cfg):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO budgets VALUES(?,0,0)", (day,))
            cursor = self.db.execute(
                """UPDATE budgets SET requests=requests+1,tokens=tokens+?
                WHERE day=? AND requests<? AND tokens+?<=?""",
                (tokens, day, cfg.daily_requests, tokens, cfg.daily_tokens),
            )
            return cursor.rowcount == 1

    def cached(self, key):
        row = self.db.execute("SELECT data FROM cache WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def cache(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?)", (key, json.dumps(value)))

    def latest(self, source):
        return {
            r[0]: Job.model_validate_json(r[1])
            for r in self.db.execute(
                "SELECT external_id,payload FROM listings WHERE source=?", (source,)
            )
        }

    def prune(self, days=30):
        cutoff = datetime.fromtimestamp(datetime.now(UTC).timestamp() - days * 86400, UTC).isoformat()
        stale = [
            r[0]
            for r in self.db.execute(
                """SELECT j.id FROM jobs j WHERE j.delivery <> 'sent' AND j.stage <> 'prepared'
                AND NOT EXISTS (SELECT 1 FROM listings l WHERE l.id = j.id AND l.seen >= ?)""",
                (cutoff,),
            )
        ]
        with self.db:
            for table, column in (("notified", "id"), ("listings", "id"), ("events", "job"), ("jobs", "id")):
                self.db.executemany(f"DELETE FROM {table} WHERE {column}=?", [(k,) for k in stale])
        return len(stale)

    def notified(self):
        return {r[0] for r in self.db.execute("SELECT id FROM notified")}

    def mark_notified(self, keys):
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO notified VALUES(?,?)", [(k, now()) for k in keys]
            )

    def stats(self):
        return {r[0]: r[1] for r in self.db.execute("SELECT stage,COUNT(*) FROM jobs GROUP BY stage")}
