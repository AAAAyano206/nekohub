"""Neko Watch 的 HTTP 服务（标准库，零依赖）。"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from .config import Config
from .db import connect, migrate, now
from .errors import BadRequest, NekoError, NotFound
from .rules import RuleEngine, add_rule
from . import __version__
from .collectors import Collector, human_duration, human_size
from .insights import analyze, build_report

MIME = {"html": "text/html; charset=utf-8", "json": "application/json; charset=utf-8"}

_ENGINE: Optional[RuleEngine] = None


def engine_for(data_dir: Path) -> RuleEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = RuleEngine(data_dir / "nekohub.db")
    return _ENGINE


class App:
    def __init__(self, data_dir: Path, config: Config, collector: Collector):
        self.data_dir = Path(data_dir)
        self.config = config
        self.collector = collector
        self.lock = threading.RLock()
        self.static_dir = Path(__file__).parent / "static"

    @property
    def db_path(self) -> Path:
        return self.config.db_path

    def latest(self) -> Dict[str, float]:
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT kind, value FROM metrics WHERE id IN "
                "(SELECT MAX(id) FROM metrics GROUP BY kind)"
            ).fetchall()
            return {row["kind"]: row["value"] for row in rows}
        finally:
            conn.close()

    def history(self, kind: str, limit: int = 60) -> list:
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT ts, value FROM metrics WHERE kind=? ORDER BY ts DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
            return [{"ts": row["ts"], "value": row["value"]} for row in rows]
        finally:
            conn.close()

    def dashboard(self) -> Dict:
        values = self.latest()
        conn = connect(self.db_path)
        try:
            enabled_rules = conn.execute("SELECT COUNT(*) c FROM rules WHERE enabled=1").fetchone()["c"]
            alert_count = conn.execute(
                "SELECT COUNT(*) c FROM alerts WHERE acked=0"
            ).fetchone()["c"]
            recent_alerts = conn.execute(
                "SELECT id, rule_name, message, fired_at FROM alerts WHERE acked=0 "
                "ORDER BY id DESC LIMIT 5"
            ).fetchall()
            probes = []
            for row in conn.execute("SELECT id, name, url, enabled FROM probes ORDER BY id").fetchall():
                last = conn.execute(
                    "SELECT ts, ok, latency_ms, status, error FROM probe_samples "
                    "WHERE probe_id=? ORDER BY ts DESC LIMIT 1",
                    (row["id"],),
                ).fetchone()
                probes.append({
                    "id": row["id"],
                    "name": row["name"],
                    "url": row["url"],
                    "enabled": bool(row["enabled"]),
                    "last": dict(last) if last else None,
                })
        finally:
            conn.close()
        return {
            "values": values,
            "history": {
                "cpu_percent": self.history("cpu_percent", 60),
                "mem_used_percent": self.history("mem_used_percent", 60),
                "disk_used_percent": self.history("disk_used_percent", 60),
            },
            "rules": enabled_rules,
            "alerts": alert_count,
            "recent_alerts": [dict(row) for row in recent_alerts],
            "probes": probes,
            "generated_at": now(),
        }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NekoWatch"

    # ---- 基础工具 ----
    def _query(self) -> Dict[str, str]:
        parsed = urlparse(self.path)
        return {key: values[-1] for key, values in parse_qs(parsed.query, keep_blank_values=True).items()}

    def _path(self) -> str:
        return unquote(urlparse(self.path).path).rstrip("/") or "/"

    def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _error(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": {"code": code, "message": message}})

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return b""
        if length > 4 * 1024 * 1024:
            raise BadRequest("请求体太大喵")
        return self.rfile.read(length)

    def _token_ok(self) -> bool:
        token = self.app.data_dir / "token"
        if not token.exists():
            return True
        text = token.read_text("utf-8").strip()
        if not text:
            return True
        auth = self.headers.get("X-Neko-Watch-Token") or self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            auth = auth[7:]
        return auth == text

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    # ---- 路由 ----
    def do_GET(self):  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self):  # noqa: N802
        self._dispatch("HEAD")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        try:
            path = self._path()
            if path in ("/", "/index.html"):
                self._send_page()
                return
            if not path.startswith("/api/"):
                raise NotFound("路径不存在喵")
            if path == "/api/v1/health":
                self._send_json(200, {"ok": True, "service": "nekohub", "version": __version__})
                return
            if not self._token_ok():
                self._error(401, "unauthorized", "token 不对喵，控制台右上角设置一下")
                return
            with self.app.lock:
                self._api(method, path)
        except NekoError as exc:
            self._error(exc.status, exc.code, exc.message)
        except Exception as exc:  # pragma: no cover - 兜底
            self._error(500, "internal", f"服务端出错了：{exc}")

    def _send_page(self) -> None:
        html = self.app.static_dir / "index.html"
        if not html.exists():
            raise NotFound("控制台页面缺失")
        text = html.read_text("utf-8")
        token_file = self.app.data_dir / "token"
        if token_file.exists():
            token = token_file.read_text("utf-8").strip()
            client = self.client_address[0]
            if client in ("127.0.0.1", "::1", "localhost") and token:
                text = text.replace("__NEKO_TOKEN__", token)
        body = text.encode("utf-8")
        self._send(200, body, "text/html; charset=utf-8")

    def _hours(self) -> float:
        try:
            return max(1.0, min(720.0, float(self._query().get("hours") or 24)))
        except ValueError:
            raise BadRequest("hours 要是个数字喵")

    def _api(self, method: str, path: str) -> None:
        if path == "/api/v1/report":
            hours = self._hours()
            self._send_json(200, build_report(self.app.db_path, hours))
            return
        if path == "/api/v1/insights":
            hours = self._hours()
            self._send_json(200, analyze(self.app.db_path, hours))
            return
        if path == "/api/v1/dashboard":
            self._send_json(200, self.app.dashboard())
            return
        if path == "/api/v1/history":
            kind = self._query().get("kind") or "cpu_percent"
            limit = int(self._query().get("limit") or 60)
            self._send_json(200, {"kind": kind, "points": self.app.history(kind, limit)})
            return
        if path.startswith("/api/v1/series/"):
            kind = path.rsplit("/", 1)[1]
            self._send_json(200, {"kind": kind, "points": self.app.history(kind, 120)})
            return
        if path == "/api/v1/rules":
            self._rules(method)
            return
        if path.startswith("/api/v1/rules/") and path.endswith("/toggle"):
            rule_id = path.split("/")[4]
            self._toggle_rule(int(rule_id))
            return
        if path.startswith("/api/v1/rules/") and method == "DELETE":
            rule_id = path.split("/")[4]
            self._delete_rule(int(rule_id))
            return
        if path == "/api/v1/alerts":
            self._alerts(method)
            return
        if path.startswith("/api/v1/alerts/") and path.endswith("/ack"):
            alert_id = path.split("/")[4]
            self._ack_alert(int(alert_id))
            return
        if path == "/api/v1/snapshots":
            self._snapshots(method)
            return
        if path == "/api/v1/probes":
            self._probes(method)
            return
        if path.startswith("/api/v1/probes/") and path.endswith("/toggle"):
            probe_id = path.split("/")[4]
            self._toggle_probe(int(probe_id))
            return
        if path.startswith("/api/v1/probes/") and method == "DELETE":
            probe_id = path.split("/")[4]
            self._delete_probe(int(probe_id))
            return
        if path == "/api/v1/notify":
            self._notify(method)
            return
        if path == "/api/v1/notify/test":
            self._notify_test()
            return
        raise NotFound("这个接口还没有喵")

    # ---- 规则 ----
    def _rules(self, method: str) -> None:
        conn = connect(self.app.db_path)
        try:
            if method == "GET":
                rows = conn.execute("SELECT * FROM rules ORDER BY id").fetchall()
                self._send_json(200, {"rules": [dict(row) for row in rows]})
                return
            if method == "POST":
                data = json.loads(self._body() or b"{}")
                try:
                    item = add_rule(
                        self.app.db_path,
                        data.get("name", ""),
                        data.get("metric", ""),
                        data.get("op", ">"),
                        float(data.get("threshold", 0)),
                        int(data.get("window_seconds", 60)),
                    )
                except ValueError as exc:
                    raise BadRequest(str(exc))
                self._send_json(201, item)
                return
            raise NotFound("方法不对喵")
        finally:
            conn.close()

    def _toggle_rule(self, rule_id: int) -> None:
        conn = connect(self.app.db_path)
        try:
            row = conn.execute("SELECT enabled FROM rules WHERE id=?", (rule_id,)).fetchone()
            if not row:
                raise NotFound("规则不存在")
            conn.execute("UPDATE rules SET enabled=? WHERE id=?", (0 if row["enabled"] else 1, rule_id))
            self._send_json(200, {"id": rule_id, "enabled": not row["enabled"]})
        finally:
            conn.close()

    def _delete_rule(self, rule_id: int) -> None:
        conn = connect(self.app.db_path)
        try:
            cursor = conn.execute("DELETE FROM rules WHERE id=?", (rule_id,))
            if cursor.rowcount == 0:
                raise NotFound("规则不存在")
            self._send_json(200, {"deleted": rule_id})
        finally:
            conn.close()

    # ---- 告警 ----
    def _alerts(self, method: str) -> None:
        conn = connect(self.app.db_path)
        try:
            if method == "GET":
                limit = int(self._query().get("limit") or 50)
                rows = conn.execute(
                    "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
                self._send_json(200, {"alerts": [dict(row) for row in rows]})
                return
            raise NotFound("方法不对喵")
        finally:
            conn.close()

    def _ack_alert(self, alert_id: int) -> None:
        conn = connect(self.app.db_path)
        try:
            cursor = conn.execute(
                "UPDATE alerts SET acked=1, acked_at=? WHERE id=?", (now(), alert_id)
            )
            if cursor.rowcount == 0:
                raise NotFound("告警不存在")
            self._send_json(200, {"acked": alert_id})
        finally:
            conn.close()

    # ---- 服务探测 ----
    def _probes(self, method: str) -> None:
        conn = connect(self.app.db_path)
        try:
            if method == "GET":
                rows = conn.execute("SELECT * FROM probes ORDER BY id").fetchall()
                probes = [dict(row) for row in rows]
                for probe in probes:
                    probe["samples"] = [
                        {
                            "ts": sample["ts"],
                            "status": sample["status"],
                            "ok": bool(sample["ok"]),
                            "latency_ms": sample["latency_ms"],
                            "error": sample["error"],
                        }
                        for sample in conn.execute(
                            "SELECT ts, status, ok, latency_ms, error FROM probe_samples "
                            "WHERE probe_id=? ORDER BY ts DESC LIMIT 20",
                            (probe["id"],),
                        ).fetchall()
                    ][::-1]
                self._send_json(200, {"probes": probes})
                return
            if method == "POST":
                data = json.loads(self._body() or b"{}")
                from .probes import add_probe

                try:
                    item = add_probe(
                        self.app.db_path,
                        data.get("name", ""),
                        data.get("url", ""),
                        int(data.get("interval_seconds", 30)),
                        int(data.get("timeout", 5)),
                        data.get("method", "GET"),
                        data.get("expect_status"),
                    )
                except ValueError as exc:
                    raise BadRequest(str(exc))
                self._send_json(201, item)
                return
            raise NotFound("方法不对喵")
        finally:
            conn.close()

    def _toggle_probe(self, probe_id: int) -> None:
        conn = connect(self.app.db_path)
        try:
            row = conn.execute("SELECT enabled FROM probes WHERE id=?", (probe_id,)).fetchone()
            if not row:
                raise NotFound("探测器不存在")
            conn.execute("UPDATE probes SET enabled=? WHERE id=?", (0 if row["enabled"] else 1, probe_id))
            self._send_json(200, {"id": probe_id, "enabled": not row["enabled"]})
        finally:
            conn.close()

    def _delete_probe(self, probe_id: int) -> None:
        conn = connect(self.app.db_path)
        try:
            cursor = conn.execute("DELETE FROM probes WHERE id=?", (probe_id,))
            if cursor.rowcount == 0:
                raise NotFound("探测器不存在")
            conn.execute("DELETE FROM probe_samples WHERE probe_id=?", (probe_id,))
            self._send_json(200, {"deleted": probe_id})
        finally:
            conn.close()

    # ---- 告警通道 ----
    def _notify(self, method: str) -> None:
        from .notify import Notifier

        notifier = Notifier(self.app.db_path)
        if method == "GET":
            settings = notifier.settings()
            self._send_json(200, {
                "desktop": notifier.desktop_enabled(),
                "webhook": notifier.webhook_url(),
                "settings": settings,
            })
            return
        if method == "POST":
            data = json.loads(self._body() or b"{}")
            if "desktop" in data:
                notifier.set_setting("notify_desktop", "1" if data["desktop"] else "0")
            if "webhook" in data:
                notifier.set_setting("notify_webhook", str(data["webhook"]).strip())
            self._send_json(200, {"ok": True})
            return
        raise NotFound("方法不对喵")

    def _notify_test(self) -> None:
        from .notify import Notifier

        notifier = Notifier(self.app.db_path)
        alert = {
            "rule_name": "测试规则",
            "message": "这是一条测试告警喵",
            "fired_at": now(),
        }
        results = notifier.notify_alerts([alert], title="Neko Watch 测试")
        self._send_json(200, {"results": results})

    # ---- 快照 ----
    def _snapshots(self, method: str) -> None:
        conn = connect(self.app.db_path)
        try:
            if method == "GET":
                rows = conn.execute(
                    "SELECT id, created_at, data FROM snapshots ORDER BY id DESC LIMIT 20"
                ).fetchall()
                self._send_json(200, {"snapshots": [dict(row) for row in rows]})
                return
            if method == "POST":
                self.app.collector.sample_once()
                data = json.dumps(self.app.latest(), ensure_ascii=False)
                cursor = conn.execute(
                    "INSERT INTO snapshots(created_at, data) VALUES(?, ?)", (now(), data)
                )
                self._send_json(201, {"id": cursor.lastrowid, "created_at": now()})
                return
            raise NotFound("方法不对喵")
        finally:
            conn.close()


class WatchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, app: App):
        self.app = app
        super().__init__(address, Handler)


def make_server(app: App, host: str = "127.0.0.1", port: int = 0) -> WatchServer:
    return WatchServer((host, port), app)
