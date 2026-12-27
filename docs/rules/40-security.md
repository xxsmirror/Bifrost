# 40 - Security

## 密钥与隐私保护（最高优先级）
- **严禁硬编码或提交密钥**：所有 API Key 只允许存放在本地 `config/providers.yaml` 或 `.env` 中，这两个文件必须在 `.gitignore` 中被永久忽略。
- **脱敏导出**：个人数据导出功能（JSON 备份）**只导出 `user.db` 中的学习资产与界面偏好**，严禁包含任何 API Key、代理账号或完整浏览历史 URL。
- **日志脱敏**：任何错误堆栈、请求头日志中严禁打印 `Authorization`、`x-api-key` 等敏感字段。

## 本地网络安全
- **严格回环监听**：FastAPI 服务默认且仅允许绑定 `127.0.0.1`（禁止绑定 `0.0.0.0`），防止局域网内其他设备白嫖你的本地 API 额度或读取词库。
- **CORS 白名单**：仅放行 `chrome-extension://*`、`edge-extension://*` 与 `http://127.0.0.1:*` / `http://localhost:*` 来源。

## 浏览器插件前端安全
- **防 XSS 注入**：后端返回的大意、单词释义与黑话说明在渲染进网页或 Shadow DOM 时，**一律使用 `textContent` 或安全的 DOM 节点构造**，严禁直接拼接字符串赋给 `innerHTML`。
- **最小权限原则**：`manifest.json` 只申请必要的 `host_permissions`（本地后端地址与目标站点权限）和 `storage`，不申请读取 Cookie 或无关敏感权限。