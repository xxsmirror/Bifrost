# HANDOFF.md — Bifrost 项目交接与进度追踪

## 当前状态
- **阶段**：**Slice 0（工程脚手架与初始 Commit）已完成**，准备进入 **Slice 1（三库存储层 + 离线英语词典建库与引擎）**。
- **运行环境**：已创建 Conda 环境 `bifrost`（Python 3.11），操作系统为 Windows（PowerShell）。
- **仓库状态**：已 `git init` 并完成 Slice 0 首笔 commit（`master` 分支）。规则文件、`docs/spec.md`、`.gitignore`、`pyproject.toml`、`config/providers.example.yaml`、`src/bifrost/{__init__,config,main}.py`、`tests/test_health.py` 均已就位。

## Slice 0 验收记录（已通过）
1. `pip install -e ".[dev]"` 成功，仅安装 fastapi/uvicorn/httpx/pyyaml + pytest/pytest-asyncio，无重型无关依赖。
2. `pytest -v` 全部通过（2 passed：`test_health_returns_ok`、`test_health_content_type`）。
3. 手动 `uvicorn bifrost.main:app --host 127.0.0.1 --port 18420` 启动正常，`GET /api/health` 返回 200 及版本信息。
4. `git init` 完成并提交首笔原子 commit。

## 下一步任务（Slice 1：三库存储层 + 离线英语词典建库与引擎）
- **允许创建/修改的文件**：
  - `scripts/build_ecdict.py`
  - `src/bifrost/storage/`（`__init__.py`、`user_repo.py`、`cache_repo.py`、`dict_repo.py`）
  - `src/bifrost/lang/`（`__init__.py`、`base.py`、`registry.py`、`en.py`、`generic.py`）
  - `tests/`（文本清洗、词形还原、L0–L3 分级、JSON 脱敏导出与合并导入相关测试）
- **禁止修改**：`docs/rules/*`、`docs/spec.md`（除非发现明确冲突并经用户确认）。
- **验收标准**：
  1. 能离线构建精简 `ecdict.db`（只保留必要字段，严禁全表载入内存）。
  2. 完整单元测试覆盖 L0–L3 难度分级、词形还原、灌水跳过、已掌握词过滤。
  3. 验证导出 JSON 不包含任何 API Key，且导入采用“保留已有 + 合并新增”策略。

## 已知注意事项与防踩坑记录
- Windows PowerShell 不支持 `&&` 连接多条命令，所有运行指令需分多行给出。
- `config/providers.yaml` 与 `data/*.db` 严禁进入 Git 暂存区（`.gitignore` 已覆盖）。
- 离线词典 `ecdict.db` 严禁在启动时全表加载进内存，必须走 SQLite 按需主键查询。
- Slice 0 测试存在一条 Starlette/httpx 弃用告警（`TestClient` 建议 `httpx2`），不影响功能，Slice 1 可择机处理。