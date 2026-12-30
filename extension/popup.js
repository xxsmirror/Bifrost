/* Bifrost popup.js — 控制台：连接状态、站点开关、难度 / 大意同步、流光开关、导入导出。
 *
 * 所有后端请求同样经 background.js 转发，页面内不直接 fetch 127.0.0.1。
 */
(() => {
  'use strict';

  const DEFAULT_DOMAINS = ['news.ycombinator.com'];

  const $ = (id) => document.getElementById(id);

  let tabId = null;
  let host = '';
  let contentReady = false;
  let domains = DEFAULT_DOMAINS.slice();
  let currentDifficulty = 'L2';
  let currentGist = 'subtle';
  let odinCollabEnabled = false;
  let inlineGlossEnabled = false;

  // ---- 通信 ---------------------------------------------------------------
  function api(method, path, body) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage({ type: 'BIFROST_API', method, path, body }, (resp) => {
          if (chrome.runtime.lastError) {
            resolve({
              ok: false,
              status: 0,
              data: null,
              error: chrome.runtime.lastError.message,
            });
            return;
          }
          resolve(resp || { ok: false, status: 0, data: null, error: 'empty_response' });
        });
      } catch (err) {
        resolve({
          ok: false,
          status: 0,
          data: null,
          error: String((err && err.message) || err),
        });
      }
    });
  }

  /** 向当前标签页的 content.js 发消息；脚本未注入时返回 null。 */
  function notifyContent(payload) {
    return new Promise((resolve) => {
      if (tabId === null || tabId === undefined) {
        resolve(null);
        return;
      }
      try {
        chrome.tabs.sendMessage(tabId, payload, (resp) => {
          resolve(chrome.runtime.lastError ? null : resp || null);
        });
      } catch (_err) {
        resolve(null);
      }
    });
  }

  // ---- 小工具 -------------------------------------------------------------
  function normalizeDomains(value) {
    if (!Array.isArray(value)) {
      return DEFAULT_DOMAINS.slice();
    }
    return value
      .filter((d) => typeof d === 'string' && d.trim())
      .map((d) => d.trim().toLowerCase());
  }

  function hostFromUrl(url) {
    try {
      const u = new URL(url);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') {
        return '';
      }
      return u.hostname.toLowerCase();
    } catch (_err) {
      return '';
    }
  }

  function isHostEnabled(h, list) {
    return list.some((d) => h === d || h.endsWith('.' + d));
  }

  function stamp() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    return (
      `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}` +
      `-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
    );
  }

  function dateStamp() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}`;
  }

  function downloadJson(data, filename) {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  // ---- 渲染 ---------------------------------------------------------------
  function renderHealth(res) {
    const dot = $('dot');
    const statusText = $('statusText');
    if (res.ok && res.data && res.data.status === 'ok') {
      const stats = res.data.stats || {};
      dot.className = 'dot on';
      statusText.textContent = `后端已连接 v${res.data.version || ''}`;
      const mode = res.data.mode === 'odin_collab' ? 'odin_collab' : 'standalone';
      $('modeText').textContent = mode === 'odin_collab' ? 'Huginn 协同' : '独立通道';
      $('providers').textContent = (res.data.active_providers || []).join('、') || '无';
      $('cacheHits').textContent = String(
        stats.cache_hits === undefined ? '—' : stats.cache_hits
      );
      $('llmCalls').textContent = String(stats.llm_calls === undefined ? '—' : stats.llm_calls);
      return;
    }
    dot.className = 'dot off';
    statusText.textContent = '后端未连接（127.0.0.1:18420）';
    $('modeText').textContent = '—';
    $('providers').textContent = '—';
    $('cacheHits').textContent = '—';
    $('llmCalls').textContent = '—';
  }

  function renderSite() {
    const btn = $('toggleSite');
    $('host').textContent = host || '当前页面';
    const enabled = Boolean(host) && isHostEnabled(host, domains);
    btn.disabled = !host || !contentReady;
    btn.classList.toggle('on', enabled);
    btn.textContent = enabled ? '暂停本页标注' : '开启本页标注';
  }

  function markSegment(id, value) {
    $(id)
      .querySelectorAll('button[data-v]')
      .forEach((b) => b.classList.toggle('on', b.dataset.v === value));
  }

  function bindSegment(id, handler) {
    $(id).addEventListener('click', (e) => {
      const target = e.target;
      if (!(target instanceof Element)) {
        return;
      }
      const btn = target.closest('button[data-v]');
      if (btn) {
        handler(btn.dataset.v);
      }
    });
  }

  // ---- 设置同步 -----------------------------------------------------------
  async function patchSettings(patch) {
    const res = await api('PATCH', '/api/settings', patch);
    if (!res.ok || !res.data || !res.data.ok) {
      return false;
    }
    await notifyContent({ type: 'BIFROST_SETTINGS_CHANGED', settings: patch });
    return true;
  }

  async function refreshSettings() {
    const res = await api('GET', '/api/settings');
    if (!res.ok || !res.data || !res.data.settings) {
      return;
    }
    const s = res.data.settings;
    if (typeof s.difficulty === 'string') {
      currentDifficulty = s.difficulty;
      markSegment('difficulty', s.difficulty);
    }
    if (typeof s.gist_mode === 'string') {
      currentGist = s.gist_mode;
      markSegment('gistMode', s.gist_mode);
    }
    if (typeof s.odin_collab_enabled === 'string') {
      odinCollabEnabled = s.odin_collab_enabled.toLowerCase() === 'true';
      renderOdin();
    }
    await notifyContent({
      type: 'BIFROST_SETTINGS_CHANGED',
      settings: { difficulty: s.difficulty, gist_mode: s.gist_mode },
    });
  }

  async function onDifficulty(value) {
    markSegment('difficulty', value);
    const res = await api('PATCH', '/api/settings', { difficulty: value });
    if (res.ok && res.data && res.data.ok) {
      currentDifficulty = value;
      // 立刻通知当前页面按新难度无损重渲染（本地词典 + 缓存合并）
      await notifyContent({ type: 'BIFROST_DIFFICULTY_CHANGED', difficulty: value });
      return;
    }
    markSegment('difficulty', currentDifficulty);
    $('statusText').textContent = '难度同步失败';
  }

  async function onGistMode(value) {
    markSegment('gistMode', value);
    const ok = await patchSettings({ gist_mode: value });
    if (ok) {
      currentGist = value;
      return;
    }
    markSegment('gistMode', currentGist);
    $('statusText').textContent = '大意模式同步失败';
  }

  // ---- 站点开关 / 流光开关 ------------------------------------------------
  async function onToggleSite() {
    if (!host) {
      return;
    }
    const willEnable = !isHostEnabled(host, domains);
    const next = new Set(domains);
    if (willEnable) {
      next.add(host);
    } else {
      next.delete(host);
    }
    domains = Array.from(next);
    await chrome.storage.local.set({ enabledDomains: domains });
    renderSite();
    const state = await notifyContent({ type: 'BIFROST_STATE_QUERY' });
    $('siteHint').textContent = state
      ? willEnable
        ? '已开启：滚动页面即可标注'
        : '已暂停：本页原文已无损还原'
      : '当前页面未注入脚本，刷新页面后生效';
  }

  async function onFoil() {
    const next = $('foil').getAttribute('aria-checked') !== 'true';
    $('foil').setAttribute('aria-checked', String(next));
    await chrome.storage.local.set({ foilEnabled: next });
  }

  // ---- 行内微注释开关（默认关闭，切换后即时通知当前页无损重渲染） --------
  function renderInlineGloss() {
    $('inlineGloss').setAttribute('aria-checked', String(inlineGlossEnabled));
    $('inlineGlossLabel').textContent = `行内微注释（${inlineGlossEnabled ? '开' : '关'}）`;
  }

  async function onInlineGloss() {
    inlineGlossEnabled = !inlineGlossEnabled;
    renderInlineGloss();
    await chrome.storage.local.set({ inline_gloss_enabled: inlineGlossEnabled });
    await notifyContent({
      type: 'BIFROST_INLINE_GLOSS_CHANGED',
      enabled: inlineGlossEnabled,
    });
  }

  // ---- Odin 协同开关（运行时生效，无需重启后端） --------------------------
  function renderOdin() {
    $('odinCollab').setAttribute('aria-checked', String(odinCollabEnabled));
    $('odinLabel').textContent = `Odin 协同模式（${odinCollabEnabled ? '开' : '关'}）`;
  }

  async function onOdin() {
    const next = !odinCollabEnabled;
    odinCollabEnabled = next;
    renderOdin();
    const res = await api('PATCH', '/api/settings', { odin_collab_enabled: next });
    if (!res.ok || !res.data || !res.data.ok) {
      odinCollabEnabled = !next;
      renderOdin();
      $('odinHint').textContent = 'Odin 协同开关同步失败';
      return;
    }
    const health = await api('GET', '/api/health');
    renderHealth(health);
    const available = Boolean(health.ok && health.data && health.data.odin_available);
    if (!next) {
      $('odinHint').textContent = '已关闭：仅使用本地独立通道';
    } else if (!available) {
      $('odinHint').textContent = 'Odin 未配置或冷却中，已自动走独立通道';
    } else {
      $('odinHint').textContent = '已开启：优先走 Huginn，断线自动静默降级';
    }
  }

  // ---- 导入导出 -----------------------------------------------------------
  async function onExport() {
    const msg = $('ioMsg');
    msg.textContent = '导出中…';
    const res = await api('GET', '/api/user/export');
    if (!res.ok || !res.data) {
      msg.textContent = '导出失败：后端未响应';
      return;
    }
    const filename = `bifrost-backup-${stamp()}.json`;
    downloadJson(res.data, filename);
    msg.textContent = `已导出 ${filename}`;
  }

  async function onExportCorpus() {
    const msg = $('ioMsg');
    msg.textContent = '导出语料中…';
    const res = await api('GET', '/api/corpus/export');
    if (!res.ok || !res.data) {
      msg.textContent = '导出语料失败：后端未响应';
      return;
    }
    const filename = `bifrost_corpus_${dateStamp()}.json`;
    downloadJson(res.data, filename);
    const count = Array.isArray(res.data.items) ? res.data.items.length : 0;
    msg.textContent = `已导出 ${filename}（${count} 条）`;
  }

  async function onImportFile(file) {
    const msg = $('ioMsg');
    if (!file) {
      return;
    }
    let data = null;
    try {
      data = JSON.parse(await file.text());
    } catch (_err) {
      msg.textContent = '导入失败：不是合法 JSON';
      return;
    }
    msg.textContent = '导入合并中…';
    const res = await api('POST', '/api/user/import', data);
    if (!res.ok || !res.data || !res.data.ok) {
      msg.textContent = '导入失败：后端未响应';
      return;
    }
    const s = res.data.stats || {};
    msg.textContent =
      `合并完成：已掌握词 +${s.known_words_added || 0}，` +
      `收藏 +${s.bookmarks_added || 0}，设置变更 ${s.settings_updated || 0}`;
    await refreshSettings();
  }

  // ---- 启动 ---------------------------------------------------------------
  async function init() {
    $('toggleSite').addEventListener('click', onToggleSite);
    $('inlineGloss').addEventListener('click', onInlineGloss);
    $('foil').addEventListener('click', onFoil);
    $('odinCollab').addEventListener('click', onOdin);
    $('exportBtn').addEventListener('click', onExport);
    $('exportCorpusBtn').addEventListener('click', onExportCorpus);
    $('importBtn').addEventListener('click', () => $('importFile').click());
    $('importFile').addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      onImportFile(file);
      e.target.value = '';
    });
    bindSegment('difficulty', onDifficulty);
    bindSegment('gistMode', onGistMode);

    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tab = tabs && tabs[0] ? tabs[0] : null;
    tabId = tab ? tab.id : null;
    host = hostFromUrl(tab ? tab.url : '');

    const contentState = await notifyContent({ type: 'BIFROST_STATE_QUERY' });
    contentReady = Boolean(contentState);
    if (!host && contentState && contentState.host) {
      host = String(contentState.host).toLowerCase();
    }

    const stored = await chrome.storage.local.get([
      'enabledDomains',
      'foilEnabled',
      'inline_gloss_enabled',
    ]);
    domains = normalizeDomains(stored.enabledDomains);
    $('foil').setAttribute('aria-checked', String(stored.foilEnabled !== false));
    inlineGlossEnabled = stored.inline_gloss_enabled === true;
    renderInlineGloss();

    renderSite();
    if (!host) {
      $('siteHint').textContent = '当前页面不支持注入脚本';
    } else if (!contentState) {
      $('siteHint').textContent = '当前页面未注入脚本，刷新页面后生效';
    }

    const health = await api('GET', '/api/health');
    renderHealth(health);
    await refreshSettings();
    if (odinCollabEnabled) {
      const available = Boolean(health.ok && health.data && health.data.odin_available);
      $('odinHint').textContent = available
        ? '已开启：优先走 Huginn，断线自动静默降级'
        : 'Odin 未配置或冷却中，已自动走独立通道';
    }
  }

  init();
})();
