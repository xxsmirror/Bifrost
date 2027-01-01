# Bifrost 核心技术规约（v0.1.0）

## 1. 服务基础参数
- 默认监听地址：`http://127.0.0.1:18420`（默认强制仅允许回环地址 `127.0.0.1` / `localhost` / `::1`；仅当环境变量 `BIFROST_ALLOW_NON_LOOPBACK=1` 显式开启时才允许绑定 `0.0.0.0` 或局域网 IP）
- WebSocket 端点：`ws://127.0.0.1:18420/ws/events`
- 配置文件路径：`config/providers.yaml`（仓库只提交 `config/providers.example.yaml`）
- 数据目录：`data/`（`user.db`、`cache.db`、`ecdict.db`）

---

## 2. 配置文件结构（config/providers.example.yaml）

    server:
      host: "127.0.0.1"
      port: 18420
      log_level: "INFO"

    batching:
      max_items_per_batch: 10       # 单次 LLM 请求最多打包段数
      max_words_per_batch: 800      # 单次打包词数上限
      llm_timeout_seconds: 8.0      # 单通道超时阈值

    providers:
      - name: "zhipu_glm_flash"
        enabled: true
        priority: 10                # 数字越小优先级越高
        base_url: "https://open.bigmodel.cn/api/paas/v4"
        api_key: "YOUR_ZHIPU_KEY"
        model: "glm-4.7-flash"
        proxy: ""                   # 留空表示国内直连
        max_concurrency: 1          # 智谱免费通道硬性 1 并发
        cooldown_429_sec: 60

      - name: "groq_fast"
        enabled: true
        priority: 20
        base_url: "https://api.groq.com/openai/v1"
        api_key: "YOUR_GROQ_KEY"
        model: "gpt-oss-20b"
        proxy: "http://127.0.0.1:7897"
        max_concurrency: 2
        cooldown_429_sec: 60

      - name: "gemini_flash_lite"
        enabled: true
        priority: 30
        base_url: "https://generativelanguage.googleapis.com/v1beta/openai"
        api_key: "YOUR_GEMINI_KEY"
        model: "gemini-3.5-flash-lite"
        proxy: "http://127.0.0.1:7897"
        max_concurrency: 2
        cooldown_429_sec: 60

      - name: "openrouter_free"
        enabled: false
        priority: 40
        base_url: "https://openrouter.ai/api/v1"
        api_key: "YOUR_OPENROUTER_KEY"
        model: "meta-llama/llama-3.3-70b-instruct:free"
        proxy: "http://127.0.0.1:7897"
        max_concurrency: 2
        cooldown_429_sec: 90

---

## 3. 三库分离 Schema（SQLite WAL 模式）

### 3.1 `data/user.db`（个人核心资产，可便携导出）

    -- 用户已掌握词汇（标记“认识了”后写入，全网不再标注）
    CREATE TABLE IF NOT EXISTS known_words (
        lang        TEXT NOT NULL,          -- 'en', 'ja', 'ko' 等
        lemma       TEXT NOT NULL,          -- 还原后的词元小写，如 'shoehorn'
        created_at  INTEGER NOT NULL,       -- Unix 秒时间戳
        PRIMARY KEY (lang, lemma)
    );

    -- 收藏夹（好词、黑话或整句，供未来桌宠抽查复习）
    CREATE TABLE IF NOT EXISTS bookmarks (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        lang         TEXT NOT NULL,
        term         TEXT NOT NULL,          -- 收藏的词、短语或整句
        lemma        TEXT NOT NULL DEFAULT '', -- 词元（sentence 收藏固定为空串）
        meaning      TEXT NOT NULL DEFAULT '', -- 贴合语境的简短释义
        capture_type TEXT NOT NULL DEFAULT 'word', -- 'word' | 'sentence'
        sentence     TEXT NOT NULL DEFAULT '', -- 从原文切出的完整原句
        context      TEXT NOT NULL DEFAULT '', -- 所在段落或前后句上下文
        gist_zh      TEXT NOT NULL DEFAULT '', -- 段落大意
        page_title   TEXT NOT NULL DEFAULT '',
        source_url   TEXT NOT NULL DEFAULT '', -- 仅存脱敏后的 scheme://host/path（严禁 query/fragment）
        note         TEXT NOT NULL DEFAULT '', -- 黑话/隐喻补充说明
        source       TEXT NOT NULL DEFAULT '', -- 'dict' | 'llm' | 'sentence'
        source_host  TEXT NOT NULL DEFAULT '', -- 仅存域名如 'news.ycombinator.com'
        review_cnt   INTEGER NOT NULL DEFAULT 0, -- 复习次数
        last_review  INTEGER NOT NULL DEFAULT 0,
        created_at   INTEGER NOT NULL,       -- Unix 毫秒时间戳（增量导出游标统一毫秒精度）
        UNIQUE (lang, term, context)
    );

    -- 用户偏好设置（键值对）
    CREATE TABLE IF NOT EXISTS settings (
        key         TEXT PRIMARY KEY,       -- 如 'difficulty', 'gist_mode', 'odin_collab_enabled'
        value       TEXT NOT NULL
    );

