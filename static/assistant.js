/* Runtime assistant page: standard RAG + optional Agentic RAG with human-approved knowledge writes. */
const RT_THREAD_KEY = 'reuse_runtime_thread_id_v1';
const RT_MSG_KEY = 'reuse_runtime_messages_v1';
const RT_MODE_KEY = 'reuse_runtime_mode_v1';
const RT_ROUTE_LABELS = {
  knowledge: '知识检索 RAG',
  direct: '直接回复',
  live_system: '实时源系统（未接入）',
  agentic: 'Agentic RAG · 多步检索',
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
  mode: localStorage.getItem(RT_MODE_KEY) === 'agentic' ? 'agentic' : 'standard',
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

function updateModeUI() {
  document.querySelectorAll('[data-rt-mode]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.rtMode === rt.mode);
    btn.setAttribute('aria-pressed', btn.dataset.rtMode === rt.mode ? 'true' : 'false');
  });
  const hint = $a('#rt-mode-hint');
  if (hint) hint.textContent = rt.mode === 'agentic'
    ? '多步检索 · 可提议写入知识 · 人工确认'
    : '单次检索 · 带引用证据';
}

function updateThreadLabel() {
  const el = $a('#rt-session-label'); if (!el) return;
  const shortId = rt.threadId ? (rt.threadId.startsWith('agentic-') ? rt.threadId.slice(8, 14) : rt.threadId.slice(0, 8)) : '';
  el.textContent = rt.threadId && rt.messages.length ? '会话 ' + shortId : '新对话';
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
  const agentic = rt.mode === 'agentic';
  const meta = s ? `${agentic ? 'Agentic 多步检索 · ' : ''}知识库 ${s.current_version_id ? 'v' + s.current_version_id : '—'} · ${s.sources} 条来源 · ${s.chunks} 个 chunks` : '正在读取本地知识库…';
  const desc = agentic
    ? 'Agentic 模式会先规划并多步检索本地知识库；如果涉及写入知识库，会先暂停并请你确认，不会自动改动知识库。'
    : '我会先在本地知识库里检索证据，再生成带引用的回答；如果证据不足，我会直接说明，而不是编造。';
  return `<div class="rt-welcome">
    <div class="rt-welcome-orb"><svg class="ico"><use href="#i-spark"></use></svg></div>
    <h2>今天想查什么？</h2>
    <p>${desc}</p>
    <div class="rt-suggest ${agentic ? 'four' : ''}">
      <button type="button" data-suggestion="什么时候可以上线？"><span class="suggest-ico blue"><svg class="ico"><use href="#i-file"></use></svg></span><span><b>什么时候可以上线？</b><small>规范 · 发布窗口</small></span></button>
      <button type="button" data-suggestion="Windows 路径有空格怎么处理？"><span class="suggest-ico teal"><svg class="ico"><use href="#i-terminal"></use></svg></span><span><b>Windows 路径有空格怎么处理？</b><small>排障 · 经验</small></span></button>
      <button type="button" data-suggestion="现在工单状态怎么样？"><span class="suggest-ico amber"><svg class="ico"><use href="#i-message"></use></svg></span><span><b>现在工单状态怎么样？</b><small>实时源系统 · 会提示</small></span></button>
      ${agentic ? '<button type="button" data-suggestion="请把发布窗口为每周四 20:00-22:00、除紧急修复外不得在其他时间上线这条规则写入知识库，生成一条规则类知识卡片。"><span class="suggest-ico violet"><svg class="ico"><use href="#i-layers"></use></svg></span><span><b>把一条规则写入知识库</b><small>Agentic · 需人工确认</small></span></button>' : ''}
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

function traceHtml(trace) {
  const items = Array.isArray(trace) ? trace : [];
  if (!items.length) return '';
  const lis = items.map((t) => {
    const kind = t.type === 'approval' ? (t.decision === 'approved' ? '批准' : '拒绝') : '工具';
    return `<li><span class="rt-trace-kind ${esc(t.type || 'tool')} ${esc(t.decision || '')}">${kind}</span><span>${esc(t.summary || t.name || '')}</span></li>`;
  }).join('');
  return `<details class="rt-trace"><summary><svg class="ico"><use href="#i-layers"></use></svg>Agentic 执行轨迹 · ${items.length} 步</summary><ol>${lis}</ol></details>`;
}

function approvalHtml(m, index) {
  const value = (m.pendingApproval && m.pendingApproval.value) || {};
  const p = value.proposal || {};
  const evidence = Array.isArray(p.evidence) ? p.evidence : [];
  const quote = evidence.length ? evidence[0].quote || '' : '';
  const disabled = m.pendingBusy ? 'disabled' : '';
  const stateText = m.pendingBusy ? '正在提交审批…' : (m.approvalError ? esc(m.approvalError) : '批准前不会改动知识库');
  return `<div class="rt-approval ${m.pendingBusy ? 'is-busy' : ''}">
    <div class="rt-approval-head">
      <span class="rt-approval-ico"><svg class="ico"><use href="#i-shield"></use></svg></span>
      <div><b>需要你确认：写入知识库</b><small>Agent 想新增或更新一条知识卡片。批准后才会写入并生成新版本；拒绝不会改动知识库。</small></div>
      <span class="rt-approval-tag">HUMAN-IN-THE-LOOP</span>
    </div>
    <div class="rt-approval-card">
      <div class="rt-approval-title">${esc(p.title || '未命名知识卡片')} <span class="rt-approval-kind">${esc(p.kind || 'concept')}</span></div>
      <p>${esc(p.statement || '')}</p>
      ${quote ? `<div class="rt-approval-evidence"><b>原文依据</b><span>“${esc(quote)}”</span></div>` : ''}
      <div class="rt-approval-source">来源 #${esc(p.source_id)} · ${esc(p.source_title || '')}${p.source_filename ? ' · ' + esc(p.source_filename) : ''}</div>
    </div>
    <div class="rt-approval-comment"><input id="rt-approval-comment-${index}" type="text" maxlength="300" placeholder="审批备注（可选，会记入审批轨迹）" value="${esc(m.approvalComment || '')}" ${disabled}></div>
    <div class="rt-approval-actions">
      <button type="button" class="rt-approve" data-approval-action="approve" data-approval-index="${index}" ${disabled}>批准写入</button>
      <button type="button" class="rt-reject" data-approval-action="reject" data-approval-index="${index}" ${disabled}>拒绝</button>
      <span class="rt-approval-state">${stateText}</span>
    </div>
  </div>`;
}

function agenticMessageHtml(m, index) {
  const trace = Array.isArray(m.trace) ? m.trace : [];
  const pending = !!m.pendingApproval;
  const meta = `<span class="rt-route agentic">${esc(m.routeLabel || 'Agentic RAG · 多步检索')}</span>` +
    (pending ? '<span class="rt-mode-tag pending">等待人工确认</span>' : '<span class="rt-mode-tag llm">多步检索 · LLM</span>');
  if (pending) {
    return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta">${meta}</div><div class="rt-answer-card"><div class="rt-answer"><p>我找到了一些来源，想新增一条知识卡片。写入前需要你确认：</p></div></div>${approvalHtml(m, index)}${traceHtml(trace)}</div></div>`;
  }
  const approvals = trace.filter((t) => t.type === 'approval' && t.decision === 'approved');
  const rejects = trace.filter((t) => t.type === 'approval' && t.decision === 'rejected');
  let approvalLine = '';
  if (approvals.length) {
    const v = approvals[0].version_id;
    approvalLine = `<div class="rt-approved-line"><svg class="ico"><use href="#i-check"></use></svg>人工已批准写入知识卡片${v ? ' · 版本 v' + esc(v) : ''}</div>`;
  } else if (rejects.length) {
    approvalLine = '<div class="rt-rejected-line"><svg class="ico"><use href="#i-shield"></use></svg>人工已拒绝写入；知识库未改动</div>';
  }
  let cites = '';
  if (Array.isArray(m.citations) && m.citations.length) cites = `<div class="rt-cites">${m.citations.map(citeHtml).join('')}</div>`;
  return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta">${meta}</div>${approvalLine}<div class="rt-answer-card"><div class="rt-answer">${renderMarkdown(m.content)}</div></div>${cites}${traceHtml(trace)}</div></div>`;
}

