"""Neko Watch 的命令行入口：``neko <命令>``。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .config import Config, default_data_dir, ensure_config
from .collectors import Collector, human_duration, human_size
from .db import connect, migrate, now
from .errors import NekoError
from .rules import RuleEngine, add_rule, describe
from .insights import analyze, build_report
from .mcp import serve_stdio


# ---- 数据目录 ----
def open_home(data_dir: Optional[str]) -> Config:
    path = Path(data_dir).expanduser() if data_dir else default_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    conf = ensure_config(path)
    conn = connect(conf.db_path)
    migrate(conn)
    conn.close()
    return conf


def _conn(conf: Config):
    return connect(conf.db_path)


def _ensure_token(conf: Config) -> str:
    token_file = conf.data_dir / "token"
    if token_file.exists():
        return token_file.read_text("utf-8").strip()
    import secrets

    token = "watch_" + secrets.token_urlsafe(24)
    token_file.write_text(token, "utf-8")
    return token


# ---- init ----
def cmd_init(args) -> int:
    conf = open_home(args.data_dir)
    if args.port:
        conf.port = int(args.port)
    if args.interval:
        conf.sample_interval = int(args.interval)
    if args.retention:
        conf.retention_days = int(args.retention)
    conf.validate()
    conf.save()
    _ensure_token(conf)
    print(f"数据目录：{conf.data_dir}")
    print(f"数据库：  {conf.db_path}")
    print(f"监听：    {conf.bind_url}")
    print("初始化好了喵，跑 `neko serve` 起控制台。")
    return 0


# ---- serve ----
def cmd_serve(args) -> int:
    from .server import run

    conf = open_home(args.data_dir)
    run(conf.data_dir, host=args.host, port=args.port, open_browser=args.open)
    return 0


# ---- status ----
def cmd_status(args) -> int:
    conf = open_home(args.data_dir)
    collector = Collector(conf.db_path, conf.sample_interval)
    try:
        values = collector.sample_once()
        print(f"CPU      {values.get('cpu_percent', 0):.1f}%")
        print(
            f"内存     {values.get('mem_used_percent', 0):.1f}%  "
            f"{values.get('mem_used_mb', 0):.0f} MB / {values.get('mem_total_mb', 0):.0f} MB"
        )
        print(
            f"磁盘     {values.get('disk_used_percent', 0):.1f}%  "
            f"{values.get('disk_used_gb', 0):.1f} GB / {values.get('disk_total_gb', 0):.1f} GB"
        )
        print(
            f"负载     {values.get('load1', 0):.2f} {values.get('load5', 0):.2f} "
            f"{values.get('load15', 0):.2f}（{_cpu_count()} 核）"
        )
        print(f"运行     {human_duration(values.get('uptime_seconds', 0))}")
        print(f"进程     {int(values.get('proc_count', 0))}")
        conn = _conn(conf)
        try:
            rules = conn.execute("SELECT COUNT(*) c FROM rules WHERE enabled=1").fetchone()["c"]
            alerts = conn.execute("SELECT COUNT(*) c FROM alerts WHERE acked=0").fetchone()["c"]
        finally:
            conn.close()
        print(f"规则     {rules} 条启用，未处置告警 {alerts} 条")
    except KeyboardInterrupt:
        pass
    return 0


def _cpu_count() -> int:
    import os

    return os.cpu_count() or 1


# ---- snap ----
def cmd_snap(args) -> int:
    conf = open_home(args.data_dir)
    collector = Collector(conf.db_path, conf.sample_interval)
    values = collector.sample_once()
    conn = _conn(conf)
    try:
        cursor = conn.execute(
            "INSERT INTO snapshots(created_at, data) VALUES(?, ?)",
            (now(), json.dumps(values, ensure_ascii=False)),
        )
        snap_id = cursor.lastrowid
    finally:
        conn.close()
    print(f"快照 #{snap_id} 记下了喵（CPU {values.get('cpu_percent', 0):.1f}%，"
          f"内存 {values.get('mem_used_percent', 0):.1f}%，磁盘 {values.get('disk_used_percent', 0):.1f}%）")
    return 0


def cmd_snapshots(args) -> int:
    conf = open_home(args.data_dir)
    conn = _conn(conf)
    try:
        rows = conn.execute(
            "SELECT id, created_at, data FROM snapshots ORDER BY id DESC LIMIT ?", (args.limit,)
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        print("还没有快照喵。")
        return 0
    for row in rows:
        data = json.loads(row["data"])
        print(
            f"#{row['id']}  {row['created_at']}  "
            f"CPU {data.get('cpu_percent', 0):.1f}%  "
            f"内存 {data.get('mem_used_percent', 0):.1f}%  "
            f"磁盘 {data.get('disk_used_percent', 0):.1f}%"
        )
    return 0


# ---- rules ----
def cmd_rules(args) -> int:
    conf = open_home(args.data_dir)
    conn = _conn(conf)
    try:
        if args.action == "add":
            try:
                item = add_rule(
                    conf.db_path, args.name, args.metric, args.op, float(args.threshold),
                    int(args.window),
                )
            except ValueError as exc:
                raise NekoError(str(exc))
            print(f"规则 #{item['id']} 加好了喵：{args.name}")
        elif args.action == "ls":
            rows = conn.execute("SELECT * FROM rules ORDER BY id").fetchall()
            if not rows:
                print("还没有规则喵。")
                return 0
            print(f"{'ID':>3}  {'名字':<14} {'规则':<40} {'启用'}")
            for row in rows:
                print(
                    f"{row['id']:>3}  {row['name']:<14} "
                    f"{describe(dict(row)):<40} {'是' if row['enabled'] else '否'}"
                )
        elif args.action == "toggle":
            row = conn.execute("SELECT enabled FROM rules WHERE id=?", (args.id,)).fetchone()
            if not row:
                raise NekoError(f"规则 #{args.id} 不存在")
            conn.execute("UPDATE rules SET enabled=? WHERE id=?", (0 if row["enabled"] else 1, args.id))
            print(f"规则 #{args.id} 已{'停用' if row['enabled'] else '启用'}")
        elif args.action == "rm":
            cursor = conn.execute("DELETE FROM rules WHERE id=?", (args.id,))
            if cursor.rowcount == 0:
                raise NekoError(f"规则 #{args.id} 不存在")
            print(f"规则 #{args.id} 删了喵。")
    finally:
        conn.close()
    return 0


# ---- alerts ----
def cmd_alert(args) -> int:
    conf = open_home(args.data_dir)
    conn = _conn(conf)
    try:
        if args.action == "scan":
            engine = RuleEngine(conf.db_path)
            fired = engine.evaluate_all()
            if not fired:
                print("没有新的越界喵。")
            for item in fired:
                print(f"⚠ {item['fired_at']}  {item['message']}")
        elif args.action == "ls":
            rows = conn.execute(
                "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (args.limit,)
            ).fetchall()
            if not rows:
                print("还没有告警喵，安心。")
                return 0
            for row in rows:
                state = "已处置" if row["acked"] else "待处置"
                print(f"#{row['id']}  {row['fired_at']}  [{state}]  {row['message']}")
        elif args.action == "ack":
            cursor = conn.execute(
                "UPDATE alerts SET acked=1, acked_at=? WHERE id=?", (now(), args.id)
            )
            if cursor.rowcount == 0:
                raise NekoError(f"告警 #{args.id} 不存在")
            print(f"告警 #{args.id} 标记为已处置喵。")
    finally:
        conn.close()
    return 0


# ---- 报告与 MCP ----
def cmd_report(args) -> int:
    conf = open_home(args.data_dir)
    if args.json:
        print(json.dumps(build_report(conf.db_path, args.hours), ensure_ascii=False, indent=2))
        return 0
    data = analyze(conf.db_path, args.hours)
    print(data["verdict"])
    peak = data.get("busiest_hour")
    if peak:
        print(f"最忙时段：{peak['hour']:02d} 点（平均 {peak['avg']}%）")
    print(f"窗口：最近 {args.hours:g} 小时，采样 {data['cpu']['samples']} 个")
    return 0


def cmd_insights(args) -> int:
    conf = open_home(args.data_dir)
    data = analyze(conf.db_path, args.hours)
    print(data["verdict"])
    return 0


def cmd_mcp(args) -> int:
    conf = open_home(args.data_dir)
    serve_stdio(conf.db_path)
    return 0


# ---- token ----
def cmd_token(args) -> int:
    conf = open_home(args.data_dir)
    print(_ensure_token(conf))
    return 0


def cmd_version(args) -> int:
    from . import __version__

    print(f"nekohub {__version__}")
    return 0


# ---- parser ----
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="neko", description="Neko Watch：个人可观测性台")
    parser.add_argument("--data", dest="data_dir", help="数据目录（默认 ~/.nekohub）")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="初始化数据目录")
    init.add_argument("--port", type=int, help="监听端口")
    init.add_argument("--interval", type=int, help="采样间隔（秒）")
    init.add_argument("--retention", type=int, help="保留天数")
    init.set_defaults(func=cmd_init)

    serve = sub.add_parser("serve", help="起控制台")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--open", action="store_true", help="自动打开浏览器")
    serve.set_defaults(func=cmd_serve)

    status = sub.add_parser("status", help="打印一次当前指标")
    status.set_defaults(func=cmd_status)

    snap = sub.add_parser("snap", help="存一份快照")
    snap.set_defaults(func=cmd_snap)

    snaps = sub.add_parser("snapshots", help="列出快照")
    snaps.add_argument("--limit", type=int, default=10)
    snaps.set_defaults(func=cmd_snapshots)

    rules = sub.add_parser("rules", help="管理阈值规则")
    rsub = rules.add_subparsers(dest="action", required=True)
    r_add = rsub.add_parser("add")
    r_add.add_argument("--name", required=True)
    r_add.add_argument("--metric", required=True)
    r_add.add_argument("--op", default=">")
    r_add.add_argument("--threshold", required=True)
    r_add.add_argument("--window", type=int, default=60)
    r_ls = rsub.add_parser("ls")
    r_toggle = rsub.add_parser("toggle")
    r_toggle.add_argument("--id", type=int, required=True)
    r_rm = rsub.add_parser("rm")
    r_rm.add_argument("--id", type=int, required=True)
    rules.set_defaults(func=cmd_rules)

    alert = sub.add_parser("alert", help="告警")
    asub = alert.add_subparsers(dest="action", required=True)
    a_scan = asub.add_parser("scan")
    a_ls = asub.add_parser("ls")
    a_ls.add_argument("--limit", type=int, default=20)
    a_ack = asub.add_parser("ack")
    a_ack.add_argument("--id", type=int, required=True)
    alert.set_defaults(func=cmd_alert)

    token = sub.add_parser("token", help="打印访问 token")
    token.set_defaults(func=cmd_token)

    probe = sub.add_parser("probe", help="服务探测")
    psub = probe.add_subparsers(dest="action", required=True)
    p_add = psub.add_parser("add")
    p_add.add_argument("--name", required=True)
    p_add.add_argument("--url", required=True)
    p_add.add_argument("--interval", type=int, default=30)
    p_add.add_argument("--timeout", type=int, default=5)
    p_add.add_argument("--expect-status", type=int)
    p_ls = psub.add_parser("ls")
    p_toggle = psub.add_parser("toggle")
    p_toggle.add_argument("--id", type=int, required=True)
    p_rm = psub.add_parser("rm")
    p_rm.add_argument("--id", type=int, required=True)
    p_run = psub.add_parser("once", help="手动跑一轮探测")
    probe.set_defaults(func=cmd_probe)

    notify = sub.add_parser("notify", help="告警通道")
    nsub = notify.add_subparsers(dest="action", required=True)
    n_desktop = nsub.add_parser("desktop")
    n_desktop.add_argument("state", choices=["on", "off"])
    n_webhook = nsub.add_parser("webhook")
    n_webhook.add_argument("url", nargs="?", default="")
    n_status = nsub.add_parser("status")
    n_test = nsub.add_parser("test")
    notify.set_defaults(func=cmd_notify)

    report = sub.add_parser("report", help="打印洞察报告")
    report.add_argument("--hours", type=float, default=24.0)
    report.add_argument("--json", action="store_true", help="输出完整 JSON")
    report.set_defaults(func=cmd_report)

    insights = sub.add_parser("insights", help="一句话洞察")
    insights.add_argument("--hours", type=float, default=24.0)
    insights.set_defaults(func=cmd_insights)

    mcp = sub.add_parser("mcp", help="以 MCP stdio 方式跑起来")
    mcp.set_defaults(func=cmd_mcp)

    version = sub.add_parser("version", help="打印版本")
    version.set_defaults(func=cmd_version)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except NekoError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


# ---- probes ----
def cmd_probe(args) -> int:
    conf = open_home(args.data_dir)
    conn = _conn(conf)
    try:
        if args.action == "add":
            from .probes import add_probe

            try:
                item = add_probe(
                    conf.db_path, args.name, args.url, args.interval, args.timeout,
                    "GET", args.expect_status,
                )
            except ValueError as exc:
                raise NekoError(str(exc))
            print(f"探测器 #{item['id']} 加好了喵：{args.name} → {args.url}")
        elif args.action == "ls":
            rows = conn.execute("SELECT * FROM probes ORDER BY id").fetchall()
            if not rows:
                print("还没有探测器喵。")
                return 0
            print(f"{'ID':>3}  {'名字':<16} {'地址':<40} {'间隔':>4}  状态")
            for row in rows:
                print(
                    f"{row['id']:>3}  {row['name']:<16} {row['url']:<40} "
                    f"{row['interval_seconds']:>4}s  {'启用' if row['enabled'] else '停用'}"
                )
        elif args.action == "toggle":
            row = conn.execute("SELECT enabled FROM probes WHERE id=?", (args.id,)).fetchone()
            if not row:
                raise NekoError(f"探测器 #{args.id} 不存在")
            conn.execute("UPDATE probes SET enabled=? WHERE id=?", (0 if row["enabled"] else 1, args.id))
            print(f"探测器 #{args.id} 已{'停用' if row['enabled'] else '启用'}")
        elif args.action == "rm":
            cursor = conn.execute("DELETE FROM probes WHERE id=?", (args.id,))
            if cursor.rowcount == 0:
                raise NekoError(f"探测器 #{args.id} 不存在")
            conn.execute("DELETE FROM probe_samples WHERE probe_id=?", (args.id,))
            print(f"探测器 #{args.id} 删了喵。")
        elif args.action == "once":
            from .probes import ProbeRunner

            runner = ProbeRunner(conf.db_path, conf.probe_interval)
            count = runner.run_once()
            print(f"跑完一轮，探测了 {count} 个服务喵。")
    finally:
        conn.close()
    return 0


# ---- notify ----
def cmd_notify(args) -> int:
    conf = open_home(args.data_dir)
    from .notify import Notifier

    notifier = Notifier(conf.db_path)
    if args.action == "desktop":
        notifier.set_setting("notify_desktop", "1" if args.state == "on" else "0")
        print(f"桌面通知已{'打开' if args.state == 'on' else '关闭'}")
    elif args.action == "webhook":
        notifier.set_setting("notify_webhook", args.url.strip())
        print(f"webhook 已设为 {args.url.strip() or '（关闭）'}")
    elif args.action == "status":
        print(f"桌面通知：{'开' if notifier.desktop_enabled() else '关'}")
        print(f"webhook：  {notifier.webhook_url() or '（关闭）'}")
    elif args.action == "test":
        results = notifier.notify_alerts(
            [{"rule_name": "测试", "message": "测试告警喵", "fired_at": now()}]
        )
        if not results:
            print("没有启用的通道喵，先 `neko notify desktop on` 或设置 webhook。")
        for item in results:
            print(f"{item['channel']}: {'成功' if item['ok'] else '失败'} {item['detail']}")
    return 0
