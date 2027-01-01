# HANDOFF.md — Bifrost 项目交接与进度追踪

## 当前状态
- **阶段**：**审计报告集中修复与收口清理已完成（待人工验收后提交）**（数据契约、安全过滤、WS 鉴权、真实统计、导入事务与死代码清理）。
- **运行环境**：Conda 环境 `bifrost`（Python 3.11，本机位于 `E:\PythonEnvironment\conda\envs\bifrost`），Windows（PowerShell）。
- **仓库状态**：Slice 0–5 已提交；本轮集中修复改动位于工作区，待验收后再执行 `git commit`。

## Slice 0 验收记录（已通过）
1. `pip install -e ".[dev]"` 成功，仅安装 fastapi/uvicorn/httpx/pyyaml + pytest/pytest-asyncio，无重型无关依赖。
2. `pytest -v` 全部通过（2 passed：`test_health_returns_ok`、`test_health_content_type`）。
3. 手动 `uvicorn bifrost.main:app --host 127.0.0.1 --port 18420` 启动正常，`GET /api/health` 返回 200 及版本信息。
4. `git init` 完成并提交首笔原子 commit。

## Slice 1 验收记录（已通过）
1. `scripts/build_ecdict.py`：从 ECDICT CSV 流式裁剪生成精简 `ecdict.db`（仅保留 spec.md 3.3 的 7 字段），无 CSV 时创建空 schema 库；严禁全表载入内存。
2. `src/bifrost/storage/`：
   - `user_repo.py`：known_words / bookmarks / settings 三表 + JSON 脱敏导出（不含 API Key）+ INSERT OR IGNORE 合并导入。
   - `cache_repo.py`：segment_cache / slang_cache 两表，WAL 模式。
   - `dict_repo.py`：只读 `WHERE word IN (...)` 批量主键查询，rank = min(非零 bnc, frq)。
3. `src/bifrost/lang/`：
   - `base.py`：BaseLangEngine 抽象基类 + WordInfo 数据类 + difficulty_rank_threshold。
   - `en.py`：预清洗跳过（URL/代码块/灌水词）+ 轻量词形还原（不规则表 + 规则后缀）+ L0–L3 分级 + 已掌握词过滤 + 去重。
   - `generic.py`：日/韩通用引擎（第一版仅预清洗，交给 LLM）。
   - `registry.py`：语种注册表与回退调度。
4. `pytest -v` 全部通过（52 passed），覆盖文本清洗、词形还原、L0–L3、已掌握词过滤、JSON 脱敏导出与合并导入、黄金样本端到端。
5. 黄金样本（spec.md 6.3）验证通过：段落 2 `This. +1` 被预清洗拦截；段落 1 本地词典标注 shoehorn/footgun/leaky/boilerplate；段落 3 本地无标注（YMMV/no-brainer 交给 LLM）。

## Slice 2 验收记录（已通过）
1. `src/bifrost/llm/`：
   - `client.py`：统一 OpenAI 兼容异步客户端（httpx.AsyncClient），支持按通道独立 proxy。
   - `prompts.py`：英语/日语/通用 System Prompt + build_messages + JSON 解析修复（markdown 围栏提取 + 正则数组提取）。
   - `router.py`：多通道调度（priority 升序）+ 单并发非阻塞溢流 + 429 熔断冷却 + 超时/5xx 短冷却 + 畸形 JSON 降级 + 跨通道重试（最多 3 次）+ event_bus 广播 llm_start/llm_done/provider_switch。
2. `src/bifrost/events.py`：EventBus WebSocket 事件广播总线，桌宠未连接时静默丢弃，死订阅者自动移除。
3. `src/bifrost/api/routes.py`：完整 HTTP API（health、analyze/local、analyze/llm、words/known CRUD、bookmarks CRUD、settings GET/PATCH、user export/import）+ WebSocket /ws/events。
4. `src/bifrost/main.py`：create_app 初始化三库存储 + LLMRouter，挂载 API 路由，lifespan 关闭 LLM 客户端。
5. `pytest -v` 全部通过（77 passed），新增 25 个测试覆盖 429 冷却切流、超时切换、畸形 JSON 降级、markdown 围栏提取、单并发溢流、全通道降级、EventBus 订阅/广播/静默丢弃、API 路由全量。

