import aiosqlite
import logging
from config import Config

logger = logging.getLogger(__name__)
config = Config()
DB = config.DB_PATH


async def init_db():
    async with aiosqlite.connect(DB) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                tg_id       INTEGER PRIMARY KEY,
                username    TEXT,
                full_name   TEXT,
                is_admin    INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS stacks (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                name                TEXT UNIQUE NOT NULL,
                min_approvals       INTEGER DEFAULT 2,
                reminder_interval_h INTEGER DEFAULT 4,
                reminder_max        INTEGER DEFAULT 3,
                quiet_start         INTEGER DEFAULT 22,
                quiet_end           INTEGER DEFAULT 9
            );

            CREATE TABLE IF NOT EXISTS user_stacks (
                user_id     INTEGER REFERENCES users(tg_id),
                stack_id    INTEGER REFERENCES stacks(id),
                PRIMARY KEY (user_id, stack_id)
            );

            CREATE TABLE IF NOT EXISTS review_requests (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                author_id        INTEGER REFERENCES users(tg_id),
                stack_id         INTEGER REFERENCES stacks(id),
                pr_url           TEXT NOT NULL,
                description      TEXT,
                release_date     TEXT,
                status           TEXT DEFAULT 'open',
                group_message_id INTEGER,
                approvals_count  INTEGER DEFAULT 0,
                created_at       TEXT DEFAULT (datetime('now')),
                updated_at       TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS review_assignments (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id      INTEGER REFERENCES review_requests(id),
                reviewer_id     INTEGER REFERENCES users(tg_id),
                status          TEXT DEFAULT 'pending',
                comment         TEXT,
                reminder_count  INTEGER DEFAULT 0,
                last_reminded   TEXT,
                updated_at      TEXT DEFAULT (datetime('now'))
            );

            -- Слоты релизов привязаны к стеку
            CREATE TABLE IF NOT EXISTS release_slots (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                stack_id   INTEGER NOT NULL REFERENCES stacks(id) ON DELETE CASCADE,
                weekday    INTEGER NOT NULL,
                label      TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(stack_id, weekday)
            );
        """)
        await db.commit()
        logger.info("Database initialized")


async def fetchone(query: str, params=()) -> dict | None:
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def fetchall(query: str, params=()) -> list[dict]:
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def execute(query: str, params=()) -> int:
    async with aiosqlite.connect(DB) as db:
        async with db.execute(query, params) as cur:
            await db.commit()
            return cur.lastrowid