默认 `settings` 初始值：
- `difficulty`: `"L2"`（可选 `L0` / `L1` / `L2` / `L3`）
- `gist_mode`: `"subtle"`（可选 `show` / `subtle` / `alt_hold` / `hide`）
- `odin_collab_enabled`: `"false"`

### 3.2 `data/cache.db`（可再生缓存库）

    -- 段落级 LLM 分析缓存
    CREATE TABLE IF NOT EXISTS segment_cache (
        text_hash   TEXT NOT NULL,          -- SHA256(lang + '|' + normalized_text)
        lang        TEXT NOT NULL,
        gist        TEXT NOT NULL,          -- 一句话粗略大意
        words_json  TEXT NOT NULL,          -- JSON 数组: [["word","short_zh","note"], ...]
        provider    TEXT NOT NULL,          -- 命中的通道名
        created_at  INTEGER NOT NULL,
        PRIMARY KEY (text_hash, lang)
    );

### 3.3 `data/ecdict.db`（只读精简离线英语词典）
通过 `scripts/build_ecdict.py` 从开源 ECDICT CSV 裁剪生成，只保留必要字段以压缩体积并加快索引：

    CREATE TABLE IF NOT EXISTS dict_en (
        word        TEXT PRIMARY KEY,       -- 小写英文单词
        phonetic    TEXT DEFAULT '',        -- 音标
        short_zh    TEXT NOT NULL,          -- 清洗裁剪后的简短中文义（<= 12字）
        full_zh     TEXT NOT NULL,          -- 完整简要释义（用于悬浮卡片）
        bnc_rank    INTEGER DEFAULT 0,      -- 英国国家语料库词频排名（越小越常见，0表示极生僻/未收录）
        frq_rank    INTEGER DEFAULT 0,      -- 当代语料库词频排名
        exchange    TEXT DEFAULT ''         -- 词形变形映射（可选）
    );

**严禁将 `dict_en` 全表载入 Python 内存**，每次按需使用 `WHERE word IN (?, ?, ...)` 批量主键查询。

---

## 4. 文本清洗、英语引擎与 L0–L3 难度分级

### 4.1 预清洗与跳过规则（0 Token 拦截）
收到前端段落后，后端先做本地判定，符合以下任一条件直接标记 `skipped: true`（不查词典、不发 LLM）：
1. 去除 URL 和行内代码后，有效字符少于 12 个或英文单词数少于 4 个（如 `This.`, `+1`, `Agreed 100%`, `lol`）。
2. 纯数字、纯符号、纯代码块或纯引用行（以 `>` 开头且不含新内容）。

### 4.2 英语轻量词形还原（不引入 NLTK/spaCy）
按以下低成本顺序尝试命中 `ecdict.db`（命中即停）：
1. 原词小写直接查表（如 `footgun`、`leaky`）。
2. 内置极简不规则动词/名词小表（约 150 个高频词，如 `went -> go`、`mice -> mouse`、`built -> build`）。
3. 规则后缀剥离尝试：`-ies -> -y`、`-es -> ""`、`-s -> ""`、`-ied -> -y`、`-ed -> "" / -e`、`-ing -> "" / -e`、双写辅音去重（`running -> run`）。

