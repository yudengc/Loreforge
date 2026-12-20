/* 本地复用版 v0.2 控制台：检索 + 版本回滚 + Prompt 中心 + 知识抽取 */
const state = { threadId: localStorage.getItem('reuse_thread_id') || null, promptSlug: 'knowledge_extract' };
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const setText = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value; };
const fmtTime = (iso) => { if (!iso) return '—'; const d = new Date(iso); return isNaN(d) ? String(iso) : d.toLocaleString('zh-CN', {hour12:false, year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'}); };
const VERSION_KIND = { baseline: '初始基线', ingest: '入库', extract: '知识抽取', remove: '移除来源', restore: '恢复来源', rollback: '回滚' };

function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind; el.textContent = msg;
  $('#toast-root').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; setTimeout(() => el.remove(), 280); }, 4800);
}
async function api(path, options = {}) {
  const opts = Object.assign({}, options);
  opts.headers = Object.assign({}, opts.headers || {});
  if (opts.body && typeof opts.body !== 'string') { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(opts.body); }
  const res = await fetch(path, opts);
  let data = {};
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch { data = { error: text }; } }
  if (!res.ok) throw new Error(data.detail || data.error || `请求失败 (${res.status})`);
  return data;
}
function setMsg(id, msg, kind = '') { const el = $(id); if (el) { el.textContent = msg; el.className = 'msg ' + kind; } }