## Slice 3 验收记录（已通过）
1. `extension/`：MV3 插件完成（background 通信、视口防抖抓取与同屏批处理、两阶段渲染、Shadow DOM 毛玻璃悬浮卡、Popup 难度切换与导入导出）。
2. 本地词典层升级：
   - `dict_repo.py` 优先适配 `data/dictionary_release.db`（`entries` / `lemmas` 两表，大小写兼容、短语查询、`note_json` 解析），兼容旧版 `ecdict.db`。
   - `en.py` 按 `entries.level` 直接分级（L0 标 L0–L3 跳过停用词、L1 标 L1–L3、L2 标 L2–L3、L3 只标 L3），`lemmas` 表优先词形还原，短语动词（`entry_type='phrase'`）按需 n-gram 匹配；已掌握词全局跳过。
   - `WordInfo` / API 返回补充 `full_zh`、`core_image`、`nuances`、`examples`，前端悬浮卡展示并区分“词典 / 重点词 / 黑话”徽章。
3. 前端细节修复：行内微注释与大意思固定正体、微注释左边距 3px；仅带 `note` 的 LLM 词显示“黑话”并触发 SR 流光；同一屏段落合并 `/api/analyze/llm` 批次并跳过纯超链接段落；prompt 大意要求放宽为 1-2 句完整概括。
4. 测试：`pytest -v` 全部通过（93 passed），新增 `tests/test_dictionary_release.py` 覆盖新词库表结构；`BIFROST_DATA_DIR` 支持测试目录隔离。
5. 后续体验修复：`/api/analyze/local` 命中缓存后仍按最新 `difficulty` 合并本地词典结果（LLM 词优先）；Popup 切换难度即时发消息前端无损重渲染并保留大意；悬浮卡升级四档金属位阶与更宽排版，内部独立滚动避免扫光层撑出异常滚动条。

## Slice 4 验收记录（已通过）
1. **Odin（Huginn）协同开关**：
   - `config/providers.example.yaml` 新增可选 `odin` 块（`enabled`/`base_url`/`api_key`/`model`/`proxy`/`timeout_seconds`/`cooldown_seconds`）；`config.py` 解析为 `OdinConfig`，并兼容 `huginn` 别名。
   - `user.db.settings` 新增默认 `odin_collab_enabled=false`；`GET/PATCH /api/settings` 支持布尔运行时切换并即时下发到 `LLMRouter`，无需重启。
   - `llm/router.py`：开关开启且 `odin` 已配置时优先发往 `huginn`；连接拒绝、读超时、429/5xx 或解析失败时静默降级到本地独立通道池并施加 `cooldown_seconds` 冷却，冷却期内直接跳过；`/api/health` 新增 `mode`（`odin_collab`/`standalone`）与 `odin_available`。
   - `extension/popup.html` / `popup.js`：新增紧凑的 `Odin 协同模式（开 / 关）` 开关，顶部状态栏新增“运行模式”显示 `Huginn 协同` / `独立通道`。
2. **Windows 静默后台启停**：
   - `scripts/start_bifrost.bat`：自动定位 bifrost 环境的 `pythonw.exe`（支持 `BIFROST_PYTHONW` 覆盖），通过 `data/bifrost.pid` 与 `/api/health`（curl 带 `--noproxy "*"`）防重复启动，PowerShell `Start-Process -WindowStyle Hidden` 带 stdout/stderr 重定向拉起（实测 pythonw 无有效重定向句柄时 uvicorn 会立即退出），uvicorn 日志超 5 MB 滚动为 `.old`。
   - `scripts/start_bifrost.vbs`：隐藏 CMD 窗口调用启动脚本，便于双击与开机自启。
   - `scripts/stop_bifrost.bat`：按 PID 文件精准结束（校验 python 镜像），兜底按 18420 端口 LISTENING 进程清理，并删除 PID 文件。
   - `scripts/toggle_autostart.bat`：通过 PowerShell 在 Startup 目录创建/移除 `Bifrost.lnk`（指向 `wscript.exe start_bifrost.vbs`）。
   - `main.py`：日志改为写入 `data/logs/bifrost.log`（随 `BIFROST_DATA_DIR` 隔离，2 MB × 4 轮转）；无控制台时（pythonw）不挂载 StreamHandler；启动写入 `data/bifrost.pid`、关闭清理；`.gitignore` 新增 `data/*.pid`。
