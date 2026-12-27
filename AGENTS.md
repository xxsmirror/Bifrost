# AGENTS.md — Bifrost 编码协作总入口

你正在协助开发 **Bifrost**（本地优先的多语言阅读辅助与免费 LLM 路由网关）。
开始任何任务前，**必须按顺序阅读**以下文档：

1. `docs/rules/00-project-context.md`（项目定位、核心原则与运行环境）
2. `docs/rules/10-architecture.md`（模块边界、三库分离、多语言与多端解耦规范）
3. `docs/rules/20-coding-standards.md`（代码风格、低内存红线与 Windows PowerShell 规范）
4. `docs/rules/30-testing.md`（测试标准与离线 Mock 要求）
5. `docs/rules/40-security.md`（密钥保护、本地监听与前端安全红线）
6. `docs/spec.md`（当前版本的精确数据模型、接口协议与切片计划）
7. `HANDOFF.md`（当前切片进度、已踩坑记录与下一步任务）

## 核心工作流纪律

- **严格切片执行**：每次只修改当前指令允许的目录和文件，严禁顺手重构无关模块。
- **确定性优先，AI 兜底**：凡是能靠本地规则、正则、SQLite 离线词典解决的，绝不消耗外部 LLM Token。
- **命令兼容 Windows PowerShell**：所有给用户执行的终端命令必须兼容 PowerShell（禁止使用 Unix 风格的 `PYTHONPATH=src` 行内赋值或 `&&` 连接符，统一分多行书写）。
- **验证闭环**：每个切片完成后，必须运行自动化测试（`pytest`）并给出清晰的人工验收步骤，经确认后再更新 `HANDOFF.md` 并提交原子 `git commit`。