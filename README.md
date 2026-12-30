# Bifrost

本地优先的多语言阅读辅助与免费 LLM 路由网关。核心能力：**离线词典毫秒级标注重点难词 + 视口微批调用免费 LLM 补全黑话与大白话大意 + 本地缓存省 Token**，并可作为可选客户端（Odin/Huginn）的零强依赖协同后端。

## 环境与启动

- 运行环境：Windows + Conda 环境 `bifrost`（Python 3.11）。
- 依赖安装（PowerShell，逐行执行）：

```powershell
conda activate bifrost
pip install -e ".[dev]"
```

- 开发态直接启动：

```powershell
conda activate bifrost
uvicorn bifrost.main:app --host 127.0.0.1 --port 18420
```

- 健康检查：`http://127.0.0.1:18420/api/health`（严格仅监听 `127.0.0.1`）。

## Windows 静默后台启停

脚本位于 `scripts/`，日常通过 `pythonw.exe` 无黑框常驻运行：

| 脚本 | 用途 |
| --- | --- |
| `scripts/start_bifrost.bat` | 无黑框后台启动；自动定位 `bifrost` 环境的 `pythonw.exe`（可用环境变量 `BIFROST_PYTHONW` 覆盖）；先查 `data/bifrost.pid` 与 `/api/health`，已在运行则直接退出防多开 |
| `scripts/start_bifrost.vbs` | 隐藏 CMD 窗口调用启动脚本（双击零黑框，也可供开机自启快捷方式使用） |
| `scripts/stop_bifrost.bat` | 按 `data/bifrost.pid` 精准结束后台进程并清理 PID 文件；PID 失效时兜底结束监听 18420 端口的进程 |
| `scripts/toggle_autostart.bat` | 一键在 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup` 创建或移除指向 `start_bifrost.vbs` 的快捷方式 |

运行日志：

- 应用日志：`data/logs/bifrost.log`（`RotatingFileHandler`，单文件 2 MB，保留 3 份历史）。
- uvicorn 控制台日志：`data/logs/uvicorn.log` / `data/logs/uvicorn.err.log`（单文件超 5 MB 会滚动为 `.old`）。
- VBS 隐藏启动输出：`data/logs/launcher.log`。
- `data/bifrost.pid`：服务启动时写入当前进程 PID，关闭时自动清理。

> 说明：`pythonw.exe` 必须携带有效的 stdout/stderr 重定向句柄，否则 uvicorn 会立即退出，因此启动脚本内部通过 PowerShell `Start-Process -RedirectStandardOutput/-RedirectStandardError` 拉起后台进程。

## 配置（`config/providers.yaml`）

仓库仅提交模板 `config/providers.example.yaml`；本地复制为 `config/providers.yaml` 后填入真实 Key（该文件已被 `.gitignore` 忽略）。

- `providers`：按 `priority` 升序排列的 OpenAI 兼容通道池，支持 `proxy`、`max_concurrency`、`cooldown_429_sec`、`max_tokens`、`extra_body`。
- `odin`（可选，Huginn 协同端点）：

```yaml
odin:
  enabled: false
  base_url: "http://127.0.0.1:18421/v1"   # Huginn OpenAI 兼容端点，留空表示不可用
  api_key: ""                              # 可选；本地端点可留空
  model: "bifrost-huginn"                  # 默认路由模型名
  proxy: ""
  timeout_seconds: 4.0
  cooldown_seconds: 30.0
```

### Odin（Huginn）协同模式

1. 在 `config/providers.yaml` 中启用 `odin.enabled: true` 并填写 `base_url`（重启后端加载配置）。
2. 在插件 Popup 打开 **Odin 协同模式（开 / 关）** 开关，或调用接口运行时切换（立即生效，无需重启后端）：

```powershell
Invoke-RestMethod -Method Patch -Uri http://127.0.0.1:18420/api/settings -ContentType 'application/json' -Body '{"odin_collab_enabled": true}'
```

3. 行为：
   - 开关开启且 `odin` 已配置时，LLM 请求优先发往 Huginn；
   - Huginn 未启动（连接拒绝）、读超时或返回 429/5xx 时，自动、静默降级到 Bifrost 自身的独立通道池，并对 Huginn 施加 `cooldown_seconds` 短暂冷却，冷却期内不再等待；
   - `GET /api/health` 返回 `mode`（`odin_collab` / `standalone`）与 `odin_available`；
   - Popup 顶部“运行模式”显示当前走 `Huginn 协同` 还是 `独立通道`。
4. 运行时开关保存在 `data/user.db` 的 `settings.odin_collab_enabled`，导出 JSON 不包含任何 API Key。

## 浏览器插件

在 Edge/Chrome 打开扩展管理页 → 开启“开发人员模式” → “加载已解压的扩展”选择 `extension/`。Popup 可切换难度 L0–L3、段落大意模式、站点开关、导入/导出备份与 Odin 协同开关。

## 本地分析与性能基准

`/api/analyze/local` 对整批段落共享 SQLite 主键查询（`lemmas` 词形还原 + 词条 + 短语 n-gram），不将 `data/dictionary_release.db` 全表载入内存。离线基准脚本：

```powershell
conda activate bifrost
python scripts/bench_local.py
```

- 默认优先连接运行中的 `http://127.0.0.1:18420` 并读取 `data/bifrost.pid` 报告服务端 RSS；后端未启动时自动回退到进程内 TestClient（临时数据目录 + 硬链接真实词典，不污染 `data/`）。
- 模拟 20 段英文文章分别测 L0 与 L2，输出单批耗时（目标平均值 < 50 ms）与常驻内存 RSS。

## 测试

```powershell
conda activate bifrost
pytest -v
```

全部测试 100% 离线（Mock LLM 响应、`tmp_path` 隔离数据库），覆盖词形还原与 L0–L3 分级、429 熔断与单并发溢流、畸形 JSON 降级、缓命中 0 LLM 调用、Odin 协同路由三大场景（关闭 / 优先走 Huginn / 断线降级并冷却）、脱敏导出与合并导入。

## 目录速览

```text
config/       providers.example.yaml（真实 providers.yaml 被忽略）
data/         运行时数据库与日志（user.db / cache.db / dictionary_release.db / logs / bifrost.pid）
docs/         spec.md 与 rules/
scripts/      start/stop/toggle_autostart 脚本、bench_local.py、build_ecdict.py
src/bifrost/  FastAPI 入口、config、events、api/、lang/、llm/、storage/
extension/    Manifest V3 浏览器插件
tests/        pytest 离线测试
```