function messageHtml(m, index) {
  if (m.role === 'user') {
    return `<div class="rt-row user"><div class="rt-user-bubble">${esc(m.content).replace(/\n/g, '<br>')}</div><div class="rt-avatar user">你</div></div>`;
  }
  if (m.error) {
    return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta"><span class="rt-route error">调用失败</span></div><div class="rt-answer-card"><div class="rt-answer rt-error-text">${esc(m.content || '请求失败')}</div></div></div></div>`;
  }
  if (m.mode === 'agentic' || m.agentic) return agenticMessageHtml(m, index);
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
  const text = rt.mode === 'agentic' ? 'Agent 正在规划、检索并核对证据…' : '正在检索本地知识库并生成回答…';
  const label = rt.mode === 'agentic' ? 'Agentic 多步检索' : '正在处理';
  return `<div class="rt-row assistant"><div class="rt-avatar"><svg class="ico"><use href="#i-spark"></use></svg></div><div class="rt-msg"><div class="rt-meta"><span class="rt-route ${rt.mode === 'agentic' ? 'agentic' : ''}">${label}</span></div><div class="rt-typing"><span class="typing-dots"><i></i><i></i><i></i></span>${text}</div></div></div>`;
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
    const approvalBusy = rt.messages.some((m) => m.pendingBusy);
    box.innerHTML = rt.messages.map((m, i) => messageHtml(m, i)).join('') + (rt.sending && !approvalBusy ? typingHtml() : '');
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

function applyAgentResponse(d) {
  rt.threadId = d.thread_id || rt.threadId;
  if (d.status === 'interrupted' && d.interrupt) {
    rt.messages.push({
      role: 'assistant', mode: 'agentic', agentic: true, content: '',
      route: 'agentic', routeLabel: d.route_label || 'Agentic RAG · 多步检索',
      trace: d.trace || [], citations: d.citations || [], pendingApproval: d.interrupt,
      llmUsed: true, turns: d.turns || 0, ts: Date.now(),
    });
  } else {
    rt.messages.push({
      role: 'assistant', mode: 'agentic', agentic: true, content: d.answer || '',
      route: 'agentic', routeLabel: d.route_label || 'Agentic RAG · 多步检索',
      trace: d.trace || [], citations: d.citations || [], llmUsed: true, turns: d.turns || 0, ts: Date.now(),
    });
  }
  persist();
}

function applyResumeResponse(index, d) {
  rt.threadId = d.thread_id || rt.threadId;
  const m = rt.messages[index]; if (!m) return;
  m.pendingBusy = false; m.approvalError = '';
  m.trace = d.trace || m.trace || [];
  m.citations = d.citations || m.citations || [];
  m.turns = d.turns || m.turns || 0;
  if (d.status === 'interrupted' && d.interrupt) {
    m.pendingApproval = d.interrupt;
    m.content = '';
  } else {
    m.pendingApproval = null;
    m.content = d.answer || '';
    m.routeLabel = d.route_label || m.routeLabel || 'Agentic RAG · 多步检索';
  }
  persist();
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
    if (rt.mode === 'agentic') {
      const d = await rtApi('/api/agent/ask', { method: 'POST', body: { question: q, thread_id: rt.threadId } });
      applyAgentResponse(d);
    } else {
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
    }
  } catch (e) {
    rt.messages.push({ role: 'assistant', content: '调用项目助手失败：' + (e.message || '未知错误'), error: true, ts: Date.now() });
    persist();
    rtToast('请求失败：' + (e.message || '未知错误'), 'err');
  } finally {
    rt.sending = false; setBusy(false); renderAll();
    const inputNow = $a('#rt-input'); if (inputNow && window.innerWidth > 820) inputNow.focus();
  }
}