3. **轻量性能与内存验证**：
   - 新增 `scripts/bench_local.py`：模拟 20 段英文分别测 L0/L2 调用 `/api/analyze/local`，优先 HTTP 连本机后端并读取 PID 报告 RSS，未启动时回退进程内 TestClient（临时目录 + 硬链接真实词典）。
   - 为保证 20 段单批 < 50 ms，新增 `EnEngine.analyze_batch` 整批共享 `lemmas`/词条/短语 n-gram 查词（`routes.py` 的 `/api/analyze/local` 使用整批路径），并将 `DictRepo._lookup_release` 改为两段式大小写兼容查询减少无效候选。
   - 实测（真实后台 HTTP 服务，12 轮）：L0 平均 ~45.7 ms、L2 平均 ~40.0 ms（均 PASS < 50 ms）；常驻内存 RSS ~56–61 MB。
4. **测试与文档**：
   - 新增 `tests/test_odin_collab.py`（配置解析、开关关闭/开启优先 Huginn/ConnectError、ReadTimeout、429 降级并冷却、health 模式字段与运行时 PATCH 切换、未配置时 `odin_available=false`），`test_dictionary_release.py` 新增批量/单段一致性测试。
   - 全量 `pytest -q`：**102 passed**。
   - 新增 `README.md`，补充后台启停、开机自启、Odin 协同配置与基准脚本说明。

## Slice 5 最终收尾验收记录（已通过）
1. **行内微注释默认关闭**：
   - `extension/content.js` / `popup.html` / `popup.js` 新增 `chrome.storage.local.inline_gloss_enabled` 开关，默认 `false`；Popup 提供「行内微注释（开/关）」。
   - 关闭时正文仅保留 `<bifrost-mark>`（极淡底色/细下划线），完全不插入 `<bifrost-gloss>`；悬停词条仍正常弹出金属毛玻璃详情卡。
   - 切换开关即时发送 `BIFROST_INLINE_GLOSS_CHANGED`，当前页无损重渲染并保留已有段落大意。
2. **语料捕获升级**：
   - `user.db.bookmarks` 新增 `capture_type`（默认 `'word'`，支持 `'word'` / `'sentence'`）、`sentence`、`context`、`gist_zh`、`page_title`、`source_url`、`note`、`source`；启动时对旧库自动 `ALTER TABLE` 补齐缺失列。
   - `POST /api/bookmarks`、`GET /api/bookmarks`、`/api/user/export`、`/api/user/import` 完整支持上述字段。
   - `content.js` 实现剥离插件节点后的纯净段落原句提取：按句末标点切出包含目标词的完整 `sentence`，截取前后各一句或所在段落（上限 500 字符）作为 `context`，并附带 `document.title`、`window.location.href`、`gist_zh`。
   - 词卡 `★ 收藏` 自动提交完整语料字段；段落大意条末尾新增极轻 `★ 存句` 按钮，以 `capture_type: "sentence"`、`lemma: ""` 收藏核心原句与大意。
3. **corpus_v1 通用导出**：
   - 新增只读 `GET /api/corpus/export`，支持 `?since=<ISO-8601 UTC>` 增量过滤；`/api/user/export` 保留用于自身备份恢复。
   - 输出 `schema_version: "1.0"`、`exported_at`（UTC ISO-8601 增量游标）、`producer: "bifrost"`、`items`（`fingerprint`、`lang`、`capture_type`、`term`、`lemma`、`sentence`、`context`、`translation_zh`、`hint`、`provenance`）与 `known_lemmas`。
   - `fingerprint` 严格执行 `norm(s)=re.sub(r"\s+"," ",(s or "").strip()).lower()` 死公式；`capture_type == "sentence"` 时 `lemma` 固定为空串。
   - Popup「便携数据」新增「导出语料 (JSON)」，下载 `bifrost_corpus_YYYYMMDD.json`。
4. **测试与验收**：
   - 新增 `tests/test_corpus_capture.py`：覆盖旧库迁移、带原句收藏、纯存句收藏、导入导出完整性、corpus_v1 字段与指纹归一化确定性、`?since=` 增量过滤及非法时间戳 400。
   - 全量 `pytest -v`：**110 passed**；`node --check extension/content.js`、`node --check extension/popup.js` 通过。

## 审计集中修复与收口清理（待验收）
1. **数据契约与游标精度**：
   - `user.db.bookmarks` 新增 `lemma TEXT NOT NULL DEFAULT ''`（旧库启动自动 `ALTER TABLE`），`add_bookmark` 持久化请求 `lemma`（`capture_type="sentence"` 固定空串）；`/api/corpus/export` 使用持久化真实 `lemma`（旧记录为空回退 `term.lower()`），fingerprint 归一化公式保持不变。
   - `created_at` 与 `exported_at` 统一毫秒精度；`?since=` 游标解析为毫秒并使用严格 `>` 比较，消除同秒边界重复。
