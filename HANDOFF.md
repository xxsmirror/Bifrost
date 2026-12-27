# HANDOFF.md — Bifrost 项目交接与进度追踪

## 当前状态
- **阶段**：**Slice 2（多模型自动路由器与完整后端 API / WebSocket）已完成**，准备进入 **Slice 3（MV3 浏览器插件）**。
- **运行环境**：Conda 环境 `bifrost`（Python 3.11），Windows（PowerShell）。
- **仓库状态**：Slice 0 + 1 + 2 代码已就位，待提交 Slice 2 原子 commit。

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

## 下一步任务（Slice 3：MV3 浏览器插件）
- **允许创建/修改的文件**：
  - `extension/`（`manifest.json`、`background.js`、`content.js`、`popup.html`、`popup.js`）
- **禁止修改**：`docs/rules/*`、`docs/spec.md`、`src/`（除非发现明确冲突并经用户确认）。
- **验收标准**：
  1. 在 Edge/Chrome 加载未打包扩展，打开 Hacker News / Reddit 实测。
  2. 滚动不卡顿、本地词典秒出、大模型补全平滑淡入。
  3. 毛玻璃悬浮卡正常显示、点击"认识了"立即全页消标。
  4. Popup 可切 L0–L3 难度与一键导入导出。

## 已知注意事项与防踩坑记录
- Windows PowerShell 不支持 `&&` 连接多条命令，所有运行指令需分多行给出。
- `config/providers.yaml` 与 `data/*.db` 严禁进入 Git 暂存区（`.gitignore` 已覆盖）。
- 离线词典 `ecdict.db` 严禁在启动时全表加载进内存，必须走 SQLite 按需主键查询。
- Slice 0 测试存在一条 Starlette/httpx 弃用告警（`TestClient` 建议 `httpx2`），不影响功能，Slice 1 可择机处理。