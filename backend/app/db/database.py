import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from app.core.config import settings

LOCAL_DB = Path(__file__).resolve().parents[2] / "local.db"

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY DEFAULT (gen_random_uuid()),
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    phone TEXT,
    email_verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pending_registrations (
    id TEXT PRIMARY KEY DEFAULT (gen_random_uuid()),
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    phone TEXT,
    otp_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


sqlite3.register_adapter(
    datetime,
    lambda value: value.astimezone(timezone.utc).isoformat(),
)


def get_connection():
    if settings.DATABASE_URL:
        return psycopg.connect(settings.DATABASE_URL)
    return _sqlite_connection()


def as_datetime(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    if isinstance(value, str) and value.strip():
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    return value


def _sqlite_connection():
    conn = sqlite3.connect(LOCAL_DB)
    conn.row_factory = sqlite3.Row
    conn.create_function("gen_random_uuid", 0, lambda: str(uuid.uuid4()))
    wrapped = _SqliteConnection(conn)
    wrapped._ensure_auth_tables()
    return wrapped


class _SqliteConnection:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return _SqliteCursor(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()

    def _ensure_auth_tables(self):
        cursor = self.cursor()
        for statement in AUTH_SCHEMA.split(";"):
            statement = statement.strip()
            if statement:
                cursor.execute(statement)
        self.commit()


class _SqliteCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._cursor.close()

    def execute(self, sql, params=None):
        adapted = _adapt_sql(sql)
        if params is None:
            self._cursor.execute(adapted)
        else:
            self._cursor.execute(adapted, params)
        return self

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is None:
            return None
        return tuple(row)

    def fetchall(self):
        return [tuple(row) for row in self._cursor.fetchall()]


def _adapt_sql(sql):
    adapted = sql.replace("%s", "?")
    adapted = re.sub(r"\bTIMESTAMPTZ\b", "TEXT", adapted, flags=re.IGNORECASE)
    adapted = re.sub(r"\bUUID\b", "TEXT", adapted, flags=re.IGNORECASE)
    adapted = re.sub(r"\bBOOLEAN\b", "INTEGER", adapted, flags=re.IGNORECASE)
    adapted = re.sub(r"\bNOW\(\)", "CURRENT_TIMESTAMP", adapted, flags=re.IGNORECASE)
    adapted = re.sub(
        r"\bDEFAULT\s+gen_random_uuid\(\)",
        "DEFAULT (gen_random_uuid())",
        adapted,
        flags=re.IGNORECASE,
    )
    adapted = re.sub(r"NULL::text", "NULL", adapted, flags=re.IGNORECASE)
    adapted = re.sub(
        r"\bleft\(([^,]+),\s*(\d+)\)",
        r"substr(\1, 1, \2)",
        adapted,
        flags=re.IGNORECASE,
    )
    adapted = re.sub(
        r"\bchar_length\(([^)]+)\)",
        r"length(\1)",
        adapted,
        flags=re.IGNORECASE,
    )
    return adapted
