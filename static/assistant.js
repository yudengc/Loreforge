/* Runtime assistant page: chat, citations, session memory. No build/config controls. */
const RT_THREAD_KEY = 'reuse_runtime_thread_id_v1';
const RT_MSG_KEY = 'reuse_runtime_messages_v1';
const RT_ROUTE_LABELS = {
  knowledge: '知识检索 RAG',
  direct: '直接回复',
  live_system: '实时源系统（未接入）',
};

const $a = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function readMessages() {
  try {
    const arr = JSON.parse(localStorage.getItem(RT_MSG_KEY) || '[]');
    if (!Array.isArray(arr)) return [];
    return arr.filter((m) => m && (m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string');
  } catch (e) { return []; }
}

const rt = {
  threadId: localStorage.getItem(RT_THREAD_KEY) || null,
  messages: readMessages(),
  sending: false,
  stats: null,
};

function persist() {
  try {
    if (rt.messages.length) localStorage.setItem(RT_MSG_KEY, JSON.stringify(rt.messages.slice(-40)));
    else localStorage.removeItem(RT_MSG_KEY);
  } catch (e) { /* storage full: keep in memory */ }
  try {
    if (rt.threadId) localStorage.setItem(RT_THREAD_KEY, rt.threadId);
    else localStorage.removeItem(RT_THREAD_KEY);
  } catch (e) { /* ignore */ }
}
function rtToast(msg, kind = '') {
  const root = $a('#rt-toast-root'); if (!root) return;
  const el = document.createElement('div'); el.className = 'rt-toast ' + kind; el.textContent = msg; root.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; setTimeout(() => el.remove(), 280); }, 4000);
}
async function rtApi(path, options = {}) {
  const opts = Object.assign({}, options);
  opts.headers = Object.assign({}, opts.headers || {});
  if (opts.body && typeof opts.body !== 'string') { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(opts.body); }
  const res = await fetch(path, opts);
  let data = {};
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch (e) { data = { error: text }; } }
  if (!res.ok) throw new Error(data.detail || data.error || `请求失败（${res.status}）`);
  return data;
}

function updateThreadLabel() {
  const el = $a('#rt-session-label'); if (!el) return;
  el.textContent = rt.threadId && rt.messages.length ? '会话 ' + rt.threadId.slice(0, 8) : '新对话';
  el.title = rt.threadId || '';
}

async function loadStats() {
  try {
    const s = await rtApi('/api/stats');
    rt.stats = s;
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('rt-sources', s.sources);
    set('rt-version', s.current_version_id ? 'v' + s.current_version_id : '—');
    set('rt-llm', s.llm_configured ? ((s.llm_model || '已连接').split('/').pop()) : '证据模式');
    const pill = $a('#rt-mode-pill'); const txt = $a('#rt-mode-text');
    if (pill && txt) {
      pill.classList.toggle('evidence', !s.llm_configured);
      txt.textContent = s.llm_configured ? '本机网关已连接' : '证据模式';
      pill.title = s.llm_configured ? `${s.llm_base_url || ''} · ${s.llm_model || ''}` : '未配置本地 LLM';
    }
    if (!rt.messages.length) renderAll();
  } catch (e) { /* keep placeholders; chat still usable */ }
}

