# nekohub

<p align="center">
  <a href="https://github.com/AAAAyano206/nekohub/actions/workflows/test.yml"><img alt="test" src="https://github.com/AAAAyano206/nekohub/actions/workflows/test.yml/badge.svg"></a>
  <a href="https://github.com/AAAAyano206/nekohub/releases"><img alt="release" src="https://img.shields.io/github/v/release/AAAAyano206/nekohub"></a>
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="deps" src="https://img.shields.io/badge/dependencies-zero-brightgreen">
</p>

**Neko Watch**：个人可观测性台。把本机的 CPU、内存、磁盘、负载、服务探测和阈值规则收进一个能看、能查、能告警的控制台。

<p align="center">
  <img src="docs/screenshot.png" alt="Neko Watch 控制台" width="100%">
</p>

## 它解决什么

本机服务多了以后，「机器现在怎么样、哪个服务挂了、昨天是不是卡过」很难一眼回答。Neko Watch 做四件事：

- **采样**：每 15 秒采一次 CPU、内存、磁盘、负载、运行时间、进程数，写进 SQLite。
- **规则**：像 `cpu_percent > 85 持续 60 秒` 这样的阈值，越界就记一条告警，冷却期内不刷屏。
- **快照**：把当前指标定格，之后可以对比「当时是什么样」。
- **控制台**：一个暗色单页，指标卡片、历史曲线、规则、快照、告警都在里面。

数据只在本机，零运行时依赖，`python -m` 就能跑。

## 安装

```bash
pipx install "git+https://github.com/AAAAyano206/nekohub"
# 或者
uv tool install "git+https://github.com/AAAAyano206/nekohub"
```

要求 Python 3.9+，macOS 上不需要第三方库。

## 快速开始

```bash
neko init                      # 初始化 ~/.nekohub
neko serve --open              # 起控制台，自动开浏览器
neko status                    # 在终端里打印一次当前指标
```

控制台默认在 `http://127.0.0.1:8811`。数据目录可以用 `--data` 或 `NEKOHUB_HOME` 改。

## 用法示例

```bash
# 规则：cpu 超过 85% 持续 60 秒就告警
neko rules add --name "CPU 过高" --metric cpu_percent --op ">" --threshold 85 --window 60

# 磁盘超过 90% 持续 5 分钟
neko rules add --name "磁盘快满" --metric disk_used_percent --op ">" --threshold 90 --window 300

neko rules ls                  # 看规则
neko rules toggle --id 1       # 停用/启用
neko alert scan                # 手动评估一次，立刻看有没有越界
neko alert ls                  # 看历史告警
neko alert ack --id 3          # 处置一条告警
neko snap                      # 存一份快照
neko snapshots                 # 列出快照
neko token                     # 打印控制台/API 用的 token
```

### 服务探测

```bash
# 每 30 秒探一次本机服务，失败会进告警
neko probe add --name "本地 API" --url http://127.0.0.1:8080/health
neko probe ls
neko probe once              # 立刻手动跑一轮
neko probe toggle --id 1
neko probe rm --id 1
```

探测会记录状态码、延迟和失败原因。某个服务最近 2 分钟全部失败时，规则引擎会发一条
告警；延迟连续偏高（> 500 ms）也会发。

### 告警通道

```bash
neko notify status                 # 看桌面通知 / webhook 是否开着
neko notify desktop on             # macOS 桌面通知（osascript）
neko notify webhook https://hooks.example.com/neko
neko notify test                   # 给启用的通道发一条测试
```

告警触发后，启用的通道会各收到一条。webhook 收到的是 JSON：

```json
{"title": "Neko Watch", "message": "CPU 过高：cpu_percent 当前 91.2，超过阈值 85",
 "alert": {"rule_name": "CPU 过高", "fired_at": "..."}}
```

### 指标

