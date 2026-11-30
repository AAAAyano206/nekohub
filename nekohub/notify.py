"""告警通道：macOS 桌面通知 + webhook POST。

配置存在 settings 表里：
- ``notify_desktop`` = "1" / "0"
- ``notify_webhook`` = URL（空表示关闭）
"""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Dict, List, Tuple

DEFAULT_TITLE = "Neko Watch"


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


class Notifier:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    def _conn(self):
        from .db import connect, migrate

        conn = connect(self.db_path)
        migrate(conn)
        return conn

    # ---- 配置 ----
    def settings(self) -> Dict[str, str]:
        conn = self._conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {row["key"]: row["value"] for row in rows}
        finally:
            conn.close()

    def set_setting(self, key: str, value: str) -> None:
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        finally:
            conn.close()

    def desktop_enabled(self) -> bool:
        return self.settings().get("notify_desktop", "1") == "1"

    def webhook_url(self) -> str:
        return self.settings().get("notify_webhook", "").strip()

    # ---- 发送 ----
    def send_desktop(self, title: str, message: str, subtitle: str = "") -> Tuple[bool, str]:
        osascript = shutil.which("osascript")
        if not osascript:
            return False, "找不到 osascript（非 macOS 或不支持桌面通知）"
        script = f'display notification "{_escape_applescript(message)}" with title "{_escape_applescript(title)}"'
        if subtitle:
            script += f' subtitle "{_escape_applescript(subtitle)}"'
        try:
            proc = subprocess.run([osascript, "-e", script], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                return True, ""
            return False, proc.stderr.strip() or "osascript 失败"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def send_webhook(self, url: str, payload: Dict) -> Tuple[bool, str]:
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as res:
                return 200 <= res.status < 300, f"HTTP {res.status}"
        except Exception as exc:  # noqa: BLE001 - 通道失败不应影响主循环
            return False, str(exc)

    def notify_alerts(self, alerts: List[Dict], title: str = DEFAULT_TITLE) -> List[Dict]:
        """对每一条告警发一遍所有启用的通道，返回每个通道的结果。"""
        results: List[Dict] = []
        desktop = self.desktop_enabled()
        webhook = self.webhook_url()
        for alert in alerts:
            message = alert.get("message", "")
            if desktop:
                ok, detail = self.send_desktop(title, message, alert.get("rule_name", ""))
                results.append({"alert": alert.get("rule_name", ""), "channel": "desktop",
                                "ok": ok, "detail": detail})
            if webhook:
                ok, detail = self.send_webhook(
                    webhook,
                    {
                        "title": title,
                        "message": message,
                        "alert": alert,
                    },
                )
                results.append({"alert": alert.get("rule_name", ""), "channel": "webhook",
                                "ok": ok, "detail": detail})
        return results