/* ---------------------------------------------------------------- markdown */
function inlineMd(s) {
  return s
    .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
}
function renderMarkdown(md) {
  let text = String(md || '').replace(/\r\n/g, '\n');
  const codeBlocks = [];
  text = text.replace(/```([\w+-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    const i = codeBlocks.push(code) - 1;
    return `\n@@RTCODE${i}@@\n`;
  });
  text = esc(text);
  const lines = text.split('\n');
  const html = [];
  let list = null;
  let para = [];
  const flushPara = () => { if (para.length) { html.push(`<p>${inlineMd(para.join('<br>'))}</p>`); para = []; } };
  const closeList = () => { if (list) { html.push(`</${list}>`); list = null; } };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    const cm = line.match(/^@@RTCODE(\d+)@@$/);
    if (cm) { flushPara(); closeList(); html.push(`<pre><code>${esc(codeBlocks[Number(cm[1])] || '')}</code></pre>`); continue; }
    if (!line.trim()) { flushPara(); closeList(); continue; }
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      flushPara(); closeList();
      const lvl = m[1].length + 1; // markdown h1 -> h2 inside answer card
      html.push(`<h${lvl}>${inlineMd(m[2])}</h${lvl}>`); continue;
    }
    if ((m = line.match(/^\s*[-*]\s+(.*)$/))) {
      flushPara(); if (list !== 'ul') { closeList(); html.push('<ul>'); list = 'ul'; }
      html.push(`<li>${inlineMd(m[1])}</li>`); continue;
    }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      flushPara(); if (list !== 'ol') { closeList(); html.push('<ol>'); list = 'ol'; }
      html.push(`<li>${inlineMd(m[1])}</li>`); continue;
    }
    if (/^>\s?/.test(line)) { flushPara(); closeList(); html.push(`<blockquote>${inlineMd(line.replace(/^>\s?/, ''))}</blockquote>`); continue; }
    if (/^(-{3,}|\*{3,})$/.test(line.trim())) { flushPara(); closeList(); html.push('<hr>'); continue; }
    closeList();
    para.push(line);
  }
  flushPara(); closeList();
  return html.join('');
}

/* ---------------------------------------------------------------- rendering */
function welcomeHtml() {
  const s = rt.stats;
  const meta = s ? `知识库 ${s.current_version_id ? 'v' + s.current_version_id : '—'} · ${s.sources} 条来源 · ${s.chunks} 个 chunks` : '正在读取本地知识库…';
  return `<div class="rt-welcome">
    <div class="rt-welcome-orb"><svg class="ico"><use href="#i-spark"></use></svg></div>
    <h2>今天想查什么？</h2>
    <p>我会先在本地知识库里检索证据，再生成带引用的回答；如果证据不足，我会直接说明，而不是编造。</p>
    <div class="rt-suggest">
      <button type="button" data-suggestion="什么时候可以上线？"><span class="suggest-ico blue"><svg class="ico"><use href="#i-file"></use></svg></span><span><b>什么时候可以上线？</b><small>规范 · 发布窗口</small></span></button>
      <button type="button" data-suggestion="Windows 路径有空格怎么处理？"><span class="suggest-ico teal"><svg class="ico"><use href="#i-terminal"></use></svg></span><span><b>Windows 路径有空格怎么处理？</b><small>排障 · 经验</small></span></button>
      <button type="button" data-suggestion="现在工单状态怎么样？"><span class="suggest-ico amber"><svg class="ico"><use href="#i-message"></use></svg></span><span><b>现在工单状态怎么样？</b><small>实时源系统 · 会提示</small></span></button>
    </div>
    <div class="rt-welcome-meta"><svg class="ico"><use href="#i-shield"></use></svg>${esc(meta)}</div>
  </div>`;
}

function citeHtml(c) {
  const kind = c.entry_type === 'knowledge' ? '知识卡片' : '原文切片';
  const score = c.score === null || c.score === undefined ? '—' : c.score;
  const metaParts = [];
  if (c.filename) metaParts.push(esc(c.filename));
  if (c.source_id !== undefined && c.source_id !== null) metaParts.push('source_id ' + esc(c.source_id));
  metaParts.push(esc(kind));
  return `<details class="rt-cite"><summary><span class="cite-ref">[${esc(c.ref)}]</span><span class="cite-title">${esc(c.title || '未命名来源')}</span><span class="cite-kind">${esc(kind)}</span><span class="cite-score">相似度 ${esc(score)}</span></summary><div class="rt-cite-body">${esc(c.text || '')}</div><div class="rt-cite-meta">${metaParts.map((x) => `<span>${x}</span>`).join('')}</div></details>`;
}

function messageHtml(m) {
  if (m.role === 'user') {
    return `<div class="rt-row user"><div class="rt-user-bubble">${esc(m.content).replace(/\n/g, '<br>')}</div><div class="rt-avatar user">你</div></div>`;
  }
  if (m.error) {
    return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta"><span class="rt-route error">调用失败</span></div><div class="rt-answer-card"><div class="rt-answer rt-error-text">${esc(m.content || '请求失败')}</div></div></div></div>`;
  }
  const route = m.route || 'knowledge';
  const routeLabel = m.routeLabel || RT_ROUTE_LABELS[route] || '项目助手';
  const modeTag = m.llmUsed ? '<span class="rt-mode-tag llm">本机网关生成</span>' : '<span class="rt-mode-tag">证据模式</span>';
  const reason = m.routeReason ? `<span class="rt-reason" title="${esc(m.routeReason)}">${esc(m.routeReason)}</span>` : '';
  let citeHtmlStr = '';
  if (Array.isArray(m.citations) && m.citations.length) {
    citeHtmlStr = `<div class="rt-cites">${m.citations.map(citeHtml).join('')}</div>`;
  } else if (route === 'knowledge') {
    citeHtmlStr = '<div class="rt-no-cite"><svg class="ico"><use href="#i-shield"></use></svg>本次没有返回可用证据</div>';
  }
  return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta"><span class="rt-route ${esc(route)}">${esc(routeLabel)}</span>${modeTag}${reason}</div><div class="rt-answer-card"><div class="rt-answer">${renderMarkdown(m.content)}</div></div>${citeHtmlStr}</div></div>`;
}