### 4.3 L0–L3 难度切分线（基于词频排名 `rank = min(非零的 bnc_rank, frq_rank)`）
若词元已存在于 `user.db.known_words`，**任何档位一律跳过不标**。
否则按当前难度判定是否由本地词典标出：
- **L0（零基础）**：跳过最基础 `rank <= 500` 的高频词及常见虚词（冠词/介词/代词），其余全部标出。默认 `gist_mode = show`。
- **L1（日常基础）**：跳过 `rank <= 2000`，标出 `rank > 2000` 或 `rank == 0` 的词。默认 `gist_mode = subtle`。
- **L2（语感进阶，默认）**：跳过 `rank <= 5000`，标出 `rank > 5000` 或 `rank == 0` 的词。默认 `gist_mode = subtle` 或 `alt_hold`。
- **L3（黑话深水区）**：跳过 `rank <= 9000`，本地词典仅标极生僻词，主要依赖 LLM 爆破黑话与隐喻。默认 `gist_mode = hide`。

---

## 5. 多模型自动路由器（llm/router.py）状态机

每个启用的 Provider 在内存中维护轻量状态对象：
- `semaphore`: `asyncio.Semaphore(max_concurrency)`
- `cooldown_until`: `float`（Unix 时间戳，大于当前时间则处于冷却中）
- `in_flight`: `int`（当前正在执行的请求数）

### 调度与溢流规则（核心防卡顿）
1. 将所有 `enabled == True` 且未处于冷却/休眠状态的 Provider 按 `priority` 升序排列。
2. **单并发非阻塞溢流**：如果当前最高优先级通道（如智谱 `max_concurrency: 1`）的 `in_flight >= max_concurrency`，且后面**存在其他空闲可用通道**，则**立刻跳过它、溢流到下一个空闲通道**，避免排队卡顿；只有当所有通道都满载时，才等待最高优先级通道释放锁。
3. **错误处理与无感重试**：
   - 返回 HTTP `429`：标记 `cooldown_until = now + cooldown_429_sec`，向 `/ws/events` 广播 `provider_switch` 事件，立刻切下一个可用通道重试当前批次（单批次最多跨通道尝试 3 次）。
   - 返回超时或 5xx：标记短冷却 30 秒，切下一个通道重试。
   - 返回 JSON 格式损坏：尝试正则提取 `[...]` 数组；仍失败则仅降级该批次（保留本地离线词典结果，不报错中断前端）。
   - 若所有通道均不可用：返回 `llm_status: "degraded"`，前端依然完整展示本地词典爆破结果。

---

## 6. 极简 LLM 提示词协议与黄金测试样本

### 6.1 英语 System Prompt（压缩版，约 130 Token）

    你是外语社区阅读辅助器。对输入的编号英文段落，仅输出合法 JSON 数组，严禁输出任何解释或多余文字。
    每项格式：{"i":编号,"g":"一句接地气的大白话粗略大意","w":[["原文词或短语","2-6字贴合语境中文义","可选:若为黑话/隐喻补15字内解释"]]}
    规则：
    1. 跳过普通初高中基础词；重点抓生僻词、熟词僻义、俚语、缩写和圈内黑话。
    2. 每段最多挑 5 个词；若整段无难点词，"w" 可为空数组 []。
    3. 大意追求通顺好懂、保留语气，不做书面翻译腔。

### 6.2 日/韩语通用轻装 Prompt（第一版直接可用）
通过 `lang` 切换对应简短规则，例如日语（`ja`）要求 `w` 的第二项格式为 `"假名读音·2-6字中文义"`，方便直接标出汉字读音与网络流行语。

### 6.3 黄金测试样本（供单元测试与人工校验）

输入批次（`lang = "en"`, `difficulty = "L2"`）：

    1: We tried to shoehorn a legacy ORM into this microservice, and it quickly turned into a maintenance footgun. Honestly, the abstraction is too leaky to justify the boilerplate.
    2: This. +1
    3: YMMV, though — if you're mostly read-heavy, SQLite is a total no-brainer.

预期系统行为：
- 段落 2（`This. +1`）：被预清洗拦截，不发给 LLM，返回 `skipped: true`。
- 段落 1 与 3：打包成 1 次 LLM 请求，合并本地词典与 LLM 返回结果：
  - 段落 1 `g`：硬把老 ORM 塞进微服务结果维护老坑自己，这层抽象漏得太厉害，不值当写那么多模板代码。
  - 段落 1 重点词含：`shoehorn`（硬塞进）、`footgun`（坑己设计）、`leaky`（漏出底层）、`boilerplate`（模板废代码）。
  - 段落 3 `g`：不过各人情况不一样——如果你主要是读多写少，选 SQLite 闭眼上就行。
  - 段落 3 重点词含：`YMMV`（因人而异，原指油耗不同）、`no-brainer`（闭眼选/不用动脑）。

