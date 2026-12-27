# 10 - Architecture

## 仓库目录结构

    Bifrost/
      AGENTS.md
      HANDOFF.md
      pyproject.toml
      config/
        providers.example.yaml   # 提交到 Git 的配置模板
        providers.yaml           # 本地真实配置（严禁提交）
      data/                      # 运行时数据目录（严禁提交）
        user.db                  # 个人资产库（可便携迁移）
        cache.db                 # 可再生翻译与黑话缓存库
        ecdict.db                # 只读离线英语词典库
      docs/
        spec.md
        rules/
      scripts/
        build_ecdict.py          # 将原始词典裁剪构建为只读 ecdict.db
        start_bifrost.bat        # Windows 无黑框一键启动
        stop_bifrost.bat         # 一键停止后台进程
        toggle_autostart.bat     # 开关 Windows 开机自启
      src/
        bifrost/
          main.py                # FastAPI 入口、生命周期与路由挂载
          config.py              # 读取配置与环境变量
          events.py              # 本地 WebSocket 事件广播总线（供桌宠等订阅）
          storage/
            user_repo.py         # user.db 读写与 JSON 导入导出
            cache_repo.py        # cache.db 段落与黑话缓存
            dict_repo.py         # ecdict.db 只读按需查询
          lang/
            base.py              # 语言引擎抽象基类 BaseLangEngine
            registry.py          # 语种注册表与回退调度
            en.py                # 英语引擎（本地词形还原 + ECDICT + 词频分级）
            generic.py           # 通用轻装引擎（日/韩等先走纯 LLM 爆破）
          llm/
            router.py            # 多通道调度、单并发保护、429 熔断与溢流切换
            client.py            # 统一 OpenAI 兼容异步客户端（支持按通道独立代理）
            prompts.py           # 按语种加载极简压缩提示词与 JSON 解析修复
          api/
            routes.py            # HTTP 接口与 WebSocket 端点
      extension/                 # Manifest V3 浏览器插件（独立前端）
        manifest.json
        background.js            # 负责与 127.0.0.1 后端通信与状态探测
        content.js               # 视口防抖抓取、两阶段渲染、Shadow DOM 交互
        popup.html               # 快速切换难度、开关站点、导入导出入口
        popup.js
      tests/

## 核心架构边界

1. **三库物理分离（严禁混表）**
   - `user.db`：仅存用户个人资产（已掌握词、收藏夹、偏好设置），体积保持在 KB 级，随时可单文件拷走或导出 JSON。
   - `cache.db`：仅存网页段落分析结果与模型沉淀的黑话词条，删除后不影响用户资产，可自动重建。
   - `ecdict.db`：严格只读，按需主键查询，**严禁在启动时将全表载入 Python 内存**。

2. **语言无关核心（Multi-language Ready）**
   - `user.db` 与 `cache.db` 的所有业务表必须包含 `lang` 字段（如 `en`、`ja`、`ko`）。
   - 任何语言专属逻辑（分词、词形还原、离线词典）必须封装在 `src/bifrost/lang/` 下实现 `BaseLangEngine`，禁止污染 `api/`、`storage/` 或 `llm/router.py`。

3. **两阶段处理与微批打包**
   - 前端将视口内停留超过 300ms 的未处理段落打包（8–12 段一批）发给后端。
   - 阶段一（离线毫秒级）：本地引擎先过滤灌水文本/代码块，查 `ecdict.db` 与 `user.db`（跳过已掌握词），立刻返回普通难词。
   - 阶段二（异步 LLM 补全）：先查 `cache.db`，仅将未命中缓存的段落打包发给 `llm/router.py`，返回黑话爆破与粗略大意后写入 `cache.db`。

4. **前端毛玻璃与样式隔离规范**
   - **性能红线**：`backdrop-filter: blur(12px)` 仅允许用于悬浮解释卡和设置面板，**严禁**用于页面内联微注释（内联注释只用轻量半透明背景色）。
   - **护眼红线**：毛玻璃背景透明度保持在 0.82–0.88 之间，自动适配浅色网页（暖白 `rgba(248, 245, 238, 0.86)`）与暗黑网页（柔灰 `rgba(32, 34, 38, 0.84)`）。
   - **样式隔离**：所有悬浮卡片与面板必须挂载在 Shadow DOM 内，避免与宿主网页 CSS 互相污染。

5. **多端解耦（浏览器与桌宠）**
   - 后端仅通过标准 JSON HTTP API 与 `/ws/events` WebSocket 对外通信，严禁在后端代码中硬编码任何特定客户端逻辑。
   - 桌宠未连接时，事件广播静默丢弃，不得报错或阻塞主流程。