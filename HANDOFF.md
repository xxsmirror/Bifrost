# HANDOFF.md — Bifrost 项目交接与进度追踪

## 当前状态
- **阶段**：Step 1（蓝图与规约制定）已完成，准备进入 **Slice 0（工程脚手架与初始 Commit）**。
- **运行环境**：已创建 Conda 环境 `bifrost`（Python 3.11），操作系统为 Windows（PowerShell）。
- **仓库状态**：规则文件（`AGENTS.md`、`docs/rules/*`）、`docs/spec.md` 与 `.gitignore` 已就位，尚未创建 `src/` 与 `pyproject.toml`。

## 下一步任务（Slice 0）
- **允许创建/修改的文件**：
  - `pyproject.toml`
  - `config/providers.example.yaml`
  - `src/bifrost/__init__.py`
  - `src/bifrost/config.py`
  - `src/bifrost/main.py`
  - `tests/test_health.py`
- **禁止修改**：`docs/rules/*`、`docs/spec.md`（除非发现明确冲突并经用户确认）。
- **验收标准**：
  1. 在 `bifrost` Conda 环境下执行 `pip install -e ".[dev]"` 成功，无重型无关依赖。
  2. 执行 `pytest -v` 全部通过（覆盖 `GET /api/health` 返回 200 及版本信息）。
  3. 手动运行 `uvicorn bifrost.main:app --host 127.0.0.1 --port 18420` 能正常启动并访问 `/api/health`。
  4. 验收通过后执行 `git init`（若尚未初始化）并完成首笔 `git commit`。

## 已知注意事项与防踩坑记录
- Windows PowerShell 不支持 `&&` 连接多条命令，所有运行指令需分多行给出。
- `config/providers.yaml` 与 `data/*.db` 严禁进入 Git 暂存区。
- 离线词典 `ecdict.db` 严禁在启动时全表加载进内存，必须走 SQLite 按需主键查询。