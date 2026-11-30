"""服务探测：按间隔请求 URL，记录状态码、延迟与失败原因。"""

from __future__ import annotations

import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

from .db import now


def probe_once(url: str, method: str = "GET", timeout: int = 5) -> Dict:
    """请求一次，返回 {status, ok, latency_ms, error}。"""
    started = time.perf_counter()
    try:
        req = urllib.request.Request(url, method=method.upper())
        with urllib.request.urlopen(req, timeout=timeout) as res:
            latency = (time.perf_counter() - started) * 1000
            return {"status": res.status, "ok": 200 <= res.status < 400,
                    "latency_ms": round(latency, 1), "error": ""}
    except urllib.error.HTTPError as exc:
        latency = (time.perf_counter() - started) * 1000
        return {"status": exc.code, "ok": False, "latency_ms": round(latency, 1),
                "error": f"HTTP {exc.code}"}
    except (urllib.error.URLError, OSError) as exc:
        latency = (time.perf_counter() - started) * 1000
        return {"status": 0, "ok": False, "latency_ms": round(latency, 1),
                "error": str(getattr(exc, "reason", exc))}


def add_probe(
    db_path: Path,
    name: str,
    url: str,
    interval_seconds: int = 30,
    timeout: int = 5,
    method: str = "GET",
    expect_status: Optional[int] = None,
) -> Dict:
    from .errors import BadRequest

    if not name.strip():
        raise BadRequest("探测器名不能为空")
    if not url.startswith(("http://", "https://")):
        raise BadRequest("探测地址必须是 http(s):// 开头")
    if not 1 <= int(interval_seconds) <= 86400:
        raise BadRequest("探测间隔必须在 1-86400 秒之间")
    if not 1 <= int(timeout) <= 300:
        raise BadRequest("超时必须在 1-300 秒之间")
    from .db import connect, migrate

    conn = connect(db_path)
    try:
        migrate(conn)
        cursor = conn.execute(
            "INSERT INTO probes(name, url, method, expect_status, interval_seconds, timeout, "
            "enabled, created_at) VALUES(?,?,?,?,?,?,1,?)",
            (name.strip(), url.strip(), method.upper(), expect_status, int(interval_seconds),
             int(timeout), now()),
        )
        return {"id": cursor.lastrowid}
    finally:
        conn.close()


class ProbeRunner:
    """后台线程：每 interval 秒把所有启用的探测器跑一遍并写样本。"""

    def __init__(self, db_path: Path, interval: int = 30, timeout: int = 5):
        self.db_path = Path(db_path)
        self.interval = max(1, int(interval))
        self.timeout = max(1, int(timeout))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.conn: Optional[sqlite3.Connection] = None

    def _conn(self) -> sqlite3.Connection:
        from .db import connect, migrate

        if self.conn is None:
            self.conn = connect(self.db_path)
            migrate(self.conn)
        return self.conn

    def _probes(self) -> List[sqlite3.Row]:
        return self._conn().execute(
            "SELECT id, name, url, method, interval_seconds, timeout FROM probes WHERE enabled=1"
        ).fetchall()

    def _record(self, probe_row: sqlite3.Row, result: Dict) -> None:
        conn = self._conn()
        conn.execute(
            "INSERT INTO probe_samples(probe_id, ts, status, ok, latency_ms, error) "
            "VALUES(?,?,?,?,?,?)",
            (
                probe_row["id"],
                time.time(),
                result["status"],
                1 if result["ok"] else 0,
                result["latency_ms"],
                result["error"],
            ),
        )

    def run_once(self) -> int:
        count = 0
        for probe in self._probes():
            result = probe_once(probe["url"], probe["method"], probe["timeout"])
            self._record(probe, result)
            count += 1
        return count

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="neko-probes", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # pragma: no cover
                print(f"探测失败：{exc}")
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None


def recent_samples(conn: sqlite3.Connection, probe_id: int, limit: int = 20) -> List[Dict]:
    rows = conn.execute(
        "SELECT ts, status, ok, latency_ms, error FROM probe_samples "
        "WHERE probe_id=? ORDER BY ts DESC LIMIT ?",
        (probe_id, limit),
    ).fetchall()
    return [dict(row) for row in reversed(rows)]
