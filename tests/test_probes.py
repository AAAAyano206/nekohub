import threading
import time

import pytest

from nekohub.db import connect, migrate
from nekohub.errors import NekoError
from nekohub.probes import ProbeRunner, add_probe, probe_once


def test_probe_once_ok():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        result = probe_once(f"http://127.0.0.1:{srv.server_address[1]}/")
        assert result["ok"] and result["status"] == 200
        assert result["latency_ms"] >= 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_probe_once_failure():
    result = probe_once("http://127.0.0.1:1/", timeout=1)
    assert result["ok"] is False
    assert result["status"] == 0


def test_add_probe_validates_url(tmp_path):
    db = tmp_path / "watch.db"
    with pytest.raises(NekoError):
        add_probe(db, "坏地址", "ftp://x")


def test_runner_records_samples(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        db = tmp_path / "watch.db"
        add_probe(db, "本地", f"http://127.0.0.1:{srv.server_address[1]}/", interval_seconds=5)
        runner = ProbeRunner(db, interval=5)
        assert runner.run_once() == 1
    finally:
        srv.shutdown()
        srv.server_close()
    conn = connect(db)
    try:
        row = conn.execute("SELECT ok, status FROM probe_samples").fetchone()
        assert row["ok"] == 1 and row["status"] == 204
    finally:
        conn.close()


def test_probe_alert_when_all_failed(tmp_path):
    from nekohub.rules import RuleEngine

    db = tmp_path / "watch.db"
    add_probe(db, "坏服务", "http://127.0.0.1:1/", interval_seconds=5, timeout=1)
    runner = ProbeRunner(db, interval=5)
    runner.run_once()
    engine = RuleEngine(db, cooldown=0)
    fired = engine.evaluate_probes()
    assert len(fired) == 1
    assert "坏服务" in fired[0]["message"]


def test_probe_alert_not_repeated_while_still_down(tmp_path):
    """持续失败只报一次，别每 2 分钟刷一条。"""
    from nekohub.rules import RuleEngine

    db = tmp_path / "watch.db"
    add_probe(db, "坏服务", "http://127.0.0.1:1/", interval_seconds=5, timeout=1)
    runner = ProbeRunner(db, interval=5)
    runner.run_once()
    engine = RuleEngine(db, cooldown=0)
    assert len(engine.evaluate_probes()) == 1
    runner.run_once()
    runner.run_once()
    assert engine.evaluate_probes() == []
    engine2 = RuleEngine(db, cooldown=0)  # 重启后也不该重复
    assert engine2.evaluate_probes() == []


def test_probe_alert_fires_again_after_recovery(tmp_path):
    """恢复过（窗口外有正常样本）之后再失败，算新的一次故障，应该再报。"""
    from nekohub.rules import RuleEngine

    db = tmp_path / "watch.db"
    add_probe(db, "坏服务", "http://127.0.0.1:1/", interval_seconds=5, timeout=1)
    t = time.time()
    conn = connect(db)
    try:
        for ts, ok in ((t - 200, 1), (t - 10, 0), (t - 5, 0)):
            conn.execute(
                "INSERT INTO probe_samples(probe_id, ts, status, ok, latency_ms, error) "
                "VALUES(1, ?, ?, ?, 3.0, '')",
                (ts, 200 if ok else 0, ok),
            )
        conn.execute(
            "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
            (t - 300, "probe:1:status", 1.0, "{}"),
        )
    finally:
        conn.close()
    fired = RuleEngine(db, cooldown=0).evaluate_probes()
    assert len(fired) == 1
    assert "最近" in fired[0]["message"]