/* ---------------------------------------------------------------- stats/sources */
async function loadStats() {
  try {
    const s = await api('/api/stats');
    setText('stat-sources', s.sources);
    setText('stat-sources-sub', `共 ${s.sources_total} 条${s.removed_sources ? ' · 已移除 ' + s.removed_sources : ''}`);
    setText('stat-chunks', s.chunks);
    setText('stat-knowledge', s.knowledge_items);
    setText('stat-points', s.qdrant_points);
    setText('stat-version', s.current_version_id ? 'v' + s.current_version_id : '—');
    setText('stat-version-sub', `${s.versions_count} 个版本 · 可回滚`);
    setText('side-version', s.current_version_id ? 'v' + s.current_version_id : '—');
    setText('side-llm', s.llm_configured ? s.llm_model : '证据模式（未配置）');
    setText('hero-sources', s.sources);
    setText('hero-chunks', s.chunks);
    setText('hero-knowledge', s.knowledge_items);
    setText('hero-version', s.current_version_id ? 'v' + s.current_version_id : '—');
  } catch (e) { toast('加载统计失败：' + e.message, 'err'); }
}
function renderSources(sources) {
  const active = sources.filter((s) => s.status === 'active').length;
  $('#source-count').textContent = `${active} active / ${sources.length} 总`;
  if (!sources.length) { $('#source-list').innerHTML = '<div class="empty">还没有来源。粘贴第一份资料并点击“切片 · 嵌入 · 写入”。</div>'; return; }
  $('#source-list').innerHTML = sources.map((s) => {
    const isActive = s.status === 'active';
    return `<div class="source ${isActive ? '' : 'removed'}">
      <div class="source-info"><b>${esc(s.title)}</b>
        <span class="sub-line">#${s.id} · ${esc(s.filename || '粘贴文本')} · ${esc(s.kind)} · ${s.chunks} chunks · ${s.knowledge_items || 0} 张知识卡 ${isActive ? '<span class="status-badge active">active</span>' : '<span class="status-badge removed">已移除</span>'}</span>
        ${isActive ? '' : '<span class="sub-line">原文与知识条目保留；可恢复，或到版本历史回滚</span>'}
      </div>
      <div class="source-actions"><div class="row">
        ${isActive ? `<button class="btn ghost small" type="button" data-source-extract="${s.id}">抽取知识</button>` : ''}
        ${isActive ? `<button class="btn ghost small" type="button" data-source-remove="${s.id}" style="color:#a33">移除</button>` : `<button class="btn primary small" type="button" data-source-restore="${s.id}">恢复</button>`}
      </div></div>
    </div>`;
  }).join('');
}
async function loadSources() {
  try { const d = await api('/api/sources'); renderSources(d.sources || []); }
  catch (e) { $('#source-list').innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`; }
}

/* ---------------------------------------------------------------- prompt center */
async function loadPrompts() {
  try {
    const { prompts } = await api('/api/prompts');
    if (!prompts.length) { $('#prompt-tabs').innerHTML = ''; $('#prompt-editor').innerHTML = '<div class="empty">还没有 Prompt</div>'; return; }
    if (!prompts.some((p) => p.slug === state.promptSlug)) state.promptSlug = prompts[0].slug;
    $('#prompt-tabs').innerHTML = prompts.map((p) => `<button type="button" class="prompt-tab ${p.slug === state.promptSlug ? 'active' : ''}" data-prompt-slug="${esc(p.slug)}">${esc(p.title)}<small>${esc(p.slug)} · 当前 v${p.active_version} · 共 ${p.version_count} 版</small></button>`).join('');
    await loadPromptEditor();
  } catch (e) { $('#prompt-editor').innerHTML = `<div class="empty">加载 Prompt 失败：${esc(e.message)}</div>`; }
}
async function loadPromptEditor() {
  try {
    const p = await api('/api/prompts/' + encodeURIComponent(state.promptSlug));
    const av = p.active_version;
    const versions = p.versions.map((v) => `<div class="prompt-version ${v.active ? 'current' : ''}"><span class="ver-tag">v${v.version}</span>${v.active ? '<span class="status-badge active">当前激活</span>' : ''}<span>${fmtTime(v.created_at)}</span><span>${esc(v.note || '')}</span><span class="faint">T=${v.temperature}</span>${v.active ? '' : `<button type="button" class="btn ghost small" data-prompt-activate="${v.version}" style="margin-left:auto">激活此版本</button>`}</div>`).join('');
    $('#prompt-editor').innerHTML = `<div class="prompt-editor-head"><div><h3>${esc(p.title)}</h3><p>${esc(p.description)}</p></div><span class="badge">当前激活 v${av.version}</span></div>
      <label class="field">Prompt 模板（支持变量：{{source_title}}、{{source_kind}}、{{source_text}}、{{output_schema}}、{{evidence}}）
        <textarea id="prompt-template" class="code" style="min-height:260px"></textarea></label>
      <label class="field">输出 Schema（抽取类 Prompt 使用；回答 Prompt 可留空）
        <textarea id="prompt-schema" class="code" style="min-height:150px"></textarea></label>
      <div class="row2">
        <label class="field">模型（留空则使用 REUSE_LLM_MODEL）<input id="prompt-model" type="text" placeholder="例如 deepseek-chat"></label>
        <label class="field">Temperature<input id="prompt-temperature" type="number" min="0" max="2" step="0.05"></label>
      </div>
      <label class="field">版本备注<input id="prompt-note" type="text" placeholder="例如：加强 evidence 要求，禁止泛标题"></label>
      <div class="row"><button id="save-prompt" class="btn primary" type="button">保存为新版本并激活</button><span id="prompt-msg" class="msg"></span></div>
      <div class="prompt-versions">${versions || '<div class="empty">暂无版本</div>'}</div>`;
    $('#prompt-template').value = av.template || '';
    $('#prompt-schema').value = av.output_schema || '';
    $('#prompt-model').value = av.model || '';
    $('#prompt-temperature').value = av.temperature;
    $('#prompt-note').value = '';
    $('#save-prompt').addEventListener('click', savePrompt);
    document.querySelectorAll('[data-prompt-activate]').forEach((btn) => btn.addEventListener('click', async () => {
      btn.disabled = true;
      try { await api(`/api/prompts/${encodeURIComponent(state.promptSlug)}/activate`, {method:'POST', body:{version:Number(btn.dataset.promptActivate)}}); toast('已激活 v' + btn.dataset.promptActivate, 'ok'); await loadPrompts(); }
      catch (e) { toast(e.message, 'err'); btn.disabled = false; }
    }));
  } catch (e) { $('#prompt-editor').innerHTML = `<div class="empty">加载 Prompt 失败：${esc(e.message)}</div>`; }
}
async function savePrompt() {
  const btn = $('#save-prompt'); btn.disabled = true; setMsg('#prompt-msg', '保存中…');
  try {
    const out = await api(`/api/prompts/${encodeURIComponent(state.promptSlug)}/versions`, {method:'POST', body:{
      template: $('#prompt-template').value, output_schema: $('#prompt-schema').value,
      model: $('#prompt-model').value, temperature: Number($('#prompt-temperature').value || 0.1), note: $('#prompt-note').value || '控制台编辑',
    }});
    toast(`已保存并激活 v${out.active_version.version}`, 'ok'); setMsg('#prompt-msg', '已保存并激活', 'ok');
    await loadPrompts();
  } catch (e) { setMsg('#prompt-msg', e.message, 'err'); toast(e.message, 'err'); btn.disabled = false; }
}

/* ---------------------------------------------------------------- versions */
async function loadVersions() {
  try {
    const { versions } = await api('/api/versions');
    const current = versions.find((v) => v.current);
    $('#version-count').textContent = `${versions.length} 个版本 · 当前 v${current ? current.id : '—'}`;
    if (!versions.length) { $('#version-list').innerHTML = '<div class="empty">还没有版本记录。</div>'; return; }
    $('#version-list').innerHTML = versions.map((v) => {
      const kind = VERSION_KIND[v.kind] || v.kind;
      return `<div class="version-row-main ${v.current ? 'current' : ''}">
        <div class="vid">v${v.id}</div>
        <div class="vmain"><div class="vtitle">${esc(v.title)} <span class="version-kind ${esc(v.kind)}">${esc(kind)}</span> ${v.current ? '<span class="status-badge active">当前</span>' : ''}</div>
          <div class="vsummary">${esc(v.summary)}</div>
          <div class="vmeta"><span>${fmtTime(v.created_at)}</span><span>·</span><span>来源 ${v.stats?.sources ?? 0} · removed ${v.stats?.removed_sources ?? 0} · chunks ${v.stats?.chunks ?? 0} · 知识卡 ${v.stats?.knowledge_items ?? 0}</span>${v.rollback_to ? `<span>· 回滚自 v${v.rollback_to}</span>` : ''}</div>
        </div>
        <div class="vactions">${v.current ? '<span class="badge soft">当前生效</span>' : `<button type="button" class="btn ghost small" data-version-rollback="${v.id}">回滚到此版本</button>`}</div>
      </div>`;
    }).join('');
  } catch (e) { $('#version-list').innerHTML = `<div class="empty">加载版本失败：${esc(e.message)}</div>`; }
}

async function loadAll() { await Promise.allSettled([loadStats(), loadSources(), loadVersions(), loadPrompts()]); }

/* ---------------------------------------------------------------- ingest / extract / source actions */
async function ingest() {
  const title = $('#title').value.trim(); const text = $('#text').value;
  if (!title) { setMsg('#ingest-msg', '请填写标题', 'err'); return; }
  if (!text.trim()) { setMsg('#ingest-msg', '请粘贴内容', 'err'); return; }
  const btn = $('#ingest-btn'); btn.disabled = true; setMsg('#ingest-msg', '正在切片、嵌入、写入本地 Qdrant…');
  try {
    const res = await api('/api/ingest', {method:'POST', body:{title, text, kind:$('#kind').value}});
    setMsg('#ingest-msg', res.message || '已入库', res.duplicate ? '' : 'ok'); toast(res.message || '已入库', res.duplicate ? '' : 'ok');
    if (!res.duplicate) { $('#title').value = ''; $('#text').value = ''; $('#file').value = ''; }
    await loadAll();
  } catch (e) { setMsg('#ingest-msg', e.message, 'err'); toast(e.message, 'err'); }
  finally { btn.disabled = false; }
}
async function extractSource(id, btn) {
  const old = btn.textContent; btn.disabled = true; btn.textContent = '抽取中…'; setMsg('#ingest-msg', '正在调用本地 LLM 抽取知识卡片…');
  try {
    const res = await api(`/api/sources/${id}/extract`, {method:'POST'});
    const extra = (res.warnings && res.warnings.length) ? ' ' + res.warnings.join(' ') : '';
    setMsg('#ingest-msg', (res.message || '抽取完成') + extra, 'ok'); toast(res.message || '抽取完成', 'ok');
    await loadAll();
  } catch (e) { setMsg('#ingest-msg', e.message, 'err'); toast(e.message, 'err'); btn.disabled = false; btn.textContent = old; }
}
async function removeSource(id) {
  if (!confirm(`确定移除来源 #${id}？\n它会被移出检索索引，但原文和知识条目仍保留，可在来源列表恢复或到版本历史回滚。`)) return;
  try { const r = await api(`/api/sources/${id}/remove`, {method:'POST'}); toast(r.message || '已移除', 'ok'); await loadAll(); }
  catch (e) { toast(e.message, 'err'); }
}
async function restoreSource(id) {
  try { const r = await api(`/api/sources/${id}/restore`, {method:'POST'}); toast(r.message || '已恢复', 'ok'); await loadAll(); }
  catch (e) { toast(e.message, 'err'); }
}
async function rollbackVersion(id) {
  if (!confirm(`确定回滚到 v${id} 的完整状态？\n会重建本地 Qdrant 索引，并把回滚记录为新版本。`)) return;
  const btn = document.querySelector(`[data-version-rollback="${id}"]`); if (btn) btn.disabled = true;
  try { const r = await api(`/api/versions/${id}/rollback`, {method:'POST'}); toast(r.message || '已回滚', 'ok'); await loadAll(); }
  catch (e) { toast(e.message, 'err'); if (btn) btn.disabled = false; }
}

/* ---------------------------------------------------------------- ask */
async function ask() {
  const q = $('#question').value.trim();
  if (!q) { setMsg('#ask-msg', '请输入问题', 'err'); return; }
  const btn = $('#ask-btn'); btn.disabled = true; setMsg('#ask-msg', 'LangGraph 正在路由、检索…');
  try {
    const d = await api('/api/ask', {method:'POST', body:{question:q, thread_id:state.threadId}});
    renderAnswer(d); setMsg('#ask-msg', '完成', 'ok');
  } catch (e) { setMsg('#ask-msg', e.message, 'err'); toast(e.message, 'err'); }
  finally { btn.disabled = false; }
}
function renderAnswer(d) {
  const box = $('#answer-box'); box.classList.remove('hidden');
  const rc = $('#route-chip'); rc.textContent = (d.route_labels && d.route_labels[d.route]) || d.route || '—';
  rc.className = 'route-chip' + (d.route === 'direct' ? ' direct' : d.route === 'live_system' ? ' live' : '');
  $('#route-reason').textContent = d.route_reason || '';
  $('#answer-text').textContent = d.answer || '';
  const cites = d.citations || [];
  $('#evidence-count').textContent = cites.length ? `（${cites.length} 条）` : '';
  $('#evidence-list').innerHTML = cites.length ? cites.map((c, i) => {
    const kind = c.entry_type === 'knowledge' ? '知识卡片' : '原文切片';
    return `<details class="evidence-item" ${i === 0 ? 'open' : ''}><summary><span>[${c.ref}] ${esc(c.title || '未命名来源')} · ${kind} · ${esc(c.filename || '')}</span><span class="score">相似度 ${c.score === null ? '—' : c.score}</span></summary><div class="ev-text">${esc(c.text || '')}</div></details>`;
  }).join('') : '<div class="empty">本次没有检索证据</div>';
  $('#answer-foot').textContent = `路由：${d.route} · ${d.llm_used ? '本地 LLM 生成' : '证据模式（未配置本地 LLM）'} · 会话 ${d.thread_id} · 第 ${d.turns} 轮`;
  state.threadId = d.thread_id; localStorage.setItem('reuse_thread_id', d.thread_id);
  $('#thread-badge').textContent = '当前会话 ' + d.thread_id.slice(0, 8);
}

/* ---------------------------------------------------------------- events / init */
$('#ingest-btn').addEventListener('click', ingest);
$('#ask-btn').addEventListener('click', ask);
$('#try-row').addEventListener('click', (e) => {
  const chip = e.target.closest('[data-question]'); if (!chip) return;
  $('#question').value = chip.dataset.question; $('#question').focus(); setMsg('#ask-msg', '已填入示例问题，点击“提交给 LangGraph”即可', '');
});
$('#new-thread').addEventListener('click', () => {
  state.threadId = null; localStorage.removeItem('reuse_thread_id'); $('#thread-badge').textContent = '当前：新会话'; $('#answer-box').classList.add('hidden'); setMsg('#ask-msg', '', '');
});
$('#file').addEventListener('change', async (e) => {
  const f = e.target.files[0]; if (!f) return;
  try {
    const txt = await f.text(); $('#text').value = txt;
    if (!$('#title').value.trim()) $('#title').value = f.name.replace(/\.[^.]+$/, '');
    const ext = f.name.split('.').pop().toLowerCase();
    if (['md','markdown','txt'].includes(ext)) $('#kind').value = 'markdown';
    else if (['py','java','js','ts','json','yaml','yml','xml','html','css','sql','log'].includes(ext)) $('#kind').value = 'code';
    setMsg('#ingest-msg', `已读取 ${f.name}，点击按钮入库`, '');
  } catch (err) { toast('读取文件失败：' + err.message, 'err'); }
});
$('#source-list').addEventListener('click', (e) => {
  const btn = e.target.closest('button'); if (!btn) return;
  if (btn.dataset.sourceExtract) extractSource(Number(btn.dataset.sourceExtract), btn);
  else if (btn.dataset.sourceRemove) removeSource(Number(btn.dataset.sourceRemove));
  else if (btn.dataset.sourceRestore) restoreSource(Number(btn.dataset.sourceRestore));
});
$('#prompt-tabs').addEventListener('click', (e) => {
  const tab = e.target.closest('[data-prompt-slug]'); if (!tab) return;
  state.promptSlug = tab.dataset.promptSlug; loadPrompts();
});
$('#version-list').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-version-rollback]'); if (!btn) return;
  rollbackVersion(Number(btn.dataset.versionRollback));
});

if (state.threadId) $('#thread-badge').textContent = '当前会话 ' + state.threadId.slice(0, 8);
loadAll();
