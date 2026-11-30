import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nekohub.db import connect, migrate
from nekohub.notify import Notifier, _escape_applescript


def _local_webhook():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            received.append(json.loads(self.rfile.read(length)))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, received


def test_settings_defaults(tmp_path):
    db = tmp_path / "watch.db"
    notifier = Notifier(db)
    assert notifier.desktop_enabled() is True
    assert notifier.webhook_url() == ""
    notifier.set_setting("notify_desktop", "0")
    notifier.set_setting("notify_webhook", "http://127.0.0.1:1/hook")
    assert notifier.desktop_enabled() is False
    assert notifier.webhook_url() == "http://127.0.0.1:1/hook"


def test_webhook_posts_payload(tmp_path):
    srv, received = _local_webhook()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
        notifier = Notifier(tmp_path / "watch.db")
        ok, detail = notifier.send_webhook(url, {"message": "hi", "alert": {"x": 1}})
        assert ok
        assert received[0]["message"] == "hi"
        assert received[0]["alert"]["x"] == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_notify_alerts_uses_enabled_channels(tmp_path):
    srv, received = _local_webhook()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
        notifier = Notifier(tmp_path / "watch.db")
        notifier.set_setting("notify_desktop", "0")
        notifier.set_setting("notify_webhook", url)
        results = notifier.notify_alerts(
            [{"rule_name": "cpu", "message": "cpu 高", "fired_at": "2026-01-01T00:00:00Z"}]
        )
        assert any(r["channel"] == "webhook" and r["ok"] for r in results)
        assert received and received[0]["message"] == "cpu 高"
    finally:
        srv.shutdown()
        srv.server_close()


def test_escape_applescript():
    assert _escape_applescript('a"b') == 'a\\"b'
    assert _escape_applescript("a\\b") == "a\\\\b"


def test_alert_notified_end_to_end(tmp_path):
    """规则触发后走通道：用 webhook 验证 notify_alerts 能收到整条告警。"""
    from nekohub.rules import RuleEngine, add_rule
    import time

    db = tmp_path / "watch.db"
    add_rule(db, "cpu 高", "cpu_percent", ">", 80, window_seconds=30)
    conn = connect(db)
    migrate(conn)
    try:
        ts = time.time()
        for i in range(2):
            conn.execute(
                "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                (ts, "cpu_percent", 99, "{}"),
            )
    finally:
        conn.close()
    engine = RuleEngine(db, cooldown=0)
    fired = engine.evaluate_all()
    assert len(fired) == 1
    srv, received = _local_webhook()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
        notifier = Notifier(db)
        notifier.set_setting("notify_desktop", "0")
        notifier.set_setting("notify_webhook", url)
        results = notifier.notify_alerts(fired)
        assert results[0]["ok"]
        assert received[0]["alert"]["rule_name"] == "cpu 高"
    finally:
        srv.shutdown()
        srv.server_close()
