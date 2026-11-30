# Changelog

## v0.1.0 — 2026-11-30

第一个版本（M1）。

- 本机指标采集：CPU、内存、磁盘、负载、运行时间、进程数，每 15 秒一次
- SQLite 存储指标、规则、告警与快照
- 阈值规则引擎：窗口内全部越界才触发，带冷却
- 暗色控制台：指标卡片、CPU/内存曲线、规则、快照、告警
- CLI：`init` / `serve` / `status` / `snap` / `snapshots` / `rules` / `alert` / `token`
