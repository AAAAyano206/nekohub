import time

from nekohub.db import SCHEMA_VERSION, connect, migrate, now


def test_migrate_creates_schema(tmp_path):
    conn = connect(tmp_path / "test.db")
    try:
        version = migrate(conn)
        assert version == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"metrics", "rules", "alerts", "snapshots", "meta"} <= tables
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = connect(tmp_path / "test.db")
    try:
        assert migrate(conn) == SCHEMA_VERSION
        assert migrate(conn) == SCHEMA_VERSION
    finally:
        conn.close()


def test_now_is_utc_isoformat():
    text = now()
    assert text.endswith("Z") or "+00:00" in text
    time.strptime(text[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