---

## 7. 本地 HTTP API 与 WebSocket 协议（浏览器 & 桌宠通用）

### 7.1 核心 HTTP 接口

1. **`GET /api/health`**
   - 用途：插件图标绿点/红点状态检测、桌宠心跳、查看今日省流统计与当前活跃通道。
   - 返回：`{"status": "ok", "version": "0.1.0", "difficulty": "L2", "active_providers": ["zhipu_glm_flash", "groq_fast"], "stats": {"cache_hits": 42, "llm_calls": 6}}`（`stats` 为进程期真实计数器，`version` 取自 `bifrost.__version__`）

2. **`POST /api/analyze/local`**（阶段一：毫秒级离线爆破）
   - 请求：`{"lang": "en", "difficulty": "L2", "items": [{"id": "p1", "text": "..."}]}`
   - 返回：`{"results": [{"id": "p1", "skipped": false, "cache_hit": true, "gist": "...", "words": [{"term": "shoehorn", "lemma": "shoehorn", "short_zh": "硬塞进", "note": "...", "source": "dict|slang|cache"}]}]}`
   - 说明：若该段落已命中 `cache.db`，直接在阶段一返回完整 `gist` + `words` 并置 `cache_hit: true`，前端无需再发起阶段二请求。

3. **`POST /api/analyze/llm`**（阶段二：异步微批补全黑话与大意）
   - 请求：`{"lang": "en", "items": [{"id": "p1", "text": "..."}]}`（`id`/`text` 必填非空字符串；仅包含阶段一未命中缓存且未跳过的段落；单批数量受 `batching.max_items_per_batch` 防呆限制）
   - 返回：`{"provider": "zhipu_glm_flash", "llm_status": "ok", "results": [{"id": "p1", "gist": "...", "words": [...]}]}`（结果按位置对齐，兼容模型输出字符串 `i` 与 0/1 起始偏移；返回前统一过滤 `user.db.known_words` 已掌握词）

4. **`POST /api/words/known`** / **`DELETE /api/words/known`**
   - 用途：标记/撤销“✓ 认识了”。
   - 请求：`{"lang": "en", "lemma": "shoehorn"}`

5. **`POST /api/bookmarks`** / **`GET /api/bookmarks`** / **`GET /api/bookmarks/random`**
   - 用途：星标收藏好词好句；`/random` 专门供未来桌宠“摸鱼抽查复习”调用。
   - `source_url` 前后端统一脱敏为 `scheme://host/path`（剥除 `?query` 与 `#fragment`），`lemma` 持久化入库。

6. **`GET /api/settings`** / **`PATCH /api/settings`**
   - 用途：读取或全局切换难度（`L0`–`L3`）、大意显隐方式（`gist_mode`）、Odin 协同开关。

7. **`GET /api/user/export`** / **`POST /api/user/import`**
   - 用途：导出/导入 `user.db` 的纯 JSON 备份（**严禁包含 API Key**）。导入先校验字段类型（非法返回 400），在显式事务中执行 `INSERT OR IGNORE` 智能合并，异常自动回滚。

8. **`GET /api/corpus/export`**
   - 通用语料导出（schema_version `1.0`），`?since=` 增量游标统一毫秒精度并使用严格 `>` 比较，`lemma` 使用持久化真实值；`exported_at` 为 UTC ISO-8601 毫秒时间戳。

### 7.2 WebSocket 事件总线（`/ws/events`，供桌宠等外部端订阅）
握手阶段校验 `Origin`：放行无 `Origin` 与 `chrome-extension://`、`edge-extension://` 来源，拒绝普通 `http://` / `https://` 网页来源（403 关闭）。广播对每个订阅者单次发送设置 2 秒超时，超时或异常即剔除死连接，绝不阻塞主流程。
服务端主动推送轻量 JSON 消息：
- `{"type": "llm_start", "provider": "zhipu_glm_flash", "batch_size": 8}`
- `{"type": "llm_done", "provider": "zhipu_glm_flash", "latency_ms": 1120}`
- `{"type": "provider_switch", "from": "zhipu_glm_flash", "to": "groq_fast", "reason": "429"}`
- `{"type": "word_known", "lang": "en", "lemma": "shoehorn", "total_known": 128}`
- `{"type": "bookmark_added", "lang": "en", "term": "footgun"}`

