"""本机指标采集：CPU、内存、磁盘、负载、运行时间、进程数。

macOS 上不依赖第三方库：
- CPU：``ps -A -o pcpu=`` 求和（ps 的 %cpu 是瞬时值），除以核数得到总体占用。
- 内存：``sysctl -n hw.memsize`` + ``vm_stat`` 的 free/inactive/speculative 页面估算可用。
- 磁盘：标准库 ``shutil.disk_usage``。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from .db import now


def trim(value: float, digits: int = 1) -> float:
    return round(float(value), digits)


def parse_size(text: str) -> float:
    """把 ``494G`` / ``9.0G`` / ``512M`` 这类大小转成字节。"""
    text = text.strip().upper().replace("I", "")
    if not text:
        return 0.0
    units = {"B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
    unit = text[-1]
    if unit in units:
        number, factor = text[:-1], units[unit]
    else:
        number, factor = text, 1
    try:
        return float(number) * factor
    except ValueError:
        return 0.0


def _read_first(cmd: List[str], default: str = "") -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else default
    except (OSError, subprocess.SubprocessError):
        return default


def cpu_count() -> int:
    return max(1, os.cpu_count() or 1)


def sample_cpu() -> float:
    """总体 CPU 占用百分比（0-100，多核被平均）。"""
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pcpu="], capture_output=True, text=True, timeout=5
        )
        if out.returncode != 0:
            return 0.0
        total = sum(float(line) for line in out.stdout.split() if line.strip())
        return trim(min(100.0, total / cpu_count()))
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0


def sample_memory() -> Dict[str, float]:
    total = 0
    try:
        total = int(_read_first(["sysctl", "-n", "hw.memsize"], "0") or 0)
    except ValueError:
        total = 0
    page = 16384
    free_pages = inactive = speculative = 0
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5)
        for line in out.stdout.splitlines():
            if "page size of" in line:
                page = int("".join(ch for ch in line.split("page size of")[1] if ch.isdigit()) or page)
            elif line.startswith(("Pages free", "Pages inactive", "Pages speculative")):
                pages = int(line.split()[-1].rstrip("."))
                if line.startswith("Pages free"):
                    free_pages = pages
                elif line.startswith("Pages inactive"):
                    inactive = pages
                else:
                    speculative = pages
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    available = (free_pages + inactive + speculative) * page
    total = total or 1
    used = max(0, total - available)
    return {
        "mem_total_mb": trim(total / 1024**2),
        "mem_used_mb": trim(used / 1024**2),
        "mem_used_percent": trim(used / total * 100),
    }


def sample_disk(path: str = "/") -> Dict[str, float]:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return {"disk_total_gb": 0.0, "disk_used_gb": 0.0, "disk_used_percent": 0.0}
    total = max(1, usage.total)
    return {
        "disk_total_gb": trim(usage.total / 1024**3),
        "disk_used_gb": trim(usage.used / 1024**3),
        "disk_used_percent": trim(usage.used / total * 100),
    }


def sample_load() -> Dict[str, float]:
    try:
        one, five, fifteen = os.getloadavg()
    except OSError:
        one = five = fifteen = 0.0
    return {"load1": trim(one), "load5": trim(five), "load15": trim(fifteen)}


def sample_uptime() -> float:
    text = _read_first(["sysctl", "-n", "kern.boottime"])
    seconds = 0
    if "sec =" in text:
        try:
            seconds = int(text.split("sec =")[1].split(",")[0].strip())
        except (IndexError, ValueError):
            seconds = 0
    return trim(max(0, time.time() - seconds), 0)


def sample_processes() -> float:
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid="], capture_output=True, text=True, timeout=5)
        return float(len([line for line in out.stdout.splitlines() if line.strip()]))
    except (OSError, subprocess.SubprocessError):
        return 0.0


def collect_once() -> Dict[str, float]:
    """采集一次，返回指标字典。"""
    result: Dict[str, float] = {"cpu_percent": sample_cpu()}
    result.update(sample_memory())
    result.update(sample_disk())
    result.update(sample_load())
    result["uptime_seconds"] = sample_uptime()
    result["proc_count"] = sample_processes()
    return result


class Collector:
    """后台采集线程：每 interval 秒采一次并写库。"""

    def __init__(self, db_path: Path, interval: int = 15):
        import sqlite3

        self.db_path = Path(db_path)
        self.interval = max(1, int(interval))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.conn: Optional[sqlite3.Connection] = None

    def _conn(self):
        from .db import connect, migrate

        if self.conn is None:
            self.conn = connect(self.db_path)
            migrate(self.conn)
        return self.conn

    def sample_once(self) -> Dict[str, float]:
        data = collect_once()
        ts = time.time()
        conn = self._conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for kind, value in data.items():
                conn.execute(
                    "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                    (ts, kind, float(value), "{}"),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return data

    def recent(self, kind: str, limit: int = 60) -> List[float]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT value FROM metrics WHERE kind=? ORDER BY ts DESC LIMIT ?", (kind, limit)
        ).fetchall()
        return [row["value"] for row in reversed(rows)]

    def noise(self) -> None:
        """写入两条假的样本，只在快照测试里用。"""
        conn = self._conn()
        ts = time.time()
        for kind, value in (("cpu_percent", 42.0), ("disk_used_percent", 55.0)):
            conn.execute(
                "INSERT INTO metrics(ts, kind, value, labels) VALUES(?,?,?,?)",
                (ts, kind, value, "{}"),
            )

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="neko-collector", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception as exc:  # pragma: no cover - 采集失败不应该让线程退出
                print(f"采集失败：{exc}", file=sys.stderr)
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None


def human_size(value: float) -> str:
    """字节数转人类可读，保留一位小数。"""
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def human_duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分"
