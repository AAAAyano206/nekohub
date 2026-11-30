from nekohub.collectors import (
    Collector,
    collect_once,
    human_duration,
    human_size,
    parse_size,
    trim,
)


def test_trim():
    assert trim(1.234, 1) == 1.2
    assert trim(1.25, 1) == 1.2
    assert trim(1.26, 1) == 1.3


def test_parse_size():
    assert parse_size("494G") == 494 * 1024**3
    assert parse_size("9.0M") == 9.0 * 1024**2
    assert parse_size("512") == 512
    assert parse_size("") == 0


def test_human_size():
    assert human_size(1024) == "1.0 KB"
    assert human_size(1536) == "1.5 KB"
    assert human_size(0) == "0 B"


def test_human_duration():
    assert human_duration(90) == "1 分"
    assert human_duration(3700) == "1 小时 1 分"
    assert human_duration(90000) == "1 天 1 小时"


def test_collect_once_has_core_metrics():
    data = collect_once()
    for key in (
        "cpu_percent",
        "mem_used_percent",
        "disk_used_percent",
        "load1",
        "uptime_seconds",
        "proc_count",
    ):
        assert key in data, key
        assert data[key] >= 0


def test_collector_writes_rows(tmp_path):
    collector = Collector(tmp_path / "watch.db", interval=1)
    try:
        values = collector.sample_once()
    finally:
        collector.conn.close()
    assert "cpu_percent" in values
    conn = None
    try:
        from nekohub.db import connect

        conn = connect(tmp_path / "watch.db")
        count = conn.execute("SELECT COUNT(*) c FROM metrics").fetchone()["c"]
        assert count >= 6
    finally:
        if conn is not None:
            conn.close()
