import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from nekohub.api import App, make_server
from nekohub.collectors import Collector
from nekohub.config import Config
from nekohub.db import connect, migrate


@pytest.fixture()
def server(data_dir):
    config = Config(data_dir)
    config.save()
    collector = Collector(config.db_path, interval=1)
    collector.sample_once()
    app = App(data_dir, config, collector)
    srv = make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, app
    srv.shutdown()
    srv.server_close()


def base(srv):
    return f"http://127.0.0.1:{srv.server_address[1]}"


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as res:
        return res.status, json.loads(res.read())


def post_json(url, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as res:
        return res.status, json.loads(res.read())


def test_health(server):
    srv, _ = server
    status, data = get_json(base(srv) + "/api/v1/health")
    assert status == 200 and data["ok"]


def test_dashboard_has_values(server):
    srv, _ = server
    status, data = get_json(base(srv) + "/api/v1/dashboard")
    assert status == 200
    assert "values" in data and "cpu_percent" in data["values"]
    assert "history" in data


def test_rules_crud(server):
    srv, _ = server
    status, created = post_json(
        base(srv) + "/api/v1/rules",
        {"name": "内存高", "metric": "mem_used_percent", "op": ">", "threshold": 90, "window_seconds": 30},
    )
    assert status == 201 and created["id"]
    status, data = get_json(base(srv) + "/api/v1/rules")
    assert any(r["name"] == "内存高" for r in data["rules"])
    rule_id = created["id"]
    with urllib.request.urlopen(
        urllib.request.Request(base(srv) + f"/api/v1/rules/{rule_id}/toggle", method="POST"), timeout=10
    ) as res:
        assert res.status == 200
    with urllib.request.urlopen(
        urllib.request.Request(base(srv) + f"/api/v1/rules/{rule_id}", method="DELETE"), timeout=10
    ) as res:
        assert res.status == 200
    status, data = get_json(base(srv) + "/api/v1/rules")
    assert not any(r["id"] == rule_id for r in data["rules"])


def test_snapshots(server):
    srv, _ = server
    status, created = post_json(base(srv) + "/api/v1/snapshots", {})
    assert status == 201 and created["id"]
    status, data = get_json(base(srv) + "/api/v1/snapshots")
    assert any(s["id"] == created["id"] for s in data["snapshots"])


def test_alerts_ack(server):
    srv, app = server
    conn = connect(app.db_path)
    migrate(conn)
    try:
        conn.execute(
            "INSERT INTO alerts(rule_id, rule_name, metric, value, threshold, op, fired_at, message) "
            "VALUES(NULL, '测试', 'cpu_percent', 99, 80, '>', '2026-01-01T00:00:00Z', '测试告警')"
        )
        alert_id = conn.execute("SELECT MAX(id) id FROM alerts").fetchone()["id"]
    finally:
        conn.close()
    with urllib.request.urlopen(
        urllib.request.Request(base(srv) + f"/api/v1/alerts/{alert_id}/ack", method="POST"), timeout=10
    ) as res:
        assert res.status == 200
    status, data = get_json(base(srv) + "/api/v1/alerts")
    row = next(a for a in data["alerts"] if a["id"] == alert_id)
    assert row["acked"] == 1


def test_console_page(server):
    srv, _ = server
    with urllib.request.urlopen(base(srv) + "/", timeout=10) as res:
        html = res.read().decode("utf-8")
    assert "Neko Watch" in html


def test_unknown_api_returns_json_error(server):
    srv, _ = server
    try:
        urllib.request.urlopen(base(srv) + "/api/v1/nope", timeout=10)
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
        body = json.loads(exc.read())
        assert body["error"]["code"] == "not_found"
    else:
        raise AssertionError("应该 404")


def test_probes_crud(server):
    srv, _ = server
    status, created = post_json(
        base(srv) + "/api/v1/probes",
        {"name": "本地坏服务", "url": "http://127.0.0.1:1/", "interval_seconds": 30, "timeout": 1},
    )
    assert status == 201 and created["id"]
    status, data = get_json(base(srv) + "/api/v1/probes")
    probe = next(p for p in data["probes"] if p["id"] == created["id"])
    assert probe["name"] == "本地坏服务"
    assert probe["samples"] == []
    probe_id = created["id"]
    with urllib.request.urlopen(
        urllib.request.Request(base(srv) + f"/api/v1/probes/{probe_id}/toggle", method="POST"), timeout=10
    ) as res:
        assert res.status == 200
    with urllib.request.urlopen(
        urllib.request.Request(base(srv) + f"/api/v1/probes/{probe_id}", method="DELETE"), timeout=10
    ) as res:
        assert res.status == 200
    status, data = get_json(base(srv) + "/api/v1/probes")
    assert not any(p["id"] == probe_id for p in data["probes"])


def test_notify_config_and_test(server):
    srv, _ = server
    status, created = post_json(
        base(srv) + "/api/v1/notify", {"desktop": False, "webhook": "http://127.0.0.1:1/hook"}
    )
    assert status == 200
    status, data = get_json(base(srv) + "/api/v1/notify")
    assert data["desktop"] is False
    assert data["webhook"] == "http://127.0.0.1:1/hook"
    status, data = post_json(base(srv) + "/api/v1/notify/test", {})
    assert status == 200 and "results" in data


def test_report_and_insights(server):
    srv, _ = server
    status, data = get_json(base(srv) + "/api/v1/report?hours=24")
    assert status == 200
    assert "insights" in data and "latest" in data
    status, data = get_json(base(srv) + "/api/v1/insights?hours=1")
    assert status == 200
    assert "verdict" in data
