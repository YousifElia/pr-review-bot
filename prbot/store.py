"""The bot's memory: one SQLite file with the activity log and every review.

The watcher writes to it; the chatbot reads it to answer "what did you do while I was away?".
Each call opens its own short connection, so the watcher and the chat page (two processes,
plus Gradio's worker threads) can share the file safely. WAL mode lets readers work while
another process writes.

Times are stored in UTC as ISO 8601 text, so comparing strings compares times.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    pr INTEGER NOT NULL,
    head_sha TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',      -- watcher, chat, cli, or github (found already posted)
    status TEXT NOT NULL,                 -- reviewing, reviewed (not posted), posted, failed
    attempts INTEGER NOT NULL DEFAULT 1,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    seconds REAL,
    review_url TEXT,
    error TEXT,
    UNIQUE (pr, head_sha)                 -- idempotency: one review per commit of a PR
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL REFERENCES reviews(id),
    path TEXT NOT NULL,
    line INTEGER NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    comment TEXT NOT NULL,
    suggestion TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,                   -- pr_opened, pr_closed, review_started, review_posted, ...
    pr INTEGER,
    summary TEXT NOT NULL                 -- one readable line; the chatbot summarizes these
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

SEVERITY_RANK = {"critical": 0, "major": 1, "minor": 2, "nit": 3}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _utc_iso(ts: str) -> str:
    """GitHub's '2026-12-02T00:39:59Z' -> '2026-12-02T00:39:59+00:00', the format stored here."""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="seconds")


def local_time(ts: str) -> str:
    """'2026-12-02T00:41:07+00:00' -> 'Tue 19:41' in the laptop's time zone."""
    return datetime.fromisoformat(ts).astimezone().strftime("%a %H:%M")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:  # commits on success, rolls back on an exception
                yield db
        finally:
            db.close()

    # Activity log ------------------------------------------------------------------------
    def event(self, kind: str, summary: str, pr: int | None = None) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO events (at, kind, pr, summary) VALUES (?, ?, ?, ?)",
                       (utc_now(), kind, pr, summary))

    def events_since(self, since: str, limit: int = 50) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT at, kind, pr, summary FROM events WHERE at > ? ORDER BY id LIMIT ?",
                              (since, limit)).fetchall()
        return [dict(r) for r in rows]

    # Reviews -----------------------------------------------------------------------------
    def review_state(self, pr: int, head_sha: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT status, attempts FROM reviews WHERE pr = ? AND head_sha = ?",
                             (pr, head_sha)).fetchone()
        return dict(row) if row else None

    def start_review(self, pr: int, head_sha: str, title: str, model: str, source: str) -> int:
        """Claim this PR commit. Trying the same commit again reuses its row and counts the attempt."""
        with self._connect() as db:
            db.execute(
                """INSERT INTO reviews (pr, head_sha, title, model, source, status, started_at)
                   VALUES (?, ?, ?, ?, ?, 'reviewing', ?)
                   ON CONFLICT (pr, head_sha) DO UPDATE SET
                       status = 'reviewing', attempts = attempts + 1, started_at = excluded.started_at,
                       model = excluded.model, source = excluded.source, error = NULL""",
                (pr, head_sha, title, model, source, utc_now()))
            return db.execute("SELECT id FROM reviews WHERE pr = ? AND head_sha = ?",
                              (pr, head_sha)).fetchone()["id"]

    def finish_review(self, review_id: int, comments: list[dict], seconds: float,
                      posted: bool, url: str | None) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM comments WHERE review_id = ?", (review_id,))
            db.executemany(
                "INSERT INTO comments (review_id, path, line, severity, category, comment, suggestion) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(review_id, c["file"], c["line"], c["severity"], c["category"], c["comment"], c.get("suggestion"))
                 for c in comments])
            db.execute("UPDATE reviews SET status = ?, finished_at = ?, seconds = ?, review_url = ? WHERE id = ?",
                       ("posted" if posted else "reviewed", utc_now(), seconds, url, review_id))

    def fail_review(self, review_id: int, error: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE reviews SET status = 'failed', finished_at = ?, error = ? WHERE id = ?",
                       (utc_now(), error[:500], review_id))

    def record_existing(self, pr: int, head_sha: str, title: str, url: str | None,
                        submitted_at: str | None = None) -> None:
        """A review of this commit is already on GitHub (posted before this database existed).
        It's stamped with GitHub's time, so it doesn't look like something that just happened."""
        when = _utc_iso(submitted_at) if submitted_at else utc_now()
        with self._connect() as db:
            db.execute(
                """INSERT INTO reviews (pr, head_sha, title, source, status, started_at, finished_at, review_url)
                   VALUES (?, ?, ?, 'github', 'posted', ?, ?, ?)
                   ON CONFLICT (pr, head_sha) DO NOTHING""",
                (pr, head_sha, title, when, when, url))

    def latest_review(self, pr: int) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM reviews WHERE pr = ? ORDER BY id DESC LIMIT 1", (pr,)).fetchone()
            if row is None:
                return None
            comments = db.execute(
                "SELECT path, line, severity, category, comment, suggestion FROM comments "
                "WHERE review_id = ? ORDER BY line", (row["id"],)).fetchall()
        return {**dict(row), "comments": [dict(c) for c in comments]}

    def earlier_findings(self, pr: int, head_sha: str) -> list[dict]:
        """The comments of the bot's reviews of this PR's other commits, newest review first: what a
        re-review of `head_sha` is told the bot flagged before (D57). Not `head_sha`'s own review: a
        dry run reviewed again for posting is the same code, so it gets the prompt it got before.
        Every older commit counts, not only the last one: after a fix, the next review doesn't repeat
        the fixed problem, so the review after that would otherwise not know about it."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT c.path, c.line, c.severity, c.category, c.comment FROM comments c "
                "JOIN reviews r ON r.id = c.review_id WHERE r.pr = ? AND r.head_sha != ? "
                "ORDER BY r.finished_at DESC, r.id DESC, c.line, c.id", (pr, head_sha)).fetchall()
        return [dict(r) for r in rows]

    def reviews_finished_since(self, since: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM reviews WHERE finished_at > ? ORDER BY finished_at", (since,)).fetchall()
            result = []
            for r in rows:
                cs = db.execute("SELECT severity, category FROM comments WHERE review_id = ?", (r["id"],)).fetchall()
                result.append({
                    **dict(r),
                    "comment_count": len(cs),
                    "severities": sorted({c["severity"] for c in cs}, key=lambda s: SEVERITY_RANK.get(s, 9)),
                    "categories": sorted({c["category"] for c in cs}),
                })
        return result

    # Small key/value state: last chat visit, PRs open at the last check ----------------------
    def get_state(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def delete_state(self, key: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM state WHERE key = ?", (key,))

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO state (key, value) VALUES (?, ?) "
                       "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))