2. **安全与过滤**：
   - `/api/analyze/local`（含缓存命中合并）与 `/api/analyze/llm` 返回前统一按 `known_words`（`lemma`/`term` 小写）过滤已掌握词。
   - `source_url` 前后端统一剥除 `?query`/`#fragment`，仅存 `scheme://host/path`；同步更新 `docs/rules/40-security.md` 与 `docs/spec.md`。
   - `/ws/events` 握手校验 `Origin`：放行无 `Origin` 与 `chrome-extension://`/`edge-extension://`，拒绝普通 `http(s)` 网页来源；`events.py` 广播每订阅者 2s 发送超时并自动剔除慢/死连接。
   - 非回环监听默认硬拦截（`config.py` + `main.py` lifespan/CLI `--host`），仅 `BIFROST_ALLOW_NON_LOOPBACK=1` 放行。
3. **健壮性与统计**：
   - 分析请求 Schema 统一 `AnalyzeItem`（`id`/`text` 非空必填）；LLM 结果按位置对齐、兼容字符串 `i` 与 0/1 起始偏移并校验 `g`/`w` 类型；启用 `batching.max_items_per_batch` 防呆限制。
   - `/api/health` 返回进程期真实 `cache_hits`/`llm_calls` 计数器与 `bifrost.__version__`。
   - `import_json` 前置字段类型校验（非法返回 400）、显式事务失败自动回滚、settings 值强制转字符串（布尔转小写 `"true"/"false"`）；`SettingsUpdate` 校验 `difficulty`/`gist_mode` 枚举。
   - `extension/content.js` 引入 `generation` 代次计数，丢弃难度切换/重分析后的过期异步响应。
4. **工程卫生**：
   - 移除未调用的 `slang_cache` 表/方法、`theme` 设置项、`daily_exhausted_until` 死代码；`docs/rules/20-coding-standards.md` 日志路径统一为 `data/logs/bifrost.log`。
   - `main.py` lifespan 关闭阶段显式关闭三库 SQLite 连接；`dict_repo.py` 只读 URI 路径 `urllib.parse.quote` 转义；`config.py` 修复字符串 `"false"` 布尔误判。
   - `tests/conftest.py` 强制覆盖 `BIFROST_DATA_DIR` 实现测试环境绝对隔离。
5. **测试**：
   - 新增 `tests/test_hardening_fixes.py` 覆盖 lemma/游标导出、known_words 双路径过滤、非数字 id 与字符串 i 映射、WS Origin 鉴权与慢客户端超时、导入回滚/布尔设置转字符串、source_url 脱敏、非回环 host 拦截/放行、配置布尔解析、词典路径转义。
   - 全量 `pytest -v`：**123 passed**；`node --check extension/content.js`、`popup.js`、`background.js` 全部通过。

## 下一步任务
- 本轮审计修复待人工验收后执行原子 `git commit`；后续新需求请另起切片规划，保持“确定性优先、AI 兜底”与测试离线隔离纪律。

## 已知注意事项与防踩坑记录
- Windows PowerShell 不支持 `&&` 连接多条命令，所有运行指令需分多行给出。
- `config/providers.yaml` 与 `data/*.db` 严禁进入 Git 暂存区（`.gitignore` 已覆盖）。
- 离线词典（优先 `dictionary_release.db`，回退 `ecdict.db`）严禁在启动时全表加载进内存，必须走 SQLite 按需主键查询。
- 测试涉及三库时务必保持 `tmp_path` / `BIFROST_DATA_DIR` 隔离，避免受真实 `data/user.db` 设置影响。
- Slice 0 测试存在一条 Starlette/httpx 弃用告警（`TestClient` 建议 `httpx2`），不影响功能，Slice 1 可择机处理。
- Windows 下 `pythonw.exe` 无控制台，若不用 `Start-Process -RedirectStandardOutput/-RedirectStandardError` 提供有效 stdout/stderr 句柄，uvicorn 会立即退出；且 `start "..." pythonw >> log` 的重定向不会传递给子进程。
- 非交互环境（脚本/CI）下 `timeout /t` 会因输入重定向报错，批处理等待应使用 `ping -n 2 127.0.0.1 >nul`。
- 本机若配置了系统代理，脚本内 curl 探测 `127.0.0.1` 需加 `--noproxy "*"`，Python 侧 httpx 已统一 `trust_env=False`。