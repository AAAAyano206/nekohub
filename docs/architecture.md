# Neko Watch 架构

## 组件

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| 采集器 | `nekohub/collectors.py` | 调 `ps`、`vm_stat`、`sysctl`、`shutil.disk_usage` 采一份指标 |
| 存储 | `nekohub/db.py` | SQLite schema、迁移、连接配置（WAL） |
| 规则引擎 | `nekohub/rules.py` | 读窗口内指标，全部越界且过冷却期就记告警；也评估服务探测 |
| 探测 | `nekohub/probes.py` | 后台线程按间隔请求 URL，记录状态码 / 延迟 / 错误 |
| 通知 | `nekohub/notify.py` | 告警落库后发桌面通知 / webhook |
| HTTP | `nekohub/api.py` | 标准库 ThreadingHTTPServer + 控制台静态页 |
| 组装 | `nekohub/server.py` | 起采集线程、规则循环、监听端口 |
| CLI | `nekohub/cli.py` | 命令行子命令 |

零运行时依赖，全部标准库。

## 数据模型

```text
metrics(id, ts, kind, value, labels)
rules(id, name, metric, op, threshold, window_seconds, enabled, created_at)
alerts(id, rule_id, rule_name, metric, value, threshold, op, fired_at, message, acked, acked_at)
snapshots(id, created_at, data)
probes(id, name, url, method, expect_status, interval_seconds, timeout, enabled, created_at)
probe_samples(id, probe_id, ts, status, ok, latency_ms, error)
```

- `ts` 是 Unix 时间戳（秒，浮点），`fired_at` 是 UTC ISO 字符串。
- 告警触发时会在 `metrics` 里写一条 `alert:<规则名>` = 1，方便在历史上对齐。

## 请求流程

```text
neko serve
   ├─ Collector 线程：每 15s 采集 → INSERT metrics
   ├─ RuleEngine 循环：每 5s 评估 → 写 alert:<name> → INSERT alerts
   └─ ThreadingHTTPServer
        GET /api/v1/dashboard → 最新值 + 历史 + 未处置告警
        GET / → 控制台单页（回环请求注入 token）
```

## 规则语义

规则是「窗口内**每一个**样本都满足条件」才触发。例如 `cpu_percent > 85` 持续 60 秒，
在 15 秒采样间隔下窗口内有 4 个点，4 个点全部 > 85 才记一条告警。
触发后进入冷却期（默认 120 秒），避免同一规则连续刷告警。

## 扩展点

- 服务探测（M2）：最近 2 分钟样本全部失败触发状态告警；连续 2 次延迟 > 500 ms 触发延迟告警。
- 通知（M3）：`settings` 表里 `notify_desktop` / `notify_webhook`；规则循环拿到 fired 后逐条发送，通道失败只打印不中断。
- M4 增加报告、洞察和 MCP 工具，控制台再挂一个「历史报告」面板。
