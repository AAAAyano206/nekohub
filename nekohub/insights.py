"""洞察与报告：把一段时间内的指标聚合成能直接看懂的结论。"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


def _window_series(conn: sqlite3.Connection, kind: str, since: float) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT ts, value FROM metrics WHERE kind=? AND ts>=? ORDER BY ts", (kind, since)
    ).fetchall()


def _summary(values: List[float]) -> Dict[str, float]:
    if not values:
        return {"avg": 0.0, "max": 0.0, "min": 0.0, "samples": 0}
    return {
        "avg": round(sum(values) / len(values), 1),
        "max": round(max(values), 1),
        "min": round(min(values), 1),
        "samples": len(values),
    }


def _busiest_hour(points: List[sqlite3.Row]) -> Optional[Dict]:
    buckets: Dict[int, List[float]] = {}
    for row in points:
        hour = datetime.fromtimestamp(row["ts"], timezone.utc).hour
        buckets.setdefault(hour, []).append(row["value"])
    if not buckets:
        return None
    hour, values = max(buckets.items(), key=lambda item: sum(item[1]) / len(item[1]))
    return {"hour": hour, "avg": round(sum(values) / len(values), 1)}


def analyze(db_path: Path, window_hours: float = 24.0) -> Dict:
    from .db import connect, migrate

    conn = connect(db_path)
    try:
        migrate(conn)
        since = time.time() - window_hours * 3600
        cpu = _window_series(conn, "cpu_percent", since)
        mem = _window_series(conn, "mem_used_percent", since)
        disk = _window_series(conn, "disk_used_percent", since)
        load = _window_series(conn, "load1", since)

        since_iso = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        alerts = conn.execute(
            "SELECT rule_name, COUNT(*) c FROM alerts WHERE fired_at>=? GROUP BY rule_name",
            (since_iso,),
        ).fetchall()
        alert_total = sum(row["c"] for row in alerts)

        probe_total = conn.execute(
            "SELECT COUNT(*) c FROM probe_samples WHERE ts>=?", (since,)
        ).fetchone()["c"]
        probe_ok = conn.execute(
            "SELECT COUNT(*) c FROM probe_samples WHERE ts>=? AND ok=1", (since,)
        ).fetchone()["c"]

        cpu_stats = _summary([row["value"] for row in cpu])
        peak = _busiest_hour(cpu)
        verdict = _verdict(cpu_stats, alert_total, probe_total, probe_ok)

        return {
            "window_hours": window_hours,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "cpu": cpu_stats,
            "memory": _summary([row["value"] for row in mem]),
            "disk": _summary([row["value"] for row in disk]),
            "load": _summary([row["value"] for row in load]),
            "busiest_hour": peak,
            "alerts": {"total": alert_total, "by_rule": {row["rule_name"]: row["c"] for row in alerts}},
            "probes": {
                "total": probe_total,
                "ok": probe_ok,
                "success_rate": round(probe_ok / probe_total * 100, 1) if probe_total else None,
            },
            "verdict": verdict,
        }
    finally:
        conn.close()


def _verdict(cpu: Dict, alerts: int, probe_total: int, probe_ok: int) -> str:
    parts = [f"过去一段时间 CPU 平均 {cpu['avg']:g}%，峰值 {cpu['max']:g}%"]
    if alerts:
        parts.append(f"有 {alerts} 条告警")
    else:
        parts.append("没有告警")
    if probe_total:
        rate = probe_ok / probe_total * 100
        parts.append(f"探测成功率 {rate:.0f}%")
    return "，".join(parts) + "。"


def build_report(db_path: Path, window_hours: float = 24.0) -> Dict:
    from .db import connect, migrate

    conn = connect(db_path)
    try:
        migrate(conn)
        latest = {}
        for row in conn.execute(
            "SELECT kind, value FROM metrics WHERE id IN "
            "(SELECT MAX(id) FROM metrics GROUP BY kind)"
        ).fetchall():
            latest[row["kind"]] = row["value"]
        rules = [dict(row) for row in conn.execute("SELECT * FROM rules ORDER BY id").fetchall()]
        alerts = [
            dict(row)
            for row in conn.execute(
                "SELECT rule_name, message, fired_at, acked FROM alerts ORDER BY id DESC LIMIT 20"
            ).fetchall()
        ]
        probes = []
        for row in conn.execute("SELECT id, name, url, enabled FROM probes ORDER BY id").fetchall():
            last = conn.execute(
                "SELECT ok, latency_ms, status FROM probe_samples WHERE probe_id=? "
                "ORDER BY ts DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            probes.append({
                "name": row["name"],
                "url": row["url"],
                "enabled": bool(row["enabled"]),
                "last": dict(last) if last else None,
            })
    finally:
        conn.close()
    return {
        "window_hours": window_hours,
        "insights": analyze(db_path, window_hours),
        "latest": latest,
        "rules": rules,
        "alerts": alerts,
        "probes": probes,
    }