function typingHtml() {
  return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta"><span class="rt-route">正在处理</span></div><div class="rt-typing"><span class="typing-dots"><i></i><i></i><i></i></span>正在检索本地知识库并生成回答…</div></div></div>`;
}

function scrollBottom() {
  const box = $a('#rt-messages'); if (!box) return;
  requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
}

function renderAll() {
  const box = $a('#rt-messages'); if (!box) return;
  if (!rt.messages.length) {
    box.innerHTML = welcomeHtml();
  } else {
    box.innerHTML = rt.messages.map(messageHtml).join('') + (rt.sending ? typingHtml() : '');
  }
  scrollBottom();
  updateThreadLabel();
}

/* ---------------------------------------------------------------- send / session */
function setBusy(busy) {
  const btn = $a('#rt-send'); if (btn) btn.disabled = busy;
}

function autoGrow() {
  const el = $a('#rt-input'); if (!el) return;
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 150) + 'px';
}

async function send(forced) {
  const input = $a('#rt-input');
  const q = String(forced !== undefined ? forced : (input ? input.value : '')).trim();
  if (!q || rt.sending) return;
  rt.sending = true; setBusy(true);
  rt.messages.push({ role: 'user', content: q, ts: Date.now() });
  persist();
  if (input) { input.value = ''; autoGrow(); }
  renderAll();
  try {
    const d = await rtApi('/api/ask', { method: 'POST', body: { question: q, thread_id: rt.threadId } });
    rt.threadId = d.thread_id || rt.threadId;
    rt.messages.push({
      role: 'assistant', content: d.answer || '',
      route: d.route || 'knowledge',
      routeLabel: (d.route_labels && d.route_labels[d.route]) || RT_ROUTE_LABELS[d.route] || '项目助手',
      routeReason: d.route_reason || '',
      citations: d.citations || [], llmUsed: !!d.llm_used, turns: d.turns || 0, ts: Date.now(),
    });
    persist();
  } catch (e) {
    rt.messages.push({ role: 'assistant', content: '调用项目助手失败：' + (e.message || '未知错误'), error: true, ts: Date.now() });
    persist();
    rtToast('请求失败：' + (e.message || '未知错误'), 'err');
  } finally {
    rt.sending = false; setBusy(false); renderAll();
    const inputNow = $a('#rt-input'); if (inputNow && window.innerWidth > 820) inputNow.focus();
  }
}

function newChat() {
  if (rt.sending) return;
  rt.threadId = null; rt.messages = []; persist(); renderAll();
  const input = $a('#rt-input'); if (input) { input.value = ''; autoGrow(); input.focus(); }
}

/* ---------------------------------------------------------------- events / init */
$a('#rt-send').addEventListener('click', () => send());
$a('#rt-input').addEventListener('input', autoGrow);
$a('#rt-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
$a('#rt-messages').addEventListener('click', (e) => {
  const chip = e.target.closest('[data-suggestion]');
  if (chip) send(chip.dataset.suggestion);
});
$a('#new-chat').addEventListener('click', newChat);
$a('#new-chat-top').addEventListener('click', newChat);

updateThreadLabel();
renderAll();
loadStats();
