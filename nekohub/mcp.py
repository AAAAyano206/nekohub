"""MCP 接入：把 Neko Watch 的指标、告警和洞察暴露给支持 MCP 的客户端。

协议是 JSON-RPC 2.0 over stdio（一行一条消息），实现 initialize / ping /
tools/list / tools/call 四个方法。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Dict, Optional, TextIO

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "nekohub"
SERVER_VERSION = "1.0.0"

TOOLS = [
    {
        "name": "neko_status",
        "description": "当前本机指标：CPU、内存、磁盘、负载、运行时间、进程数。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "neko_history",
        "description": "某个指标最近 N 个采样点（kind 如 cpu_percent / mem_used_percent / disk_used_percent）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "description": "指标名"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 60},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "neko_rules",
        "description": "列出所有阈值规则。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "neko_alerts",
        "description": "最近的告警，包含是否已处置。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            },
        },
    },
    {
        "name": "neko_probes",
        "description": "服务探测器和最近一次探测结果。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "neko_report",
        "description": "一段时间（默认 24 小时）的洞察报告：均值、峰值、最忙时段、告警统计、探测成功率。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "number", "minimum": 1, "maximum": 720, "default": 24},
            },
        },
    },
]


class McpServer:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    # ---- 工具实现 ----
    def _tool_status(self) -> Dict:
        from .collectors import collect_once

        values = collect_once()
        return {"ok": True, "values": values}

    def _tool_history(self, args: Dict) -> Dict:
        from .db import connect, migrate

        kind = str(args.get("kind", "")).strip()
        if not kind:
            raise ValueError("kind 不能为空")
        limit = max(1, min(500, int(args.get("limit", 60))))
        conn = connect(self.db_path)
        try:
            migrate(conn)
            rows = conn.execute(
                "SELECT ts, value FROM metrics WHERE kind=? ORDER BY ts DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
            return {"kind": kind, "points": [dict(row) for row in reversed(rows)]}
        finally:
            conn.close()

    def _tool_rules(self) -> Dict:
        from .db import connect, migrate

        conn = connect(self.db_path)
        try:
            migrate(conn)
            return {"rules": [dict(row) for row in conn.execute("SELECT * FROM rules ORDER BY id")]}
        finally:
            conn.close()

    def _tool_alerts(self, args: Dict) -> Dict:
        from .db import connect, migrate

        limit = max(1, min(200, int(args.get("limit", 20))))
        conn = connect(self.db_path)
        try:
            migrate(conn)
            rows = conn.execute(
                "SELECT id, rule_name, metric, value, threshold, fired_at, message, acked "
                "FROM alerts ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return {"alerts": [dict(row) for row in rows]}
        finally:
            conn.close()

    def _tool_probes(self) -> Dict:
        from .db import connect, migrate

        conn = connect(self.db_path)
        try:
            migrate(conn)
            probes = []
            for row in conn.execute("SELECT id, name, url, enabled FROM probes ORDER BY id").fetchall():
                last = conn.execute(
                    "SELECT ok, latency_ms, status, error, ts FROM probe_samples "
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
            return {"probes": probes}
        finally:
            conn.close()

    def _tool_report(self, args: Dict) -> Dict:
        from .insights import analyze

        hours = float(args.get("hours", 24))
        return analyze(self.db_path, max(1.0, min(720.0, hours)))

    def call_tool(self, name: str, args: Dict) -> Dict:
        if name == "neko_status":
            return self._tool_status()
        if name == "neko_history":
            return self._tool_history(args)
        if name == "neko_rules":
            return self._tool_rules()
        if name == "neko_alerts":
            return self._tool_alerts(args)
        if name == "neko_probes":
            return self._tool_probes()
        if name == "neko_report":
            return self._tool_report(args)
        raise ValueError(f"未知工具：{name}")

    # ---- 协议 ----
    def handle(self, message: Dict) -> Optional[Dict]:
        if not isinstance(message, dict):
            return self._error(None, -32600, "请求必须是 JSON 对象")
        request_id = message.get("id")
        if request_id is None:  # 通知
            return None
        method = message.get("method")
        params = message.get("params") or {}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                result = self.call_tool(str(name), arguments if isinstance(arguments, dict) else {})
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                        "isError": False,
                    },
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"content": [{"type": "text", "text": f"错误：{exc}"}], "isError": True},
                }
        return self._error(request_id, -32601, f"未知方法：{method}")

    @staticmethod
    def _error(request_id, code: int, message: str) -> Dict:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def serve(self, stream_in: TextIO, stream_out: TextIO) -> None:
        for line in stream_in:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                stream_out.write(json.dumps(self._error(None, -32700, "JSON 解析失败")) + "\n")
                stream_out.flush()
                continue
            response = self.handle(message)
            if response is not None:
                stream_out.write(json.dumps(response, ensure_ascii=False) + "\n")
                stream_out.flush()


def serve_stdio(db_path: Path) -> None:
    McpServer(db_path).serve(sys.stdin, sys.stdout)
