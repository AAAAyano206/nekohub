"""SQLite 存储：指标、规则、告警、快照、探测器、样本与设置。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 3

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     REAL    NOT NULL,
    kind   TEXT    NOT NULL,
    value  REAL    NOT NULL,
    labels TEXT    NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_metrics_kind_ts ON metrics(kind, ts);
CREATE TABLE IF NOT EXISTS rules (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL,
    metric         TEXT    NOT NULL,
    op             TEXT    NOT NULL,
    threshold      REAL    NOT NULL,
    window_seconds INTEGER NOT NULL DEFAULT 60,
    enabled        INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id    INTEGER,
    rule_name  TEXT    NOT NULL,
    metric     TEXT    NOT NULL,
    value      REAL    NOT NULL,
    threshold  REAL    NOT NULL,
    op         TEXT    NOT NULL,
    fired_at   TEXT    NOT NULL,
    message    TEXT    NOT NULL,
    acked      INTEGER NOT NULL DEFAULT 0,
    acked_at   TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT    NOT NULL,
    data       TEXT    NOT NULL
);
"""


SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS probes (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL,
    url              TEXT    NOT NULL,
    method           TEXT    NOT NULL DEFAULT 'GET',
    expect_status    INTEGER,
    interval_seconds INTEGER NOT NULL DEFAULT 30,
    timeout          INTEGER NOT NULL DEFAULT 5,
    enabled          INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS probe_samples (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    probe_id   INTEGER NOT NULL,
    ts         REAL    NOT NULL,
    status     INTEGER,
    ok         INTEGER NOT NULL,
    latency_ms REAL    NOT NULL DEFAULT 0,
    error      TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_probe_samples_probe_ts ON probe_samples(probe_id, ts);
"""


SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _get_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row["value"]) if row else 0


def migrate(conn: sqlite3.Connection, target: int = SCHEMA_VERSION) -> int:
    """按版本增量迁移，返回最终版本。"""
    version = _get_version(conn)
    if version >= target:
        return version
    if version < 1:
        conn.executescript(SCHEMA_V1)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version','1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'"
        )
        version = 1
    if version < 2:
        conn.executescript(SCHEMA_V2)
        conn.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
        version = 2
    if version < 3:
        conn.executescript(SCHEMA_V3)
        conn.execute("UPDATE meta SET value='3' WHERE key='schema_version'")
        version = 3
    return version
