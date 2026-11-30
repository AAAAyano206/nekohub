"""把采集、规则、API 和静态控制台组装成可运行的服务。"""

from __future__ import annotations

import threading
import time
import webbrowser
from pathlib import Path

from .api import App, engine_for, make_server
from .collectors import Collector
from .config import ensure_config
from .notify import Notifier
from .probes import ProbeRunner


def build_app(data_dir: Path) -> App:
    data_dir = Path(data_dir)
    config = ensure_config(data_dir)
    collector = Collector(config.db_path, config.sample_interval)
    collector.sample_once()
    return App(data_dir, config, collector)


def run(data_dir: Path, host: str = None, port: int = None, open_browser: bool = False) -> None:
    data_dir = Path(data_dir)
    app = build_app(data_dir)
    if host:
        app.config.host = host
    if port:
        app.config.port = int(port)
    app.config.validate()
    app.collector.start()
    probe_runner = ProbeRunner(data_dir / "nekohub.db", app.config.probe_interval)
    probe_runner.start()
    engine = engine_for(data_dir)

    notifier = Notifier(data_dir / "nekohub.db")

    def rule_loop() -> None:
        while True:
            try:
                fired = engine.evaluate_all()
                if fired:
                    for result in notifier.notify_alerts(fired):
                        if not result["ok"]:
                            print(f"通知通道 {result['channel']} 失败：{result['detail']}")
            except Exception as exc:  # pragma: no cover
                print(f"规则评估失败：{exc}")
            time.sleep(max(5, app.config.sample_interval))

    threading.Thread(target=rule_loop, name="neko-rules", daemon=True).start()

    server = make_server(app, app.config.host, app.config.port)
    url = f"http://{app.config.host}:{app.config.port}"
    print(f"Neko Watch 起来了喵：{url}")
    print("控制台会自动刷新指标，规则越界会记告警。按 Ctrl+C 停。")
    if open_browser:
        threading.Thread(target=lambda: (time.sleep(1), webbrowser.open(url)), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n收工喵。")
    finally:
        app.collector.stop()
        probe_runner.stop()
        server.server_close()
