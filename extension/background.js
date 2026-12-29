/* Bifrost background.js — 无状态 Service Worker。
 *
 * 唯一职责：把 content.js / popup.js 的请求转发到本机后端（127.0.0.1:18420）。
 * 页面内的 content.js 严禁直接 fetch 后端（规避 HTTPS 页面 CSP 与私有网络拦截），
 * 因此所有跨域请求都集中在这里；本文件不在内存中保存任何业务状态。
 */
'use strict';

const API_BASE = 'http://127.0.0.1:18420';
const ALLOWED_METHODS = new Set(['GET', 'POST', 'PATCH', 'DELETE']);

/** 只允许访问本机后端的 /api/* 路径，杜绝被当作任意 URL 跳板。 */
function isAllowedPath(path) {
  return (
    typeof path === 'string' &&
    path.startsWith('/api/') &&
    !path.startsWith('//') &&
    !path.includes('://')
  );
}

/** 阶段二要跨通道重试，超时放宽；其余接口均为本机毫秒级响应。 */
function timeoutFor(path) {
  return path.startsWith('/api/analyze/llm') ? 60000 : 15000;
}

async function forwardRequest(method, path, body) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutFor(path));
  try {
    const init = { method, signal: controller.signal, headers: {} };
    if (body !== undefined && body !== null && method !== 'GET') {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    const res = await fetch(API_BASE + path, init);
    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_err) {
        data = { raw: text };
      }
    }
    return { ok: res.ok, status: res.status, data, error: null };
  } catch (err) {
    const reason =
      err && err.name === 'AbortError' ? 'timeout' : String((err && err.message) || err);
    return { ok: false, status: 0, data: null, error: reason };
  } finally {
    clearTimeout(timer);
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== 'BIFROST_API') {
    return false;
  }
  const method = typeof msg.method === 'string' ? msg.method.toUpperCase() : 'GET';
  if (!ALLOWED_METHODS.has(method) || !isAllowedPath(msg.path)) {
    sendResponse({ ok: false, status: 0, data: null, error: 'bad_request' });
    return false;
  }
  // 异步响应：必须 return true 保持消息通道开放
  forwardRequest(method, msg.path, msg.body).then(sendResponse);
  return true;
});
