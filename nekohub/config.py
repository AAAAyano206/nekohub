"""Neko Watch 的配置文件：数据目录、端口、采样间隔、保留天数、探测间隔。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .errors import BadRequest

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8811
DEFAULT_SAMPLE_INTERVAL = 15
DEFAULT_RETENTION_DAYS = 7
DEFAULT_PROBE_INTERVAL = 30


def default_data_dir() -> Path:
    """默认数据目录，可用 NEKOHUB_HOME 覆盖。"""
    env = os.environ.get("NEKOHUB_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".nekohub"


class Config:
    def __init__(
        self,
        data_dir: Path,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        sample_interval: int = DEFAULT_SAMPLE_INTERVAL,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        probe_interval: int = DEFAULT_PROBE_INTERVAL,
    ):
        self.data_dir = Path(data_dir)
        self.host = host
        self.port = port
        self.sample_interval = sample_interval
        self.retention_days = retention_days
        self.probe_interval = probe_interval

    # ---- 路径 ----
    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nekohub.db"

    @property
    def bind_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    # ---- 读写 ----
    @classmethod
    def load(cls, data_dir: Path) -> "Config":
        data_dir = Path(data_dir)
        conf = cls(data_dir)
        if conf.config_path.exists():
            data = json.loads(conf.config_path.read_text("utf-8") or "{}")
            conf.host = data.get("host", DEFAULT_HOST)
            conf.port = int(data.get("port", DEFAULT_PORT))
            conf.sample_interval = int(data.get("sample_interval", DEFAULT_SAMPLE_INTERVAL))
            conf.retention_days = int(data.get("retention_days", DEFAULT_RETENTION_DAYS))
            conf.probe_interval = int(data.get("probe_interval", DEFAULT_PROBE_INTERVAL))
        return conf

    def validate(self) -> None:
        if not self.host or any(ch.isspace() for ch in self.host):
            raise BadRequest("host 不能为空，也不能包含空白字符")
        if not 1 <= self.port <= 65535:
            raise BadRequest(f"port 必须在 1-65535 之间，当前是 {self.port}")
        if not 1 <= self.sample_interval <= 3600:
            raise BadRequest("sample_interval 必须在 1-3600 秒之间")
        if not 1 <= self.retention_days <= 3650:
            raise BadRequest("retention_days 必须在 1-3650 天之间")
        if not 1 <= self.probe_interval <= 3600:
            raise BadRequest("probe_interval 必须在 1-3600 秒之间")

    def save(self) -> None:
        self.validate()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "host": self.host,
            "port": self.port,
            "sample_interval": self.sample_interval,
            "retention_days": self.retention_days,
            "probe_interval": self.probe_interval,
        }
        self.config_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")


def ensure_config(data_dir: Path) -> Config:
    conf = Config.load(data_dir)
    if not conf.config_path.exists():
        conf.save()
    return conf
