import time

from nekohub.db import connect, migrate
from nekohub.rules import RuleEngine, add_rule, describe


def _insert_metric(db_path, kind, value, ts=None):
    conn = connect(db_path)
    migrate(conn)
    try:
        conn.execute(
            "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
            (ts if ts is not None else time.time(), kind, value, "{}"),
        )
    finally:
        conn.close()


def test_add_rule_validates_op(tmp_path):
    db = tmp_path / "watch.db"
    try:
        add_rule(db, "坏规则", "cpu_percent", "%%", 80)
    except ValueError as exc:
        assert "操作符" in str(exc)
    else:
        raise AssertionError("应该拒绝坏操作符")


def test_rule_fires_when_window_all_breach(tmp_path):
    db = tmp_path / "watch.db"
    add_rule(db, "cpu 高", "cpu_percent", ">", 80, window_seconds=60)
    now = time.time()
    for i in range(3):
        _insert_metric(db, "cpu_percent", 95, now - 10 + i)
    engine = RuleEngine(db, cooldown=0)
    fired = engine.evaluate_all()
    assert len(fired) == 1
    assert "cpu 高" in fired[0]["message"]
    conn = connect(db)
    try:
        assert conn.execute("SELECT COUNT(*) c FROM alerts").fetchone()["c"] == 1
        assert conn.execute(
            "SELECT COUNT(*) c FROM metrics WHERE kind='alert:cpu 高'"
        ).fetchone()["c"] == 1
    finally:
        conn.close()


def test_rule_does_not_fire_when_not_all_breach(tmp_path):
    db = tmp_path / "watch.db"
    add_rule(db, "cpu 高", "cpu_percent", ">", 80, window_seconds=60)
    now = time.time()
    _insert_metric(db, "cpu_percent", 95, now - 5)
    _insert_metric(db, "cpu_percent", 30, now - 4)
    engine = RuleEngine(db, cooldown=0)
    assert engine.evaluate_all() == []


def test_rule_cooldown(tmp_path):
    db = tmp_path / "watch.db"
    add_rule(db, "cpu 高", "cpu_percent", ">", 80, window_seconds=60)
    now = time.time()
    for i in range(2):
        _insert_metric(db, "cpu_percent", 99, now)
    engine = RuleEngine(db, cooldown=300)
    assert len(engine.evaluate_all()) == 1
    for i in range(2):
        _insert_metric(db, "cpu_percent", 99, now)
    assert engine.evaluate_all() == []


def test_describe():
    text = describe({"metric": "cpu_percent", "op": ">", "threshold": 85, "window_seconds": 60})
    assert "cpu_percent" in text and "60" in text
