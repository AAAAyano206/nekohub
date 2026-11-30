import sqlite3
from pathlib import Path

from nekohub.db import connect, migrate, now
from nekohub.insights import analyze, build_report


def seed(db_path: Path):
    conn = connect(db_path)
    migrate(conn)
    import time

    base = time.time() - 3600
    for index in range(5):
        conn.execute(
            "INSERT INTO metrics (ts, kind, value, labels) VALUES (?, 'cpu_percent', ?, '{}')",
            (base + index * 60, 10.0 + index * 10),
        )
        conn.execute(
            "INSERT INTO metrics (ts, kind, value, labels) VALUES (?, 'mem_used_percent', ?, '{}')",
            (base + index * 60, 70.0),
        )
    conn.execute(
        "INSERT INTO alerts (rule_name, metric, value, threshold, op, fired_at, message, acked) "
        "VALUES ('CPU 过高', 'cpu_percent', 60, 50, '>', ?, 'CPU 过高', 0)",
        (now(),),
    )
    conn.commit()
    conn.close()


def test_analyze_summary(data_dir):
    seed(data_dir / "nekohub.db")
    data = analyze(data_dir / "nekohub.db", 24)
    assert data["cpu"]["samples"] == 5
    assert data["cpu"]["max"] == 50.0
    assert data["cpu"]["avg"] == 30.0
    assert data["memory"]["avg"] == 70.0
    assert data["alerts"]["total"] == 1
    assert "CPU 平均" in data["verdict"]
    assert data["probes"]["total"] == 0


def test_analyze_empty(data_dir):
    data = analyze(data_dir / "nekohub.db", 24)
    assert data["cpu"]["samples"] == 0
    assert data["busiest_hour"] is None
    assert "没有告警" in data["verdict"]


def test_build_report(data_dir):
    seed(data_dir / "nekohub.db")
    report = build_report(data_dir / "nekohub.db", 24)
    assert report["window_hours"] == 24
    assert report["latest"]["cpu_percent"] == 50.0
    assert report["insights"]["cpu"]["samples"] == 5
    assert len(report["alerts"]) == 1
