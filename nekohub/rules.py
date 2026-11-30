"""阈值规则引擎：指标越界持续一段时间就记一条告警，冷却期内不重复。

规则形如 ``cpu_percent > 85 持续 60 秒``。窗口内每个样本都越界才算触发。
M2 起同时评估服务探测（状态/延迟）。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional

from .db import now

OPS = (">", ">=", "<", "<=", "==", "!=")


def validate_op(op: str) -> str:
    if op not in OPS:
        raise ValueError(f"不支持的操作符 {op!r}，可用：{', '.join(OPS)}")
    return op


def _breach(value: float, op: str, threshold: float) -> bool:
    if op == ">":
        return value > threshold
    if op == ">=":
        return value >= threshold
    if op == "<":
        return value < threshold
    if op == "<=":
        return value <= threshold
    if op == "==":
        return value == threshold
    if op == "!=":
        return value != threshold
    return False


def describe(rule: Dict) -> str:
    return f"{rule['metric']} {rule['op']} {rule['threshold']:g} 持续 {rule['window_seconds']} 秒"


class RuleEngine:
    def __init__(self, db_path: Path, cooldown: float = 120.0, probes: Optional[list] = None):
        self.db_path = Path(db_path)
        self.cooldown = float(cooldown)
        self.probes = probes or []
        self._last_fired: Dict[object, float] = {}
        self._fired: List[Dict] = []

    def _conn(self) -> sqlite3.Connection:
        from .db import connect

        return connect(self.db_path)

    def _rules(self, conn: sqlite3.Connection) -> List[sqlite3.Row]:
        return conn.execute(
            "SELECT id, name, metric, op, threshold, window_seconds, enabled FROM rules "
            "WHERE enabled=1 ORDER BY id"
        ).fetchall()

    def _window(self, conn: sqlite3.Connection, metric: str, since: float) -> List[float]:
        rows = conn.execute(
            "SELECT value FROM metrics WHERE kind=? AND ts>=? ORDER BY ts", (metric, since)
        ).fetchall()
        return [float(row["value"]) for row in rows]

    def evaluate(self, flush: bool = True) -> List[Dict]:
        """评估所有启用规则，返回新触发的告警（不写回时只返回）。"""
        conn = self._conn()
        try:
            fired: List[Dict] = []
            current = time.time()
            for rule in self._rules(conn):
                window = max(1, int(rule["window_seconds"]))
                values = self._window(conn, rule["metric"], current - window)
                if not values:
                    continue
                if not all(_breach(v, rule["op"], float(rule["threshold"])) for v in values):
                    continue
                last = self._last_fired.get(int(rule["id"]), 0.0)
                if current - last < self.cooldown:
                    continue
                self._last_fired[int(rule["id"])] = current
                value = values[-1]
                message = f"{rule['name']}：{rule['metric']} 当前 {value:g}，超过阈值 {rule['threshold']:g}"
                fired.append(
                    {
                        "rule_id": int(rule["id"]),
                        "rule_name": rule["name"],
                        "metric": rule["metric"],
                        "value": value,
                        "threshold": float(rule["threshold"]),
                        "op": rule["op"],
                        "fired_at": now(),
                        "message": message,
                    }
                )
                conn.execute(
                    "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                    (current, f"alert:{rule['name']}", 1.0, "{}"),
                )
            self._fired.extend(fired)
            if flush and fired:
                self.flush()
            return fired
        finally:
            conn.close()

    def flush(self) -> List[Dict]:
        """把待写入的告警落库。"""
        pending, self._fired = self._fired, []
        if not pending:
            return []
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for item in pending:
                conn.execute(
                    "INSERT INTO alerts(rule_id, rule_name, metric, value, threshold, op, fired_at, message) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        item["rule_id"],
                        item["rule_name"],
                        item["metric"],
                        item["value"],
                        item["threshold"],
                        item["op"],
                        item["fired_at"],
                        item["message"],
                    ),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return pending

    # ---- 服务探测（M2）----
    def _needs_alert(
        self, conn: sqlite3.Connection, key: str, probe_id: int, fine_sql: str
    ) -> bool:
        """同一次故障只报一次：上次告警之后出现过「正常」样本，才允许再报。"""
        last_alert = conn.execute(
            "SELECT MAX(ts) FROM metrics WHERE kind=?", (key,)
        ).fetchone()[0]
        if last_alert is None:
            return True
        last_fine = conn.execute(fine_sql, (probe_id,)).fetchone()[0]
        return last_fine is not None and float(last_fine) > float(last_alert)

    def evaluate_probes(self, flush: bool = True) -> List[Dict]:
        conn = self._conn()
        try:
            probes = conn.execute(
                "SELECT id, name FROM probes WHERE enabled=1 ORDER BY id"
            ).fetchall()
            if not probes:
                return []
            fired: List[Dict] = []
            current = time.time()
            for probe in probes:
                rows = conn.execute(
                    "SELECT ts, ok, latency_ms FROM probe_samples WHERE probe_id=? AND ts>=? ORDER BY ts",
                    (probe["id"], current - 120),
                ).fetchall()
                if not rows:
                    continue
                oks = [bool(row["ok"]) for row in rows]
                if not any(oks):
                    key = f"probe:{probe['id']}:status"
                    if current - self._last_fired.get(key, 0.0) < self.cooldown:
                        continue
                    if not self._needs_alert(
                        conn,
                        key,
                        int(probe["id"]),
                        "SELECT MAX(ts) FROM probe_samples WHERE probe_id=? AND ok=1",
                    ):
                        continue
                    self._last_fired[key] = current
                    fired.append(
                        {
                            "rule_id": None,
                            "rule_name": f"探测 {probe['name']}",
                            "metric": key,
                            "value": 0.0,
                            "threshold": 1.0,
                            "op": ">=",
                            "fired_at": now(),
                            "message": f"{probe['name']} 最近 {len(rows)} 次探测全部失败",
                        }
                    )
                    conn.execute(
                        "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                        (current, key, 1.0, "{}"),
                    )
                    continue
                latencies = [row["latency_ms"] for row in rows if row["ok"] and row["latency_ms"]]
                if len(latencies) >= 2 and all(l > 500 for l in latencies):
                    key = f"probe:{probe['id']}:latency"
                    if current - self._last_fired.get(key, 0.0) < self.cooldown:
                        continue
                    if not self._needs_alert(
                        conn,
                        key,
                        int(probe["id"]),
                        "SELECT MAX(ts) FROM probe_samples "
                        "WHERE probe_id=? AND ok=1 AND latency_ms<=500",
                    ):
                        continue
                    self._last_fired[key] = current
                    fired.append(
                        {
                            "rule_id": None,
                            "rule_name": f"探测 {probe['name']}",
                            "metric": f"probe:{probe['name']}:latency",
                            "value": float(latencies[-1]),
                            "threshold": 500.0,
                            "op": ">",
                            "fired_at": now(),
                            "message": f"{probe['name']} 延迟持续偏高（最近 {len(latencies)} 次均 > 500 ms）",
                        }
                    )
                    conn.execute(
                        "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                        (current, key, float(latencies[-1]), "{}"),
                    )
            self._fired.extend(fired)
            if flush and fired:
                self.flush()
            return fired
        finally:
            conn.close()

    def evaluate_all(self, flush: bool = True) -> List[Dict]:
        fired = self.evaluate(flush=False)
        fired.extend(self.evaluate_probes(flush=False))
        if flush:
            self.flush()
        return fired


def add_rule(
    db_path: Path,
    name: str,
    metric: str,
    op: str,
    threshold: float,
    window_seconds: int = 60,
) -> Dict:
    from .errors import BadRequest

    validate_op(op)
    if not name.strip():
        raise BadRequest("规则名不能为空")
    if not metric.strip():
        raise BadRequest("metric 不能为空")
    if not 1 <= int(window_seconds) <= 86400:
        raise BadRequest("持续秒数必须在 1-86400 之间")
    from .db import connect, migrate

    conn = connect(db_path)
    try:
        migrate(conn)
        cursor = conn.execute(
            "INSERT INTO rules(name, metric, op, threshold, window_seconds, enabled, created_at) "
            "VALUES(?,?,?,?,?,1,?)",
            (name.strip(), metric.strip(), op, float(threshold), int(window_seconds), now()),
        )
        return {"id": cursor.lastrowid, "rule_id": cursor.lastrowid}
    finally:
        conn.close()