| 指标 | 含义 | 单位 |
| --- | --- | --- |
| `cpu_percent` | 总体 CPU 占用 | % |
| `mem_used_percent` | 内存占用 | % |
| `mem_used_mb` / `mem_total_mb` | 内存已用 / 总量 | MB |
| `disk_used_percent` | 根分区占用 | % |
| `disk_used_gb` / `disk_total_gb` | 磁盘已用 / 总量 | GB |
| `load1` / `load5` / `load15` | 系统负载 | 1 分钟值 |
| `uptime_seconds` | 开机时长 | 秒 |
| `proc_count` | 进程数 | 个 |

## API

所有接口都在 `/api/v1` 下。控制台在同一台机器上访问时会自动带 token；从别的设备访问时加 `X-Neko-Watch-Token: <neko token>`。

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/health` | 存活检查（免 token） |
| GET | `/dashboard` | 当前值 + 历史 + 未处置告警 |
| GET | `/history?kind=cpu_percent` | 某个指标的历史 |
| GET | `/rules` / POST `/rules` | 规则列表 / 新建 |
| POST | `/rules/<id>/toggle` | 停用/启用 |
| DELETE | `/rules/<id>` | 删除 |
| GET | `/alerts?limit=50` | 告警列表 |
| POST | `/alerts/<id>/ack` | 标记已处置 |
| GET | `/snapshots` / POST `/snapshots` | 快照列表 / 新建 |
| GET | `/probes` / POST `/probes` | 服务探测列表 / 新建 |
| POST | `/probes/<id>/toggle` | 停用/启用探测 |
| DELETE | `/probes/<id>` | 删除探测 |
| GET | `/notify` / POST `/notify` | 告警通道配置 |
| POST | `/notify/test` | 发一条测试通知 |
| GET | `/report?hours=24` | 完整洞察报告（最新值 + 规则 + 告警 + 探测 + 分析） |
| GET | `/insights?hours=24` | 一段时间的均值、峰值、最忙时段、告警统计、探测成功率 |

## 控制台

单页暗色界面，每 15 秒自动刷新：顶部是 CPU / 内存 / 磁盘 / 负载 / 运行时间 / 进程数，中间是 CPU 与内存的曲线，下面是规则、快照和告警表格。

## 架构

```text
nekohub/
├── collectors.py   本机指标采集（ps / vm_stat / sysctl / shutil）
├── db.py           SQLite schema 与迁移
├── rules.py        阈值规则引擎（窗口 + 冷却，含服务探测）
├── probes.py       服务探测线程（状态码 / 延迟 / 失败原因）
├── notify.py       告警通道（osascript 桌面通知 / webhook）
├── insights.py     洞察：均值、峰值、最忙时段、告警与探测统计
├── mcp.py          MCP stdio 服务（指标 / 告警 / 报告工具）
├── api.py          标准库 ThreadingHTTPServer + 控制台
├── server.py       采集线程 + 规则循环 + HTTP 组装
└── cli.py          命令行入口
```

更细的分层、数据表和扩展点见 [docs/architecture.md](docs/architecture.md)。

## 安全边界

- 默认只监听 `127.0.0.1`，不要把端口直接暴露到公网。
- `~/.nekohub/token` 是控制台和 API 的凭据，别提交到仓库。
- macOS 上指标来自 `ps`、`vm_stat`、`sysctl`、`shutil.disk_usage`，都是只读命令。

## 路线图

- [x] **M1**：采样、SQLite 存储、阈值规则、快照、控制台
- [x] **M2**：服务探测与延迟
- [x] **M3**：告警通道（桌面通知 / webhook）
- [x] **M4**：报告、洞察与 MCP，v1.0.0

v1.0.0 是路线图四个里程碑全部完成的版本：采集 → 探测 → 告警 → 洞察/MCP。

## 开发

```bash
uv venv .venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest -q
```

## 发版

1. 改 `pyproject.toml` 和 `nekohub/__init__.py` 的版本号
2. 在 `CHANGELOG.md` 里加一段 `## vX.Y.Z — 日期`
3. 提交并推送 main，然后打 tag：

```bash
git tag -a v0.2.0 -m "v0.2.0" && git push origin v0.2.0
```

`release.yml` 会校验 tag 与版本号一致，跑测试、构建 wheel/sdist 并创建 Release。

## License

MIT