---

## 8. 浏览器插件前端交互与视觉规范（extension/）

- **首个试点站点**：优先适配 **Hacker News (`news.ycombinator.com`)** 与 **Reddit (`reddit.com`)**，并提供“当前域名一键启用/暂停”按钮，支持扩展至任意英文网页。
- **视口触发策略**：`IntersectionObserver` 监听正文段落（如 `.commtext`、`<p>`），停留在可视区超过 `300ms` 才收集入队；每 `400ms` 或攒满 10 段触发一次后端请求。
- **两阶段无抖动渲染**：
  - 阶段一：给命中词加上轻柔半透明高亮与小号行内微注释（**不用 `backdrop-filter`**，纯半透明底色保证 60fps 滚动）。
  - 阶段二：黑话与粗略大意平滑淡入（CSS `opacity` 过渡）。
- **Shadow DOM 毛玻璃悬浮卡**：
  - 鼠标悬停高亮词 `120ms` 后弹出，使用 `backdrop-filter: blur(12px)`。
  - 浅色网页底色：`rgba(248, 245, 238, 0.86)` + `1px solid rgba(0, 0, 0, 0.08)`。
  - 暗黑网页底色：`rgba(32, 34, 38, 0.84)` + `1px solid rgba(255, 255, 255, 0.12)`。
  - 卡片内含：原词/音标、语境短义、黑话补充说明、以及两个按钮：`[✓ 认识了]`（立刻移除当前页该词所有标注）和 `[★ 收藏]`。

---

## 9. 分切片开发计划（严格按顺序推进）

### Slice 0：工程脚手架与初始 Commit
- **范围**：`pyproject.toml`、`config/providers.example.yaml`、空模块骨架、`GET /api/health` 最小 FastAPI 入口、基础 `pytest` 验证。
- **验收**：`conda activate bifrost` 安装依赖后，`pytest` 通过，本地启动能访问 `/api/health`。完成后打第一个 `git commit`。

### Slice 1：三库存储层 + 离线英语词典建库与引擎
- **范围**：`scripts/build_ecdict.py`、`src/bifrost/storage/`（`user_repo.py`、`cache_repo.py`、`dict_repo.py`）、`src/bifrost/lang/`（`base.py`、`registry.py`、`en.py`、`generic.py`）。
- **验收**：能离线构建精简 `ecdict.db`；完整单元测试覆盖 L0–L3 难度分级、词形还原、灌水跳过、已掌握词过滤、以及 JSON 脱敏导出与合并导入。

### Slice 2：多模型自动路由器与完整后端 API / WebSocket
- **范围**：`src/bifrost/llm/`（`client.py`、`prompts.py`、`router.py`）、`src/bifrost/events.py`、`src/bifrost/api/routes.py`。
- **验收**：离线 Mock 测试覆盖 `429` 冷却切流、单并发溢流、畸形 JSON 容错、缓存命中 0 LLM 调用、以及 `/ws/events` 广播；可选用真实免费 Key 跑通 1 次黄金样本实测。

### Slice 3：MV3 浏览器插件（毛玻璃两阶段交互闭环）
- **范围**：`extension/` 全部文件（`manifest.json`、`background.js`、`content.js`、`popup.html`、`popup.js`）。
- **验收**：在 Edge/Chrome 加载未打包扩展，打开 Hacker News / Reddit 实测：滚动不卡顿、本地词典秒出、大模型补全平滑淡入、毛玻璃悬浮卡正常显示、点击“认识了”立即全页消标、Popup 可切 L0–L3 难度与一键导入导出。

### Slice 4：Windows 无感常驻与收尾打磨
- **范围**：`scripts/start_bifrost.bat`、`scripts/stop_bifrost.bat`、`scripts/toggle_autostart.bat`（基于 `pythonw.exe` 无黑框运行）、内存与空载 CPU 压测、文档收尾。
- **验收**：双击无黑框启动，任务管理器确认空载 CPU 0%、内存 <= 60 MB，开机自启切换正常，全套 `pytest` 通过并打 `v0.1.0` 封板标签。