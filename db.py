"""Работа с SQLite: users, quiz_results, events, leads.

Все даты хранятся в UTC в формате SQLite (YYYY-MM-DD HH:MM:SS).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Sequence

import aiosqlite

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id      INTEGER PRIMARY KEY,
    username     TEXT,
    first_name   TEXT,
    source       TEXT NOT NULL DEFAULT 'direct',
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS quiz_results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    zone        TEXT NOT NULL,
    risk_score  INTEGER,
    risk_level  TEXT,
    answers     TEXT,
    started_at  TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    event      TEXT NOT NULL,
    payload    TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS leads (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    username   TEXT,
    zone       TEXT,
    risk_score INTEGER,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_users_created ON users(created_at);
CREATE INDEX IF NOT EXISTS idx_quiz_user ON quiz_results(user_id);
CREATE INDEX IF NOT EXISTS idx_events_event ON events(event);
CREATE INDEX IF NOT EXISTS idx_leads_user ON leads(user_id, created_at);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        return self._conn

    async def connect(self) -> None:
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None — автокоммит: каждый запрос сразу сохраняется на диск.
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.executescript(SCHEMA)
        logger.info("База данных готова: %s", Path(self.path).resolve())

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("Соединение с БД закрыто")

    async def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        async with self.conn.execute(sql, params) as cursor:
            return cursor.lastrowid or 0

    async def _fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, params) as cursor:
            return list(await cursor.fetchall())

    async def _fetchone(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def _scalar(self, sql: str, params: Sequence[Any] = ()) -> int:
        row = await self._fetchone(sql, params)
        return int(row[0] or 0) if row else 0

    # ---------- users ----------

    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        first_name: str | None,
        source: str = "direct",
    ) -> None:
        """Создаёт пользователя. Первый источник трафика никогда не перезаписывается."""
        await self._execute(
            """
            INSERT INTO users (user_id, username, first_name, source)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_seen_at = datetime('now')
            """,
            (user_id, username, first_name, source),
        )

    async def get_source(self, user_id: int) -> str:
        row = await self._fetchone("SELECT source FROM users WHERE user_id = ?", (user_id,))
        return row["source"] if row else "direct"

    # ---------- events ----------

    async def log_event(self, user_id: int, event: str, payload: str | None = None) -> None:
        await self._execute(
            "INSERT INTO events (user_id, event, payload) VALUES (?, ?, ?)",
            (user_id, event, payload),
        )

    # ---------- quiz ----------

    async def start_quiz(self, user_id: int, zone: str) -> int:
        return await self._execute(
            "INSERT INTO quiz_results (user_id, zone) VALUES (?, ?)", (user_id, zone)
        )

    async def finish_quiz(
        self, result_id: int, risk_score: int, risk_level: str, answers: list[int]
    ) -> None:
        await self._execute(
            """
            UPDATE quiz_results
            SET risk_score = ?, risk_level = ?, answers = ?, finished_at = datetime('now')
            WHERE id = ?
            """,
            (risk_score, risk_level, json.dumps(answers), result_id),
        )

    async def get_quiz_result(self, result_id: int, user_id: int) -> aiosqlite.Row | None:
        return await self._fetchone(
            "SELECT * FROM quiz_results WHERE id = ? AND user_id = ?", (result_id, user_id)
        )

    # ---------- leads ----------

    async def add_lead(
        self,
        user_id: int,
        username: str | None,
        zone: str | None,
        risk_score: int | None,
        text: str,
    ) -> int:
        return await self._execute(
            """
            INSERT INTO leads (user_id, username, zone, risk_score, text)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, username, zone, risk_score, text),
        )

    async def count_recent_leads(self, user_id: int) -> int:
        return await self._scalar(
            "SELECT COUNT(*) FROM leads "
            "WHERE user_id = ? AND created_at >= datetime('now', '-1 day')",
            (user_id,),
        )

    # ---------- admin ----------

    async def get_stats(self) -> dict[str, Any]:
        users_total = await self._scalar("SELECT COUNT(*) FROM users")
        users_day = await self._scalar(
            "SELECT COUNT(*) FROM users WHERE created_at >= datetime('now', '-1 day')"
        )
        users_week = await self._scalar(
            "SELECT COUNT(*) FROM users WHERE created_at >= datetime('now', '-7 days')"
        )
        sources = await self._fetchall(
            """
            SELECT u.source,
                   COUNT(*) AS users,
                   SUM(EXISTS(SELECT 1 FROM quiz_results q
                              WHERE q.user_id = u.user_id AND q.finished_at IS NOT NULL)) AS finished,
                   SUM(EXISTS(SELECT 1 FROM leads l WHERE l.user_id = u.user_id)) AS leads
            FROM users u
            GROUP BY u.source
            ORDER BY users DESC, u.source
            LIMIT 10
            """
        )
        started = await self._scalar("SELECT COUNT(DISTINCT user_id) FROM quiz_results")
        finished = await self._scalar(
            "SELECT COUNT(DISTINCT user_id) FROM quiz_results WHERE finished_at IS NOT NULL"
        )
        zones = await self._fetchall(
            """
            SELECT zone, COUNT(*) AS started, COUNT(finished_at) AS finished
            FROM quiz_results
            GROUP BY zone
            ORDER BY started DESC
            """
        )
        clicks = await self._fetchall(
            """
            SELECT event, COUNT(*) AS total, COUNT(DISTINCT user_id) AS users
            FROM events
            GROUP BY event
            """
        )
        subscribed = await self._scalar(
            "SELECT COUNT(DISTINCT user_id) FROM events "
            "WHERE event = 'subscription_check' AND payload = 'member'"
        )
        leads_total = await self._scalar("SELECT COUNT(*) FROM leads")
        leads_day = await self._scalar(
            "SELECT COUNT(*) FROM leads WHERE created_at >= datetime('now', '-1 day')"
        )
        return {
            "users_total": users_total,
            "users_day": users_day,
            "users_week": users_week,
            "sources": sources,
            "quiz_started": started,
            "quiz_finished": finished,
            "zones": zones,
            "events": {row["event"]: (row["total"], row["users"]) for row in clicks},
            "subscribed": subscribed,
            "leads_total": leads_total,
            "leads_day": leads_day,
        }

    async def export_users(self) -> list[aiosqlite.Row]:
        return await self._fetchall(
            """
            SELECT u.user_id, u.username, u.first_name, u.source, u.created_at, u.last_seen_at,
                   (SELECT COUNT(*) FROM quiz_results q WHERE q.user_id = u.user_id)
                       AS quiz_started,
                   (SELECT COUNT(q.finished_at) FROM quiz_results q WHERE q.user_id = u.user_id)
                       AS quiz_finished,
                   (SELECT q.zone FROM quiz_results q WHERE q.user_id = u.user_id
                    ORDER BY q.id DESC LIMIT 1) AS last_zone,
                   (SELECT q.risk_score FROM quiz_results q
                    WHERE q.user_id = u.user_id AND q.finished_at IS NOT NULL
                    ORDER BY q.id DESC LIMIT 1) AS last_risk_score,
                   (SELECT COUNT(*) FROM events e
                    WHERE e.user_id = u.user_id AND e.event = 'click_channel') AS channel_clicks,
                   (SELECT COUNT(*) FROM events e
                    WHERE e.user_id = u.user_id AND e.event = 'click_partner') AS partner_clicks,
                   (SELECT COUNT(*) FROM leads l WHERE l.user_id = u.user_id) AS leads
            FROM users u
            ORDER BY u.created_at
            """
        )

    async def export_leads(self) -> list[aiosqlite.Row]:
        return await self._fetchall(
            """
            SELECT l.id, l.created_at, l.user_id, l.username, u.source,
                   l.zone, l.risk_score, l.text
            FROM leads l
            LEFT JOIN users u ON u.user_id = l.user_id
            ORDER BY l.id
            """
        )