async function resumeAgent(index, approved) {
  if (rt.sending) return;
  const m = rt.messages[index]; if (!m || !m.pendingApproval) return;
  const commentEl = document.getElementById('rt-approval-comment-' + index);
  m.approvalComment = commentEl ? commentEl.value : (m.approvalComment || '');
  m.pendingBusy = true; m.approvalError = '';
  rt.sending = true; setBusy(true); renderAll();
  try {
    const d = await rtApi('/api/agent/resume', {
      method: 'POST', body: { thread_id: rt.threadId, approved: !!approved, comment: m.approvalComment || '' },
    });
    applyResumeResponse(index, d);
  } catch (e) {
    m.pendingBusy = false; m.approvalError = e.message || '审批提交失败';
    rtToast('审批提交失败：' + (e.message || '未知错误'), 'err');
  } finally {
    rt.sending = false; setBusy(false); renderAll();
  }
}

function newChat() {
  if (rt.sending) return;
  rt.threadId = null; rt.messages = []; persist(); renderAll();
  const input = $a('#rt-input'); if (input) { input.value = ''; autoGrow(); input.focus(); }
}

function switchMode(mode) {
  if (rt.sending || mode === rt.mode) return;
  if (mode === 'agentic' && rt.stats && !rt.stats.llm_configured) {
    rtToast('Agentic 模式需要先配置本地 LLM（REUSE_LLM_BASE_URL）', 'err'); return;
  }
  if (rt.messages.length && !window.confirm('切换模式会开始新对话；旧对话仍保留在服务端检查点，但当前页面不再显示。继续？')) return;
  rt.mode = mode;
  try { localStorage.setItem(RT_MODE_KEY, mode); } catch (e) { /* ignore */ }
  rt.threadId = null; rt.messages = []; persist(); updateModeUI(); renderAll();
  rtToast(mode === 'agentic' ? '已切换到 Agentic RAG：多步检索 + 人工确认写入' : '已切换到标准 RAG', 'ok');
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
  if (chip) { send(chip.dataset.suggestion); return; }
  const act = e.target.closest('[data-approval-action]');
  if (act) { resumeAgent(Number(act.dataset.approvalIndex), act.dataset.approvalAction === 'approve'); }
});
$a('#rt-mode-switch').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-rt-mode]'); if (btn) switchMode(btn.dataset.rtMode);
});
$a('#new-chat').addEventListener('click', newChat);
$a('#new-chat-top').addEventListener('click', newChat);

updateModeUI();
updateThreadLabel();
renderAll();
loadStats();
