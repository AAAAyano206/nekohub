# Changelog

## v1.0.2 — 2026-11-30

控制台不再把停用的探测器画成故障。

- 服务探测表：停用的探测器显示灰色「停用」，延迟显示 `–`，不再顶着红色失败状态
- 每行加「停用 / 启用」按钮，直接调 `/api/v1/probes/<id>/toggle`，不用回命令行

## v1.0.1 — 2026-11-30

修复探测告警刷屏。

- 同一次故障只报一次：上次告警之后出现过正常样本才允许再报，重启或处置告警后都不重复
- 延迟持续偏高同样去重（需先出现 <= 500 ms 的样本才会再报）
- 新增两个回归测试：持续失败不重复报、恢复后再失败会再报

## v1.0.0 — 2026-11-30

M4：报告、洞察与 MCP。

- `insights.py`：按时间窗口聚合 CPU / 内存 / 磁盘 / 负载的均值、峰值、最忙时段，统计告警与探测成功率
- `neko report`（`--json` 输出完整报告）、`neko insights` 一句话结论
- API：`/api/v1/report`、`/api/v1/insights`
- `mcp.py`：JSON-RPC over stdio，6 个工具（状态、历史、规则、告警、探测器、报告），`neko mcp` 启动
- 测试覆盖洞察、报告、MCP 协议与工具调用

## v0.3.0 — 2026-11-30

M3：告警通道。

- `settings` 表存通道配置；规则触发后自动发通知
- macOS 桌面通知（`osascript display notification`）
- webhook：POST JSON，带整条告警
- 控制台「告警与通道」面板：桌面通知开关、webhook、测试按钮
- CLI：`neko notify desktop|webhook|status|test`
- API：`/api/v1/notify`、`/api/v1/notify/test`

## v0.2.0 — 2026-11-30

M2：服务探测与延迟。

- `probes` / `probe_samples` 两张表，按间隔探测 HTTP 服务
- 记录状态码、延迟、失败原因；控制台扫描与样本
- 探测失败（最近 2 分钟全挂）或延迟持续偏高（> 500 ms）会进告警
- CLI：`neko probe add/ls/toggle/rm/once`
- API：`/api/v1/probes` 与 toggle/delete

## v0.1.0 — 2026-11-30

第一个版本（M1）。

- 本机指标采集：CPU、内存、磁盘、负载、运行时间、进程数，每 15 秒一次
- SQLite 存储指标、规则、告警与快照
- 阈值规则引擎：窗口内全部越界才触发，带冷却
- 暗色控制台：指标卡片、CPU/内存曲线、规则、快照、告警
- CLI：`init` / `serve` / `status` / `snap` / `snapshots` / `rules` / `alert` / `token`
