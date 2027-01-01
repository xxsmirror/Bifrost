# 20 - Coding Standards

## Python 后端规范
- **版本与类型**：基于 Python 3.11，所有函数签名与 Pydantic 模型必须写完整类型标注（`list[str]`、`str | None` 等现代语法）。
- **异步优先**：HTTP 路由与外部 LLM 调用全部使用 `async/await` 与 `httpx.AsyncClient`；SQLite 查询保持极短事务并开启 WAL 模式，避免长锁。
- **极简依赖**：严禁引入重型 NLP 框架（如 spaCy、NLTK、PyTorch）或重型 ORM；数据库操作直接使用标准库 `sqlite3`，保持常驻内存低于 60 MB。
- **配置驱动**：所有模型通道、代理地址、超时时间、并发上限均从 `config/providers.yaml` 读取，禁止在业务代码中硬编码模型名、URL 或端口号。
- **健壮的 JSON 解析**：免费 Lite 模型偶尔会输出带 markdown 围栏或多余解释的文本，解析器必须具备自动提取合法 JSON 块与单条降级容错能力，单段解析失败不得导致整批崩溃。

## 浏览器插件前端规范
- **零构建起步**：第一版 MV3 插件使用原生现代 ES Module JavaScript + 原生 CSS，不引入 Webpack/Vite/React，保证改完即刷新、体积极小。
- **DOM 零侵入原则**：修改页面文本节点时严禁破坏原有的超链接、点击事件与代码块（`<pre>`、`<code>`、`<a>` 内谨慎处理），并且必须具备一键还原原文的能力。
- **防抖与防重**：使用 `IntersectionObserver` 监听可见段落，已处理节点打上 `data-bifrost-state` 标记，防止滚动时重复触发请求。

## 日志与排错
- 使用标准库 `logging` 输出结构化简明日志，后台运行时写入 `data/logs/bifrost.log`（按大小轮转，防止无限膨胀）。
- 遇到通道 `429`、超时或解析失败时，记录通道名、状态码和冷却时长，但**绝不在日志中打印完整的 API Key**。