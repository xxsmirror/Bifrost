/* Bifrost content.js — 视口防抖抓取、两阶段无抖动渲染、Shadow DOM 悬浮卡。
 *
 * 铁律：
 * 1. 所有后端通信一律经 background.js 转发（严禁在页面内直接 fetch 127.0.0.1）。
 * 2. 后端返回的释义 / 黑话说明 / 大意一律用 textContent 写入，严禁拼 innerHTML。
 * 3. 标注必须 100% 无损可还原（关闭插件或点"认识了"时原文一字不差）。
 */
(() => {
  'use strict';

  if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.id) {
    return;
  }

  // ---- 常量 --------------------------------------------------------------
  const DEFAULT_DOMAINS = ['news.ycombinator.com'];
  const DWELL_MS = 300; // 视口停留阈值
  const FLUSH_MS = 400; // 微批打包间隔
  const BATCH_MAX = 10; // 单批段数上限
  const HOVER_DELAY_MS = 120; // 悬停多久弹卡
  const HIDE_DELAY_MS = 140; // 移出后多久收卡
  const MIN_GENERIC_LEN = 24; // 通用站点段落最小长度（HN 交给后端判定）
  const CONTEXT_MAX = 500; // 收藏时截取的上下文长度上限

  const DIFFICULTIES = ['L0', 'L1', 'L2', 'L3'];
  const GIST_MODES = ['show', 'subtle', 'alt_hold', 'hide'];

  // 遍历文本节点时严格跳过的宿主元素（保护链接、代码块与已标注节点）
  const SKIP_SELECTOR =
    'a, code, pre, button, input, textarea, script, style, ' +
    'bifrost-mark, bifrost-gloss, bifrost-gist';
  // 通用站点上不值得标注的容器
  const GENERIC_SKIP_SELECTOR = 'nav, header, footer, aside, pre, code, form, a, button';

  // ---- 运行时状态（仅本页面内存，不做跨页面持久化）------------------------
  const state = {
    enabled: false,
    running: false,
    lang: 'en',
    difficulty: 'L2',
    gistMode: 'subtle',
    foil: true,
    inlineGloss: false, // 行内微注释默认关闭
  };

  let io = null;
  let mo = null;
  let moTimer = null;
  let localTimer = null;
  let llmTimer = null;
  let dwellTimer = null;
  let generation = 0; // 代次计数：stop/start/reanalyze 自增，用于丢弃过期异步响应
  let localQueue = [];
  let llmQueue = [];
  let observed = new WeakSet();
  const dwellPending = new Set(); // 等待停留阈值的一屏元素
  const cleanText = new WeakMap(); // 段落元素 -> 入队时的干净文本（收藏上下文用）
  const knownLemmas = new Set(); // 本页已点"认识了"的 lemma
  const regexCache = new Map();

  // ---- 与 background 通信 -------------------------------------------------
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

  // ---- 小工具 -------------------------------------------------------------
  function normalizeDomains(value) {
    if (!Array.isArray(value)) {
      return DEFAULT_DOMAINS;
    }
    return value
      .filter((d) => typeof d === 'string' && d.trim())
      .map((d) => d.trim().toLowerCase());
  }

  function isHostEnabled(host, domains) {
    const h = String(host || '').toLowerCase();
    return domains.some((d) => h === d || h.endsWith('.' + d));
  }

  /** source_url 脱敏：剥除 query 与 fragment，仅保留 scheme://host/path（防 Token/搜索词入库）。 */
  function sanitizeSourceUrl(raw) {
    try {
      const u = new URL(raw);
      return u.origin + u.pathname;
    } catch (_err) {
      return String(raw || '').split('#')[0].split('?')[0];
    }
  }

  function detectLang() {
    const raw = (document.documentElement.getAttribute('lang') || '').toLowerCase();
    const base = raw.split(/[-_]/)[0];
    if (base === 'ja' || base === 'ko') {
      return base;
    }
    return 'en';
  }

  function fadeIn(els) {
    if (!els.length) {
      return;
    }
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        for (const el of els) {
          el.classList.add('bf-in');
        }
      });
    });
  }

  // ---- 词条归一化（兼容后端两种返回形态）---------------------------------
  // 阶段一本地词典返回对象：{term, lemma, short_zh, note, source, full_zh, core_image, nuances, examples}
  // 缓存 / 阶段二返回数组：[term, short_zh, note?]
  function normalizeWords(raw, defaultSource) {
    if (!Array.isArray(raw)) {
      return [];
    }
    const out = [];
    for (const w of raw) {
      let term = '';
      let lemma = '';
      let shortZh = '';
      let note = '';
      let fullZh = '';
      let coreImage = '';
      let nuances = '';
      let level = '';
      let examples = [];
      let source = defaultSource;
      if (Array.isArray(w)) {
        term = String(w[0] === undefined || w[0] === null ? '' : w[0]);
        shortZh = String(w[1] === undefined || w[1] === null ? '' : w[1]);
        note = String(w[2] === undefined || w[2] === null ? '' : w[2]);
      } else if (w && typeof w === 'object') {
        term = String(w.term === undefined || w.term === null ? '' : w.term);
        lemma = String(w.lemma === undefined || w.lemma === null ? '' : w.lemma);
        shortZh = String(w.short_zh === undefined || w.short_zh === null ? '' : w.short_zh);
        note = String(w.note === undefined || w.note === null ? '' : w.note);
        fullZh = String(w.full_zh === undefined || w.full_zh === null ? '' : w.full_zh);
        coreImage = String(w.core_image === undefined || w.core_image === null ? '' : w.core_image);
        nuances = String(w.nuances === undefined || w.nuances === null ? '' : w.nuances);
        level = String(w.level === undefined || w.level === null ? '' : w.level);
        if (Array.isArray(w.examples)) {
          examples = w.examples
            .filter((ex) => ex && typeof ex === 'object')
            .map((ex) => ({
              en: String(ex.en === undefined || ex.en === null ? '' : ex.en).trim(),
              zh: String(ex.zh === undefined || ex.zh === null ? '' : ex.zh).trim(),
            }))
            .filter((ex) => ex.en || ex.zh)
            .slice(0, 2);
        }
        if (typeof w.source === 'string' && w.source) {
          source = w.source;
        }
      } else {
        continue;
      }
      term = term.trim();
      if (!term) {
        continue;
      }
      lemma = (lemma || term).trim().toLowerCase();
      if (!lemma) {
        continue;
      }
      // 只有带 note 的 LLM 词才是“黑话”并触发 SR 流光；词典词与普通 LLM 词均为 R
      const isDict = source === 'dict';
      const hasNote = !isDict && Boolean(note.trim());
      const tier = hasNote ? 'SR' : 'R';
      // 四档金属位阶：词典词按 entries.level，LLM 黑话 L3，普通 LLM 重点词 L2
      const levelValid = ['L0', 'L1', 'L2', 'L3'].includes(level);
      const grade = levelValid ? level : (isDict ? 'L2' : (hasNote ? 'L3' : 'L2'));
      out.push({
        term,
        lemma,
        shortZh: shortZh.trim(),
        note: note.trim(),
        fullZh: fullZh.trim(),
        coreImage: coreImage.trim(),
        nuances: nuances.trim(),
        examples,
        source,
        level: levelValid ? level : '',
        grade,
        tier,
      });
    }
    return out;
  }

  // ---- 正文文本节点与区间匹配 ---------------------------------------------
  function collectTextNodes(root) {
    const out = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue || !node.nodeValue.trim()) {
          return NodeFilter.FILTER_REJECT;
        }
        const parent = node.parentElement;
        if (!parent || parent.closest(SKIP_SELECTOR)) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let node = walker.nextNode();
    while (node) {
      out.push(node);
      node = walker.nextNode();
    }
    return out;
  }

  function buildTermRegex(term) {
    if (regexCache.has(term)) {
      return regexCache.get(term);
    }
    const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const left = /^[A-Za-z0-9]/.test(term) ? '(?<![A-Za-z0-9])' : '';
    const right = /[A-Za-z0-9]$/.test(term) ? '(?![A-Za-z0-9])' : '';
    let re = null;
    try {
      re = new RegExp(left + escaped + right, 'gi');
    } catch (_err) {
      re = null;
    }
    regexCache.set(term, re);
    return re;
  }

  function findRanges(text, words) {
    if (!text) {
      return [];
    }
    const ranges = [];
    for (const w of words) {
      const re = buildTermRegex(w.term);
      if (!re) {
        continue;
      }
      re.lastIndex = 0;
      let m = re.exec(text);
      while (m !== null) {
        if (!m[0]) {
          re.lastIndex += 1;
        } else {
          ranges.push({ start: m.index, end: m.index + m[0].length, word: w });
        }
        m = re.exec(text);
      }
    }
    if (!ranges.length) {
      return [];
    }
    // 起点优先，同起点取更长的匹配；重叠区间直接丢弃
    const length = (r) => r.end - r.start;
    ranges.sort((a, b) => a.start - b.start || length(b) - length(a));
    const chosen = [];
    let cursor = 0;
    for (const r of ranges) {
      if (r.start >= cursor) {
        chosen.push(r);
        cursor = r.end;
      }
    }
    return chosen;
  }

  function createMark(word, matchedText) {
    const mark = document.createElement('bifrost-mark');
    mark.textContent = matchedText;
    mark.setAttribute('data-lemma', word.lemma);
    mark.setAttribute('data-tier', word.tier);
    mark.setAttribute('data-grade', word.grade || 'L2');
    mark.setAttribute('data-term', word.term);
    mark.setAttribute('data-short', word.shortZh);
    mark.setAttribute('data-source', word.source);
    if (word.note) {
      mark.setAttribute('data-note', word.note);
    }
    if (word.fullZh) {
      mark.setAttribute('data-full', word.fullZh);
    }
    if (word.coreImage) {
      mark.setAttribute('data-image', word.coreImage);
    }
    if (word.nuances) {
      mark.setAttribute('data-nuances', word.nuances);
    }
    if (word.examples && word.examples.length) {
      mark.setAttribute('data-examples', JSON.stringify(word.examples));
    }
    return mark;
  }

  function applyRanges(node, ranges, item, fade, created) {
    const text = node.nodeValue;
    const frag = document.createDocumentFragment();
    let pos = 0;
    for (const r of ranges) {
      if (r.start > pos) {
        frag.appendChild(document.createTextNode(text.slice(pos, r.start)));
      }
      const mark = createMark(r.word, text.slice(r.start, r.end));
      if (fade) {
        mark.classList.add('bf-fade');
      }
      frag.appendChild(mark);
      created.push(mark);
      item.marked.add(r.word.lemma);
      if (state.inlineGloss && r.word.shortZh && !item.glossed.has(r.word.lemma)) {
        const gloss = document.createElement('bifrost-gloss');
        gloss.textContent = r.word.shortZh; // 安全写入
        if (fade) {
          gloss.classList.add('bf-fade');
        }
        frag.appendChild(gloss);
        created.push(gloss);
        item.glossed.add(r.word.lemma);
      }
      pos = r.end;
    }
    if (pos < text.length) {
      frag.appendChild(document.createTextNode(text.slice(pos)));
    }
    if (node.parentNode) {
      node.parentNode.replaceChild(frag, node);
    }
  }

  function markWords(item, words, fade) {
    const el = item.el;
    if (!el.isConnected || !words.length) {
      return;
    }
    const pending = words.filter(
      (w) => w.term.length >= 2 && !item.marked.has(w.lemma) && !knownLemmas.has(w.lemma)
    );
    if (!pending.length) {
      return;
    }
    const created = [];
    for (const node of collectTextNodes(el)) {
      const ranges = findRanges(node.nodeValue, pending);
      if (ranges.length) {
        applyRanges(node, ranges, item, fade, created);
      }
    }
    if (fade) {
      fadeIn(created);
    }
  }

  // ---- 段落大意 -----------------------------------------------------------
  function renderGist(item, gistText) {
    const el = item.el;
    if (!el.isConnected || !gistText) {
      return;
    }
    let gist = item.gistEl;
    if (!gist) {
      gist = document.createElement('bifrost-gist');
      const toggle = document.createElement('bifrost-gist-toggle');
      toggle.textContent = '大意';
      toggle.setAttribute('role', 'button');
      toggle.setAttribute('tabindex', '0');
      const span = document.createElement('span');
      span.className = 'bf-gist-text';
      const save = document.createElement('bifrost-gist-save');
      save.textContent = '★ 存句';
      save.setAttribute('role', 'button');
      save.setAttribute('tabindex', '0');
      gist.appendChild(toggle);
      gist.appendChild(span);
      gist.appendChild(save);
      el.appendChild(gist);
      item.gistEl = gist;
    }
    const span = gist.querySelector('.bf-gist-text');
    if (span) {
      span.textContent = gistText; // 安全写入
    }
    fadeIn([gist]);
  }

  // ---- 无损还原 -----------------------------------------------------------
  function unwrapMark(mark, removeGloss) {
    const parent = mark.parentNode;
    if (!parent) {
      return;
    }
    if (removeGloss) {
      const next = mark.nextElementSibling;
      if (next && next.tagName === 'BIFROST-GLOSS') {
        next.remove();
      }
    }
    while (mark.firstChild) {
      parent.insertBefore(mark.firstChild, mark);
    }
    parent.removeChild(mark);
    parent.normalize();
  }

  function removeLemma(lemma) {
    const marks = document.querySelectorAll('bifrost-mark');
    marks.forEach((mark) => {
      if (mark.dataset.lemma === lemma) {
        unwrapMark(mark, true);
      }
    });
  }

  function restoreAll() {
    document.querySelectorAll('bifrost-gloss, bifrost-gist').forEach((n) => n.remove());
    document.querySelectorAll('bifrost-mark').forEach((mark) => unwrapMark(mark, false));
    document.querySelectorAll('[data-bifrost-state]').forEach((el) => {
      el.removeAttribute('data-bifrost-state');
    });
  }

  /** 无损撤销所有标注，但保留既有段落大意节点（切换难度重渲染用）。 */
  function restoreMarksKeepGist() {
    document.querySelectorAll('bifrost-gloss').forEach((n) => n.remove());
    document.querySelectorAll('bifrost-mark').forEach((mark) => unwrapMark(mark, false));
  }

  /** 提取段落纯正文（剔除已插入的标注与大意节点）。 */
  function paragraphText(el) {
    return collectTextNodes(el)
      .map((node) => node.nodeValue || '')
      .join(' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  /** 段落原始纯文本：优先取入队缓存（绝不含 bifrost-gloss / 大意节点）。 */
  function cleanParagraphText(el) {
    if (!el) {
      return '';
    }
    const cached = cleanText.get(el);
    if (typeof cached === 'string' && cached) {
      return cached;
    }
    const parts = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const parent = node.parentElement;
        if (parent && parent.closest('bifrost-gloss, bifrost-gist')) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let node = walker.nextNode();
    while (node) {
      if (node.nodeValue) {
        parts.push(node.nodeValue);
      }
      node = walker.nextNode();
    }
    return parts.join(' ').replace(/\s+/g, ' ').trim();
  }

  /** 按句末标点切分原句（保留句末标点与闭合引号/括号）。 */
  function splitSentences(text) {
    const clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (!clean) {
      return [];
    }
    const out = [];
    const re = /[^.!?。！？]*[.!?。！？]+(?:["'”’)\]]+)?|[^.!?。！？]+$/g;
    let match = re.exec(clean);
    while (match !== null) {
      const sentence = match[0].trim();
      if (sentence) {
        out.push(sentence);
      }
      match = re.exec(clean);
    }
    return out.length ? out : [clean];
  }

  /** 从段落纯文本中精准切出包含目标词的完整原句。 */
  function extractSentence(paragraph, term) {
    const sentences = splitSentences(paragraph);
    if (!sentences.length) {
      return '';
    }
    const candidate = String(term || '').trim();
    if (candidate) {
      const re = buildTermRegex(candidate);
      const lower = candidate.toLowerCase();
      for (const sentence of sentences) {
        if (re) {
          re.lastIndex = 0;
          if (re.test(sentence)) {
            return sentence;
          }
        }
        if (sentence.toLowerCase().includes(lower)) {
          return sentence;
        }
      }
    }
    return sentences[0];
  }

  /** 取原句前后各一句作为上下文（上限 500 字符）。 */
  function buildSentenceContext(paragraph, sentence) {
    const clean = String(paragraph || '').replace(/\s+/g, ' ').trim();
    const sentences = splitSentences(clean);
    const idx = sentences.indexOf(sentence);
    let context = clean;
    if (idx >= 0 && sentences.length > 1) {
      const start = Math.max(0, idx - 1);
      const end = Math.min(sentences.length, idx + 2);
      context = sentences.slice(start, end).join(' ');
    }
    return context.replace(/\s+/g, ' ').trim().slice(0, CONTEXT_MAX);
  }

  /** 取段落首句作为“存句”的核心原句。 */
  function extractCoreSentence(paragraph) {
    const sentences = splitSentences(paragraph);
    return sentences.length ? sentences[0] : String(paragraph || '').trim();
  }

  function getParagraphGist(el) {
    if (!el) {
      return '';
    }
    const span = el.querySelector('bifrost-gist .bf-gist-text');
    return span ? String(span.textContent || '').trim() : '';
  }

  // ---- 抓取与视口防抖 -----------------------------------------------------
  /** 段落内超过 80% 文字都在链接中（如来源链接行），视为纯链接段落跳过。 */
  function isLinkHeavy(el) {
    const total = paragraphText(el).replace(/\s+/g, '').length;
    if (!total) {
      return false;
    }
    let linkChars = 0;
    el.querySelectorAll('a').forEach((a) => {
      linkChars += (a.textContent || '').replace(/\s+/g, '').length;
    });
    return linkChars / total > 0.8;
  }

  function collectCandidates() {
    const host = location.hostname.toLowerCase();
    if (host === 'news.ycombinator.com' || host.endsWith('.ycombinator.com')) {
      return Array.from(document.querySelectorAll('.commtext')).filter(
        (el) => !isLinkHeavy(el)
      );
    }
    return Array.from(document.querySelectorAll('p')).filter((el) => {
      if (el.closest(GENERIC_SKIP_SELECTOR)) {
        return false;
      }
      if (isLinkHeavy(el)) {
        return false;
      }
      return (el.textContent || '').trim().length >= MIN_GENERIC_LEN;
    });
  }

  function observeCandidates(els) {
    if (!io) {
      return;
    }
    for (const el of els) {
      if (observed.has(el)) {
        continue;
      }
      observed.add(el);
      io.observe(el);
    }
  }

  function onIntersect(entries) {
    let added = false;
    for (const entry of entries) {
      const el = entry.target;
      if (entry.isIntersecting) {
        if (!dwellPending.has(el)) {
          dwellPending.add(el);
          added = true;
        }
      } else {
        dwellPending.delete(el);
      }
    }
    if (added && !dwellTimer) {
      // 同一屏同时进入视口的段落共用一个停留计时器，一次性合并入队
      dwellTimer = setTimeout(() => {
        dwellTimer = null;
        const batch = Array.from(dwellPending);
        dwellPending.clear();
        enqueueBatch(batch);
      }, DWELL_MS);
    }
  }

  function enqueueBatch(elements) {
    let changed = false;
    for (const el of elements) {
      if (!state.running || !el.isConnected) {
        continue;
      }
      if (el.hasAttribute('data-bifrost-state')) {
        continue; // 防重复
      }
      if (isLinkHeavy(el)) {
        el.setAttribute('data-bifrost-state', 'skipped');
        continue;
      }
      const text = paragraphText(el);
      if (!text) {
        el.setAttribute('data-bifrost-state', 'skipped');
        continue;
      }
      el.setAttribute('data-bifrost-state', 'queued');
      cleanText.set(el, text);
      localQueue.push({
        el,
        text,
        marked: new Set(),
        glossed: new Set(),
        gistEl: el.querySelector('bifrost-gist') || null,
      });
      changed = true;
    }
    if (!changed) {
      return;
    }
    if (localQueue.length >= BATCH_MAX) {
      flushLocal();
    } else if (!localTimer) {
      localTimer = setTimeout(flushLocal, FLUSH_MS);
    }
  }

  // ---- 阶段一：本地毫秒级爆破 ---------------------------------------------
  async function flushLocal() {
    if (localTimer) {
      clearTimeout(localTimer);
      localTimer = null;
    }
    if (!localQueue.length) {
      return;
    }
    const batch = localQueue.splice(0, BATCH_MAX);
    if (localQueue.length) {
      localTimer = setTimeout(flushLocal, FLUSH_MS);
    }
    const items = batch.map((it, i) => ({ id: String(i + 1), text: it.text }));
    const gen = generation;
    const res = await api('POST', '/api/analyze/local', {
      lang: state.lang,
      difficulty: state.difficulty,
      items,
    });
    if (!state.running || gen !== generation) {
      return;
    }
    const results = res.ok && res.data && Array.isArray(res.data.results) ? res.data.results : null;
    if (!results) {
      batch.forEach((it) => {
        if (it.el.isConnected) {
          it.el.setAttribute('data-bifrost-state', 'error');
        }
      });
      return;
    }
    const byId = new Map(results.map((r) => [String(r.id), r]));
    batch.forEach((it, i) => {
      // 等待期间若被关闭 / 重置，状态已变化，直接丢弃本次结果
      if (!it.el.isConnected || it.el.getAttribute('data-bifrost-state') !== 'queued') {
        return;
      }
      const r = byId.get(String(i + 1));
      if (!r) {
        it.el.setAttribute('data-bifrost-state', 'error');
        return;
      }
      handleLocalResult(it, r);
    });
    // 同一批本地结果统一排队，保证合并为一次 /api/analyze/llm 请求
    if (llmQueue.length) {
      if (llmQueue.length >= BATCH_MAX) {
        flushLLM();
      } else if (!llmTimer) {
        llmTimer = setTimeout(flushLLM, FLUSH_MS);
      }
    }
  }

  function handleLocalResult(item, r) {
    const el = item.el;
    if (r.skipped) {
      el.setAttribute('data-bifrost-state', 'skipped');
      return;
    }
    markWords(item, normalizeWords(r.words, r.cache_hit ? 'llm' : 'dict'), false);
    if (r.cache_hit) {
      // 已命中缓存：直接渲染大意，不再发阶段二
      if (r.gist) {
        renderGist(item, r.gist);
      }
      el.setAttribute('data-bifrost-state', 'done');
      return;
    }
    el.setAttribute('data-bifrost-state', 'local');
    llmQueue.push(item);
  }

  // ---- 阶段二：LLM 黑话与大意补全 -----------------------------------------
  async function flushLLM() {
    if (llmTimer) {
      clearTimeout(llmTimer);
      llmTimer = null;
    }
    if (!llmQueue.length) {
      return;
    }
    const batch = llmQueue.splice(0, BATCH_MAX);
    if (llmQueue.length) {
      llmTimer = setTimeout(flushLLM, FLUSH_MS);
    }
    const valid = batch.filter(
      (it) => it.el.isConnected && it.el.getAttribute('data-bifrost-state') === 'local'
    );
    if (!valid.length) {
      return;
    }
    // 后端按批次顺序从 1 开始编号，id 必须与发送顺序一一对应
    const items = valid.map((it, i) => ({ id: String(i + 1), text: it.text }));
    const gen = generation;
    const res = await api('POST', '/api/analyze/llm', { lang: state.lang, items });
    if (!state.running || gen !== generation) {
      return;
    }
    const data = res.ok && res.data ? res.data : null;
    const results = data && Array.isArray(data.results) ? data.results : [];
    const byId = new Map(results.map((r) => [String(r.id), r]));
    const ok = Boolean(data) && data.llm_status === 'ok';
    valid.forEach((it, i) => {
      if (!it.el.isConnected || it.el.getAttribute('data-bifrost-state') !== 'local') {
        return;
      }
      const r = byId.get(String(i + 1));
      if (r) {
        markWords(it, normalizeWords(r.words, 'llm'), true);
        if (r.gist) {
          renderGist(it, r.gist);
        }
      }
      it.el.setAttribute('data-bifrost-state', ok ? 'done' : 'degraded');
    });
  }

  // ---- 启停与设置 ---------------------------------------------------------
  function applyGistMode() {
    const mode = GIST_MODES.includes(state.gistMode) ? state.gistMode : 'subtle';
    document.documentElement.setAttribute('data-bifrost-gist', mode);
  }

  function applySettings(settings) {
    if (!settings || typeof settings !== 'object') {
      return false;
    }
    let difficultyChanged = false;
    if (DIFFICULTIES.includes(settings.difficulty) && settings.difficulty !== state.difficulty) {
      state.difficulty = settings.difficulty;
      difficultyChanged = true;
    }
    if (GIST_MODES.includes(settings.gist_mode)) {
      state.gistMode = settings.gist_mode;
    }
    applyGistMode();
    return difficultyChanged;
  }

  /** 行内微注释开关：切换时无损重渲染当前页（保留大意）。 */
  function setInlineGloss(enabled) {
    const next = enabled === true;
    if (next === state.inlineGloss) {
      return;
    }
    state.inlineGloss = next;
    if (state.running) {
      reanalyzePreserveGist();
    }
  }

  async function loadSettings() {
    const res = await api('GET', '/api/settings');
    if (res.ok && res.data && res.data.settings) {
      applySettings(res.data.settings);
    }
  }

  function start() {
    if (state.running) {
      return;
    }
    generation += 1;
    state.running = true;
    applyGistMode();
    io = new IntersectionObserver(onIntersect, { threshold: 0.1 });
    observeCandidates(collectCandidates());
    mo = new MutationObserver(onMutations);
    mo.observe(document.body || document.documentElement, { childList: true, subtree: true });
  }

  function stop() {
    generation += 1;
    state.running = false;
    if (io) {
      io.disconnect();
      io = null;
    }
    if (mo) {
      mo.disconnect();
      mo = null;
    }
    if (moTimer) {
      clearTimeout(moTimer);
      moTimer = null;
    }
    if (localTimer) {
      clearTimeout(localTimer);
      localTimer = null;
    }
    if (llmTimer) {
      clearTimeout(llmTimer);
      llmTimer = null;
    }
    if (dwellTimer) {
      clearTimeout(dwellTimer);
      dwellTimer = null;
    }
    dwellPending.clear();
    localQueue = [];
    llmQueue = [];
    observed = new WeakSet();
  }

  /** 切换难度：保留已有大意，撤销词标注后立即对当前视口段落重新本地查词。 */
  function reanalyzePreserveGist() {
    generation += 1;
    stop();
    restoreMarksKeepGist();
    document.querySelectorAll('[data-bifrost-state]').forEach((el) => {
      el.removeAttribute('data-bifrost-state');
    });
    start();
    const vh = window.innerHeight || document.documentElement.clientHeight || 0;
    const visible = collectCandidates().filter((el) => {
      const rect = el.getBoundingClientRect();
      return rect.bottom > 0 && rect.top < vh;
    });
    if (visible.length) {
      enqueueBatch(visible);
      if (state.running) {
        flushLocal();
      }
    }
  }

  async function setEnabled(enabled) {
    if (enabled === state.enabled) {
      return;
    }
    state.enabled = enabled;
    if (enabled) {
      await loadSettings();
      if (state.enabled) {
        start(); // 等待期间若又被关闭，则不再启动
      }
    } else {
      stop();
      hideCard();
      restoreAll();
    }
  }

  function isOurNode(node) {
    if (!node || node.nodeType !== 1) {
      return true;
    }
    if (node.id === 'bifrost-root') {
      return true;
    }
    return node.tagName.toLowerCase().startsWith('bifrost-');
  }

  function onMutations(records) {
    let relevant = false;
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (!isOurNode(node)) {
          relevant = true;
          break;
        }
      }
      if (relevant) {
        break;
      }
    }
    if (!relevant || moTimer) {
      return;
    }
    moTimer = setTimeout(() => {
      moTimer = null;
      if (state.running) {
        observeCandidates(collectCandidates());
      }
    }, 600);
  }

  // ---- Shadow DOM 悬浮卡 --------------------------------------------------
  const CARD_CSS = [
    ':host { all: initial; }',
    '.card {',
    '  position: absolute; left: 0; top: 0; box-sizing: border-box;',
    '  width: 360px;',
    '  min-width: 320px;',
    '  max-width: min(380px, calc(100vw - 24px));',
    '  padding: 16px 18px;',
    '  border-radius: 14px;',
    '  font: 500 13.5px/1.6 "Segoe UI", -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;',
    '  color: var(--fg);',
    '  background-color: var(--bg);',
    '  background-image: var(--metal-image, none);',
    '  -webkit-backdrop-filter: blur(12px) saturate(1.08);',
    '  backdrop-filter: blur(12px) saturate(1.08);',
    '  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.2);',
    '  max-height: 75vh; overflow: hidden;',
    '  opacity: 0; transform: translateY(4px) scale(0.985);',
    '  transition: opacity 0.16s ease, transform 0.16s ease;',
    '  pointer-events: none;',
    '}',
    '.content {',
    '  position: relative; z-index: 1;',
    '  max-height: calc(75vh - 32px);',
    '  overflow-x: hidden; overflow-y: auto;',
    '  overscroll-behavior: contain; scrollbar-width: thin;',
    '}',
    '.content::-webkit-scrollbar { width: 6px; }',
    '.content::-webkit-scrollbar-thumb {',
    '  background: rgba(127, 127, 127, 0.35); border-radius: 999px;',
    '}',
    '.content::-webkit-scrollbar-track { background: transparent; }',
    '.card.bf-show { opacity: 1; transform: none; pointer-events: auto; }',
    '.card[data-theme="light"] {',
    '  --bg: rgba(248, 245, 238, 0.88);',
    '  --fg: #23262c;',
    '  --muted: #5d636e;',
    '  --edge: rgba(0, 0, 0, 0.1);',
    '  --metal-a: rgba(255, 255, 255, 0.85);',
    '  --metal-b: rgba(0, 0, 0, 0.06);',
    '  --btn: rgba(0, 0, 0, 0.05);',
    '  --btn-hover: rgba(0, 0, 0, 0.09);',
    '}',
    '.card[data-theme="dark"] {',
    '  --bg: rgba(28, 30, 35, 0.88);',
    '  --fg: #eceff4;',
    '  --muted: #a5acb8;',
    '  --edge: rgba(255, 255, 255, 0.16);',
    '  --metal-a: rgba(255, 255, 255, 0.4);',
    '  --metal-b: rgba(255, 255, 255, 0.06);',
    '  --btn: rgba(255, 255, 255, 0.08);',
    '  --btn-hover: rgba(255, 255, 255, 0.14);',
    '}',
    '/* ---- 四档金属位阶（L0 亮银 / L1 钛钢 / L2 香槟金 / L3 黑曜金）---- */',
    '.card[data-theme="light"][data-grade="L0"] {',
    '  --bg: rgba(241, 244, 249, 0.88); --fg: #23262c; --muted: #565f6d;',
    '  --edge: rgba(60, 75, 100, 0.16);',
    '  --metal-a: rgba(255, 255, 255, 0.95); --metal-b: rgba(105, 120, 145, 0.24);',
    '  --metal-image: linear-gradient(150deg, rgba(255,255,255,0.9),',
    '    rgba(224,231,241,0.42) 30%, rgba(252,253,255,0.72) 50%,',
    '    rgba(200,210,225,0.4) 72%, rgba(247,249,252,0.78));',
    '  --btn: rgba(30, 40, 60, 0.06); --btn-hover: rgba(30, 40, 60, 0.11);',
    '  --badge-ink: #4d5b70; --badge-edge: rgba(70, 88, 115, 0.3);',
    '  --brush: rgba(255, 255, 255, 0.34);',
    '}',
    '.card[data-theme="light"][data-grade="L1"] {',
    '  --bg: rgba(228, 237, 246, 0.88); --fg: #1d2a37; --muted: #465a70;',
    '  --edge: rgba(45, 85, 125, 0.2);',
    '  --metal-a: rgba(240, 250, 255, 0.95); --metal-b: rgba(70, 115, 160, 0.3);',
    '  --metal-image: linear-gradient(150deg, rgba(242,250,255,0.88),',
    '    rgba(176,204,230,0.48) 30%, rgba(230,244,255,0.68) 50%,',
    '    rgba(145,178,212,0.45) 72%, rgba(222,239,252,0.78));',
    '  --btn: rgba(20, 50, 85, 0.07); --btn-hover: rgba(20, 50, 85, 0.12);',
    '  --badge-ink: #2f5b83; --badge-edge: rgba(45, 100, 150, 0.34);',
    '  --brush: rgba(255, 255, 255, 0.3);',
    '}',
    '.card[data-theme="light"][data-grade="L2"] {',
    '  --bg: rgba(246, 238, 219, 0.88); --fg: #2a251c; --muted: #6a5b40;',
    '  --edge: rgba(135, 100, 35, 0.24);',
    '  --metal-a: rgba(255, 250, 230, 0.96); --metal-b: rgba(165, 122, 45, 0.34);',
    '  --metal-image: linear-gradient(150deg, rgba(255,250,232,0.9),',
    '    rgba(229,202,140,0.48) 30%, rgba(255,242,205,0.7) 50%,',
    '    rgba(198,160,85,0.42) 72%, rgba(249,234,195,0.78));',
    '  --btn: rgba(80, 55, 10, 0.07); --btn-hover: rgba(80, 55, 10, 0.12);',
    '  --badge-ink: #7a5710; --badge-edge: rgba(150, 110, 30, 0.38);',
    '  --brush: rgba(255, 255, 255, 0.28);',
    '}',
    '.card[data-theme="light"][data-grade="L3"] {',
    '  --bg: rgba(35, 33, 30, 0.89); --fg: #f3eee3; --muted: #c9bfab;',
    '  --edge: rgba(255, 225, 160, 0.24);',
    '  --metal-a: rgba(255, 236, 186, 0.72); --metal-b: rgba(140, 110, 50, 0.2);',
    '  --metal-image: linear-gradient(150deg, rgba(255,240,198,0.16),',
    '    rgba(120,100,66,0.14) 32%, rgba(255,234,180,0.12) 52%,',
    '    rgba(80,66,42,0.18) 74%, rgba(255,244,210,0.14));',
    '  --btn: rgba(255, 234, 185, 0.1); --btn-hover: rgba(255, 234, 185, 0.17);',
    '  --badge-ink: #eccb7e; --badge-edge: rgba(236, 203, 126, 0.42);',
    '  --brush: rgba(255, 255, 255, 0.07);',
    '}',
    '.card[data-theme="dark"][data-grade="L0"] {',
    '  --bg: rgba(44, 48, 55, 0.88); --fg: #eef2f7; --muted: #aab3c0;',
    '  --edge: rgba(225, 235, 250, 0.2);',
    '  --metal-a: rgba(235, 242, 255, 0.48); --metal-b: rgba(255, 255, 255, 0.08);',
    '  --metal-image: linear-gradient(150deg, rgba(255,255,255,0.17),',
    '    rgba(160,175,195,0.1) 30%, rgba(255,255,255,0.13) 50%,',
    '    rgba(120,135,155,0.12) 72%, rgba(240,245,255,0.12));',
    '  --btn: rgba(255, 255, 255, 0.08); --btn-hover: rgba(255, 255, 255, 0.14);',
    '  --badge-ink: #c9d2df; --badge-edge: rgba(200, 212, 230, 0.32);',
    '  --brush: rgba(255, 255, 255, 0.07);',
    '}',
    '.card[data-theme="dark"][data-grade="L1"] {',
    '  --bg: rgba(31, 43, 57, 0.88); --fg: #eaf2fb; --muted: #a2b7cc;',
    '  --edge: rgba(145, 200, 245, 0.22);',
    '  --metal-a: rgba(200, 230, 255, 0.52); --metal-b: rgba(75, 125, 170, 0.16);',
    '  --metal-image: linear-gradient(150deg, rgba(200,230,255,0.17),',
    '    rgba(95,145,190,0.14) 30%, rgba(212,238,255,0.12) 50%,',
    '    rgba(68,108,148,0.16) 72%, rgba(190,225,255,0.12));',
    '  --btn: rgba(160, 205, 240, 0.1); --btn-hover: rgba(160, 205, 240, 0.17);',
    '  --badge-ink: #a0c9ee; --badge-edge: rgba(130, 185, 235, 0.38);',
    '  --brush: rgba(255, 255, 255, 0.07);',
    '}',
    '.card[data-theme="dark"][data-grade="L2"] {',
    '  --bg: rgba(47, 41, 29, 0.89); --fg: #f5eedf; --muted: #ccbe9f;',
    '  --edge: rgba(235, 200, 120, 0.24);',
    '  --metal-a: rgba(255, 232, 170, 0.6); --metal-b: rgba(165, 125, 50, 0.16);',
    '  --metal-image: linear-gradient(150deg, rgba(255,238,185,0.17),',
    '    rgba(178,138,58,0.14) 30%, rgba(255,242,200,0.12) 50%,',
    '    rgba(138,103,38,0.16) 72%, rgba(255,235,175,0.12));',
    '  --btn: rgba(255, 225, 150, 0.1); --btn-hover: rgba(255, 225, 150, 0.17);',
    '  --badge-ink: #e9c97c; --badge-edge: rgba(232, 200, 122, 0.4);',
    '  --brush: rgba(255, 255, 255, 0.07);',
    '}',
    '.card[data-theme="dark"][data-grade="L3"] {',
    '  --bg: rgba(19, 19, 21, 0.9); --fg: #f4efe4; --muted: #c9bfab;',
    '  --edge: rgba(255, 225, 160, 0.28);',
    '  --metal-a: rgba(255, 236, 185, 0.66); --metal-b: rgba(120, 95, 40, 0.18);',
    '  --metal-image: linear-gradient(150deg, rgba(255,238,190,0.15),',
    '    rgba(90,75,48,0.13) 32%, rgba(255,240,205,0.11) 52%,',
    '    rgba(45,40,30,0.18) 74%, rgba(255,245,215,0.1));',
    '  --btn: rgba(255, 235, 190, 0.1); --btn-hover: rgba(255, 235, 190, 0.17);',
    '  --badge-ink: #f0d38d; --badge-edge: rgba(239, 209, 138, 0.46);',
    '  --brush: rgba(255, 255, 255, 0.06);',
    '}',
    '.layer { position: absolute; inset: 0; border-radius: inherit; pointer-events: none; }',
    '.brushed {',
    '  background-image: repeating-linear-gradient(',
    '    90deg, var(--brush, rgba(127, 127, 127, 0.05)) 0 1px, transparent 1px 3px);',
    '}',
    '.edge {',
    '  padding: 1px;',
    '  background: linear-gradient(135deg, var(--metal-a), var(--metal-b) 45%, var(--metal-a));',
    '  -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);',
    '  -webkit-mask-composite: xor;',
    '  mask-composite: exclude;',
    '}',
    '.foil, .sweep { opacity: 0; }',
    '.card[data-tier="SR"].foil-on .foil {',
    '  opacity: 1;',
    '  background:',
    '    radial-gradient(170px circle at var(--mx, 50%) var(--my, 0%),',
    '      rgba(255, 255, 255, 0.24), transparent 62%),',
    '    linear-gradient(115deg, transparent 28%, rgba(255, 150, 205, 0.1) 43%,',
    '      rgba(150, 215, 255, 0.12) 50%, rgba(170, 255, 205, 0.1) 57%, transparent 72%);',
    '}',
    '.card[data-tier="SR"].foil-on .edge {',
    '  background: linear-gradient(120deg, rgba(255, 170, 210, 0.6), rgba(160, 215, 255, 0.6) 34%,',
    '    rgba(180, 255, 210, 0.55) 58%, rgba(255, 224, 170, 0.55) 80%, rgba(255, 170, 210, 0.6));',
    '  background-size: 220% 220%;',
    '  background-position: var(--mxp, 50%) 50%;',
    '}',
    '.sweep { inset: -40% -50%; }',
    '.card[data-tier="SR"].foil-on.bf-show .sweep {',
    '  background: linear-gradient(90deg, transparent, rgba(255, 170, 210, 0.18),',
    '    rgba(160, 220, 255, 0.2), rgba(180, 255, 210, 0.18), transparent);',
    '  animation: bf-sweep 0.9s ease-out 1;',
    '}',
    '@keyframes bf-sweep {',
    '  0% { opacity: 0; transform: translateX(-70%) rotate(16deg); }',
    '  25% { opacity: 1; }',
    '  100% { opacity: 0; transform: translateX(70%) rotate(16deg); }',
    '}',
    '.head { display: flex; align-items: baseline; gap: 10px; }',
    '.term { font-size: 19px; font-weight: 700; line-height: 1.3; }',
    '.badge {',
    '  margin-left: auto; padding: 2px 8px; border-radius: 999px;',
    '  font-size: 10.5px; color: var(--badge-ink, var(--muted));',
    '  border: 1px solid var(--badge-edge, var(--edge));',
    '  white-space: nowrap; flex-shrink: 0; align-self: flex-start;',
    '}',
    '.meaning { margin-top: 8px; font-size: 15px; font-weight: 600; line-height: 1.5; color: var(--fg); }',
    '.full { margin-top: 6px; font-size: 13.5px; line-height: 1.6; color: var(--muted); }',
    '.note { margin-top: 6px; font-size: 13.5px; line-height: 1.6; color: var(--muted); }',
    '.image { margin-top: 8px; font-size: 13.5px; line-height: 1.6; color: var(--muted); }',
    '.nuances { margin-top: 6px; font-size: 13.5px; line-height: 1.6; color: var(--muted); }',
    '.example {',
    '  margin-top: 10px; padding: 8px 10px; border-radius: 0 8px 8px 0;',
    '  border-left: 2px solid var(--badge-edge, var(--edge));',
    '  background: rgba(127, 127, 127, 0.08);',
    '  font-size: 13.5px; line-height: 1.55; color: var(--muted);',
    '}',
    '.actions { display: flex; gap: 10px; margin-top: 14px; }',
    '.btn {',
    '  flex: 1; padding: 8px 12px; border-radius: 9px; cursor: pointer;',
    '  font: inherit; font-size: 13.5px; color: var(--fg);',
    '  background: var(--btn); border: 1px solid var(--edge);',
    '}',
    '.btn:hover { background: var(--btn-hover); }',
    '.btn:disabled { opacity: 0.55; cursor: default; }',
    '.card.gold { animation: bf-gold 1.15s ease-out 1; }',
    '@keyframes bf-gold {',
    '  0% { box-shadow: 0 0 0 1px rgba(212, 175, 55, 0), 0 12px 32px rgba(0, 0, 0, 0.2); }',
    '  35% { box-shadow: 0 0 0 1px rgba(212, 175, 55, 0.95), 0 0 22px rgba(212, 175, 55, 0.55),',
    '    0 12px 32px rgba(0, 0, 0, 0.2); }',
    '  100% { box-shadow: 0 0 0 1px rgba(212, 175, 55, 0), 0 0 0 rgba(212, 175, 55, 0),',
    '    0 12px 32px rgba(0, 0, 0, 0.2); }',
    '}',
    '@media (prefers-reduced-motion: reduce) {',
    '  .card, .sweep { transition: none; animation: none; }',
    '}',
  ].join('\n');

  let cardHost = null;
  let cardEl = null;
  let cardScrollEl = null;
  const refs = {};
  let currentMark = null;
  let currentWord = null;
  let pointerInCard = false;
  let showTimer = null;
  let hideTimer = null;

  function parseColor(value) {
    if (!value) {
      return null;
    }
    const m = value.match(/rgba?\(([^)]+)\)/i);
    if (!m) {
      return null;
    }
    const parts = m[1].split(/[\s,/]+/).filter(Boolean);
    if (parts.length < 3) {
      return null;
    }
    const nums = parts.slice(0, 3).map((p) => parseFloat(p));
    if (nums.some((n) => Number.isNaN(n))) {
      return null;
    }
    let alpha = 1;
    if (parts.length >= 4) {
      alpha = parseFloat(parts[3]);
      if (Number.isNaN(alpha)) {
        alpha = 1;
      }
    }
    return { r: nums[0], g: nums[1], b: nums[2], a: alpha };
  }

  /** 沿祖先链找到第一个不透明背景色，判定宿主网页是浅色还是暗黑。 */
  function detectTheme(el) {
    let node = el;
    while (node && node.nodeType === 1) {
      let bg = null;
      try {
        bg = parseColor(window.getComputedStyle(node).backgroundColor);
      } catch (_err) {
        bg = null;
      }
      if (bg && bg.a > 0.05) {
        const lum = (0.2126 * bg.r + 0.7152 * bg.g + 0.0722 * bg.b) / 255;
        return lum < 0.45 ? 'dark' : 'light';
      }
      node = node.parentElement;
    }
    if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
      return 'dark';
    }
    return 'light';
  }

  function ensureCard() {
    if (cardHost) {
      return;
    }
    cardHost = document.createElement('div');
    cardHost.id = 'bifrost-root';
    cardHost.style.cssText =
      'position:fixed;left:0;top:0;width:0;height:0;z-index:2147483647;pointer-events:none;';
    const shadow = cardHost.attachShadow({ mode: 'open' });

    const style = document.createElement('style');
    style.textContent = CARD_CSS;

    cardEl = document.createElement('div');
    cardEl.className = 'card';

    const brushed = document.createElement('div');
    brushed.className = 'layer brushed';
    const foil = document.createElement('div');
    foil.className = 'layer foil';
    const sweep = document.createElement('div');
    sweep.className = 'layer sweep';
    const edge = document.createElement('div');
    edge.className = 'layer edge';

    const head = document.createElement('div');
    head.className = 'head';
    refs.term = document.createElement('span');
    refs.term.className = 'term';
    refs.badge = document.createElement('span');
    refs.badge.className = 'badge';
    head.appendChild(refs.term);
    head.appendChild(refs.badge);

    refs.meaning = document.createElement('div');
    refs.meaning.className = 'meaning';
    refs.full = document.createElement('div');
    refs.full.className = 'full';
    refs.note = document.createElement('div');
    refs.note.className = 'note';
    refs.image = document.createElement('div');
    refs.image.className = 'image';
    refs.nuances = document.createElement('div');
    refs.nuances.className = 'nuances';
    refs.example = document.createElement('div');
    refs.example.className = 'example';

    const actions = document.createElement('div');
    actions.className = 'actions';
    refs.known = document.createElement('button');
    refs.known.className = 'btn';
    refs.known.type = 'button';
    refs.known.textContent = '✓ 认识了';
    refs.star = document.createElement('button');
    refs.star.className = 'btn';
    refs.star.type = 'button';
    refs.star.textContent = '★ 收藏';
    actions.appendChild(refs.known);
    actions.appendChild(refs.star);

    const content = document.createElement('div');
    content.className = 'content';
    cardScrollEl = content;
    content.appendChild(head);
    content.appendChild(refs.meaning);
    content.appendChild(refs.full);
    content.appendChild(refs.note);
    content.appendChild(refs.image);
    content.appendChild(refs.nuances);
    content.appendChild(refs.example);
    content.appendChild(actions);

    cardEl.appendChild(brushed);
    cardEl.appendChild(foil);
    cardEl.appendChild(sweep);
    cardEl.appendChild(edge);
    cardEl.appendChild(content);

    shadow.appendChild(style);
    shadow.appendChild(cardEl);
    (document.documentElement || document.body).appendChild(cardHost);

    cardEl.addEventListener('mouseenter', () => {
      pointerInCard = true;
      if (hideTimer) {
        clearTimeout(hideTimer);
        hideTimer = null;
      }
    });
    cardEl.addEventListener('mouseleave', () => {
      pointerInCard = false;
      scheduleHide();
    });
    cardEl.addEventListener('pointermove', (e) => {
      const rect = cardEl.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      cardEl.style.setProperty('--mx', x.toFixed(1) + 'px');
      cardEl.style.setProperty('--my', y.toFixed(1) + 'px');
      const pct = rect.width > 0 ? Math.round((x / rect.width) * 100) : 50;
      cardEl.style.setProperty('--mxp', pct + '%');
    });
    refs.known.addEventListener('click', onKnown);
    refs.star.addEventListener('click', onBookmark);
  }

  /** 视口边缘碰撞检测：贴右边左移、贴底边上翻，绝不被截断。 */
  function positionCard(mark) {
    const rect = mark.getBoundingClientRect();
    const width = cardEl.offsetWidth;
    const height = cardEl.offsetHeight;
    const pad = 12;
    const gap = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    let left = rect.left;
    let top = rect.bottom + gap;
    if (left + width > vw - pad) {
      left = vw - pad - width;
    }
    if (left < pad) {
      left = pad;
    }
    if (top + height > vh - pad) {
      const above = rect.top - gap - height;
      top = above >= pad ? above : Math.max(pad, vh - pad - height);
    }
    cardEl.style.left = Math.round(left) + 'px';
    cardEl.style.top = Math.round(top) + 'px';
  }

  function showCard(mark) {
    ensureCard();
    currentMark = mark;
    const d = mark.dataset;
    let examples = [];
    try {
      const parsed = JSON.parse(d.examples || '[]');
      if (Array.isArray(parsed)) {
        examples = parsed;
      }
    } catch (_err) {
      examples = [];
    }
    currentWord = {
      term: d.term || mark.textContent || '',
      lemma: d.lemma || '',
      shortZh: d.short || '',
      note: d.note || '',
      fullZh: d.full || '',
      coreImage: d.image || '',
      nuances: d.nuances || '',
      examples,
      source: d.source || 'dict',
      grade: ['L0', 'L1', 'L2', 'L3'].includes(d.grade) ? d.grade : 'L2',
      tier: d.tier === 'SR' ? 'SR' : 'R',
    };
    refs.term.textContent = currentWord.term;
    const isDict = currentWord.source === 'dict';
    const isSlang = !isDict && Boolean(currentWord.note);
    if (isSlang) {
      refs.badge.textContent = '黑话';
    } else {
      refs.badge.textContent = isDict ? '词典' : '重点词';
    }
    refs.meaning.textContent = currentWord.shortZh || '（暂无释义）';
    refs.full.textContent = currentWord.fullZh;
    refs.full.hidden = !currentWord.fullZh || currentWord.fullZh === currentWord.shortZh;
    refs.note.textContent = currentWord.note;
    refs.note.hidden = !currentWord.note;
    refs.image.textContent = currentWord.coreImage;
    refs.image.hidden = !currentWord.coreImage;
    refs.nuances.textContent = currentWord.nuances;
    refs.nuances.hidden = !currentWord.nuances;
    const firstEx = currentWord.examples[0];
    refs.example.textContent = firstEx
      ? (firstEx.en || '') + (firstEx.zh ? (firstEx.en ? ' — ' : '') + firstEx.zh : '')
      : '';
    refs.example.hidden = !refs.example.textContent;
    if (cardScrollEl) {
      cardScrollEl.scrollTop = 0;
    }
    refs.known.disabled = false;
    refs.known.textContent = '✓ 认识了';
    refs.star.disabled = false;
    refs.star.textContent = '★ 收藏';

    cardEl.dataset.tier = currentWord.tier;
    cardEl.dataset.grade = currentWord.grade;
    cardEl.dataset.theme = detectTheme(mark);
    cardEl.classList.remove('gold');
    cardEl.classList.toggle('foil-on', state.foil && currentWord.tier === 'SR');
    cardEl.style.setProperty('--mx', '50%');
    cardEl.style.setProperty('--my', '0px');
    cardEl.style.setProperty('--mxp', '50%');

    positionCard(mark);
    cardEl.classList.add('bf-show');
  }

  function hideCard() {
    if (!cardEl) {
      return;
    }
    cardEl.classList.remove('bf-show');
    currentMark = null;
    currentWord = null;
  }

  function scheduleHide() {
    if (hideTimer) {
      clearTimeout(hideTimer);
    }
    hideTimer = setTimeout(() => {
      hideTimer = null;
      if (!pointerInCard) {
        hideCard();
      }
    }, HIDE_DELAY_MS);
  }

  function flashButton(btn, normalText, errorText) {
    btn.textContent = errorText;
    setTimeout(() => {
      btn.textContent = normalText;
    }, 1400);
  }

  function playGold() {
    if (!cardEl) {
      return;
    }
    cardEl.classList.remove('gold');
    void cardEl.offsetWidth; // 强制重排以重新触发动画
    cardEl.classList.add('gold');
  }

  async function onKnown() {
    const word = currentWord;
    if (!word || !word.lemma) {
      return;
    }
    refs.known.disabled = true;
    const res = await api('POST', '/api/words/known', { lang: state.lang, lemma: word.lemma });
    if (res.ok && res.data && res.data.ok) {
      knownLemmas.add(word.lemma);
      removeLemma(word.lemma); // 立刻无损撤销本页所有同 lemma 标注
      hideCard();
      return;
    }
    refs.known.disabled = false;
    flashButton(refs.known, '✓ 认识了', '后端未响应');
  }

  async function onBookmark() {
    const word = currentWord;
    if (!word || !word.term) {
      return;
    }
    refs.star.disabled = true;
    const paragraph = currentMark ? currentMark.closest('[data-bifrost-state]') : null;
    const paragraphPlain = cleanParagraphText(paragraph);
    const sentence = extractSentence(paragraphPlain, word.term);
    const context = buildSentenceContext(paragraphPlain, sentence);
    const res = await api('POST', '/api/bookmarks', {
      lang: state.lang,
      term: word.term,
      lemma: word.lemma || '',
      meaning: word.shortZh || '',
      note: word.note || '',
      context,
      source_host: location.hostname,
      capture_type: 'word',
      sentence,
      gist_zh: getParagraphGist(paragraph),
      page_title: document.title || '',
      source_url: sanitizeSourceUrl(window.location.href),
      source: word.source || '',
    });
    if (res.ok && res.data && res.data.ok) {
      refs.star.textContent = '★ 已收藏';
      playGold(); // 鎏金流光后收束
      return;
    }
    refs.star.disabled = false;
    flashButton(refs.star, '★ 收藏', '后端未响应');
  }

  async function onSaveSentence(btn) {
    if (!btn || btn.dataset.busy === '1') {
      return;
    }
    const gist = btn.closest('bifrost-gist');
    const paragraph = gist ? gist.parentElement : null;
    if (!paragraph) {
      return;
    }
    const paragraphPlain = cleanParagraphText(paragraph);
    if (!paragraphPlain) {
      return;
    }
    btn.dataset.busy = '1';
    const gistZh = getParagraphGist(paragraph);
    const sentence = extractCoreSentence(paragraphPlain);
    const context = paragraphPlain.replace(/\s+/g, ' ').trim().slice(0, CONTEXT_MAX);
    const res = await api('POST', '/api/bookmarks', {
      lang: state.lang,
      term: sentence,
      lemma: '',
      meaning: gistZh || '',
      note: '',
      context,
      source_host: location.hostname,
      capture_type: 'sentence',
      sentence,
      gist_zh: gistZh,
      page_title: document.title || '',
      source_url: sanitizeSourceUrl(window.location.href),
      source: 'sentence',
    });
    delete btn.dataset.busy;
    if (res.ok && res.data && res.data.ok) {
      btn.textContent = '★ 已存句';
      setTimeout(() => {
        if (btn.isConnected) {
          btn.textContent = '★ 存句';
        }
      }, 1400);
      return;
    }
    btn.textContent = '存句失败';
    setTimeout(() => {
      if (btn.isConnected) {
        btn.textContent = '★ 存句';
      }
    }, 1400);
  }

  // ---- 全局监听 -----------------------------------------------------------
  function onDocMouseOver(e) {
    const target = e.target;
    if (!(target instanceof Element)) {
      return;
    }
    const mark = target.closest('bifrost-mark');
    if (!mark) {
      return;
    }
    if (hideTimer) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
    if (mark === currentMark) {
      return;
    }
    if (showTimer) {
      clearTimeout(showTimer);
    }
    showTimer = setTimeout(() => {
      showTimer = null;
      showCard(mark);
    }, HOVER_DELAY_MS);
  }

  function onDocMouseOut(e) {
    const target = e.target;
    if (!(target instanceof Element)) {
      return;
    }
    const mark = target.closest('bifrost-mark');
    if (!mark) {
      return;
    }
    const related = e.relatedTarget;
    if (related instanceof Node && mark.contains(related)) {
      return;
    }
    if (showTimer) {
      clearTimeout(showTimer);
      showTimer = null;
    }
    scheduleHide();
  }

  function onDocClick(e) {
    const target = e.target;
    if (!(target instanceof Element)) {
      return;
    }
    const save = target.closest('bifrost-gist-save');
    if (save) {
      onSaveSentence(save);
      return;
    }
    const toggle = target.closest('bifrost-gist-toggle');
    if (!toggle || !toggle.parentElement) {
      return;
    }
    toggle.parentElement.classList.toggle('bf-open');
  }

  function installListeners() {
    document.addEventListener('mouseover', onDocMouseOver);
    document.addEventListener('mouseout', onDocMouseOut);
    document.addEventListener('click', onDocClick);

    // alt_hold 模式：按住 Alt 键显示大意
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Alt') {
        document.documentElement.classList.add('bifrost-alt');
      }
    });
    window.addEventListener('keyup', (e) => {
      if (e.key === 'Alt') {
        document.documentElement.classList.remove('bifrost-alt');
      }
    });
    window.addEventListener('blur', () => {
      document.documentElement.classList.remove('bifrost-alt');
    });

    window.addEventListener(
      'scroll',
      () => {
        if (currentMark) {
          hideCard();
        }
      },
      { passive: true, capture: true }
    );
    window.addEventListener('resize', () => {
      if (currentMark) {
        hideCard();
      }
    });

    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local') {
        return;
      }
      if (changes.foilEnabled) {
        state.foil = changes.foilEnabled.newValue !== false;
        if (cardEl) {
          cardEl.classList.toggle('foil-on', state.foil && cardEl.dataset.tier === 'SR');
        }
      }
      if (changes.enabledDomains) {
        const domains = normalizeDomains(changes.enabledDomains.newValue);
        setEnabled(isHostEnabled(location.hostname, domains));
      }
      if (changes.inline_gloss_enabled) {
        setInlineGloss(changes.inline_gloss_enabled.newValue === true);
      }
    });

    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || typeof msg !== 'object') {
        return false;
      }
      if (msg.type === 'BIFROST_STATE_QUERY') {
        sendResponse({
          ok: true,
          host: location.hostname,
          enabled: state.enabled,
          running: state.running,
          marks: document.querySelectorAll('bifrost-mark').length,
        });
        return false;
      }
      if (msg.type === 'BIFROST_DIFFICULTY_CHANGED') {
        if (DIFFICULTIES.includes(msg.difficulty)) {
          state.difficulty = msg.difficulty;
          if (state.running) {
            reanalyzePreserveGist();
          }
        }
        sendResponse({ ok: true, difficulty: state.difficulty });
        return false;
      }
      if (msg.type === 'BIFROST_SETTINGS_CHANGED') {
        const difficultyChanged = applySettings(msg.settings);
        if (difficultyChanged && state.running) {
          reanalyzePreserveGist();
        }
        sendResponse({ ok: true });
        return false;
      }
      if (msg.type === 'BIFROST_INLINE_GLOSS_CHANGED') {
        setInlineGloss(msg.enabled === true);
        sendResponse({ ok: true, inlineGloss: state.inlineGloss });
        return false;
      }
      return false;
    });
  }

  // ---- 启动 ---------------------------------------------------------------
  async function init() {
    installListeners();
    let domains = DEFAULT_DOMAINS;
    let foil = true;
    let inlineGloss = false;
    try {
      const stored = await chrome.storage.local.get([
        'enabledDomains',
        'foilEnabled',
        'inline_gloss_enabled',
      ]);
      domains = normalizeDomains(stored.enabledDomains);
      if (typeof stored.foilEnabled === 'boolean') {
        foil = stored.foilEnabled;
      }
      inlineGloss = stored.inline_gloss_enabled === true;
    } catch (_err) {
      domains = DEFAULT_DOMAINS;
    }
    state.foil = foil;
    state.inlineGloss = inlineGloss;
    state.lang = detectLang();
    state.enabled = isHostEnabled(location.hostname, domains);
    if (state.enabled) {
      await loadSettings();
      if (state.enabled) {
        start(); // 等待期间若被关闭，则不再启动
      }
    }
  }

  init();
})();
