#!/usr/bin/env node
/**
 * Agentic RAG runtime-page E2E.
 *
 * WARNING: this test exercises the human-in-the-loop knowledge write path and
 * WILL add one knowledge card (and a new version) to the target instance after
 * approval. Run it against a throw-away instance/data dir, e.g.:
 *
 *   $env:REUSE_DATA_DIR='D:\myself\loreforge\data\_agentic_ui'
 *   .\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8791
 *   node tests/ui_agentic_e2e.mjs http://127.0.0.1:8791
 *
 * Requires Chrome + Node >= 22 + the local LLM gateway.
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const BASE = (process.argv[2] || 'http://127.0.0.1:8790').replace(/\/$/, '');
const CHROME = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 9480 + Math.floor(Math.random() * 80);
const PROFILE = join(tmpdir(), `pa-agentic-e2e-${Date.now()}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (!existsSync(CHROME)) { console.error(`Chrome not found: ${CHROME}`); process.exit(2); }
const stats = async () => (await (await fetch(`${BASE}/api/stats`)).json());
const before = await stats();
assert.equal(before.sources, 2, 'expected the seeded 2-doc test instance');
assert.equal(before.knowledge_items, 0, 'expected a clean test instance without knowledge cards');

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  `--user-data-dir=${PROFILE}`, `--remote-debugging-port=${PORT}`, '--window-size=1440,1000',
  `${BASE}/assistant`,
], { stdio: 'ignore' });

let ws;
try {
  let page;
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = list.find((x) => x.type === 'page' && x.url.includes('/assistant'));
      if (page) break;
    } catch {}
    await sleep(250);
  }
  if (!page) throw new Error('Chrome page target not found');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let nextId = 1; const pending = new Map(); const exceptions = [];
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      if (m.error) p.reject(new Error(JSON.stringify(m.error))); else p.resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      exceptions.push(m.params.exceptionDetails.text || 'exception');
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = nextId++; pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  async function js(expression) {
    for (let attempt = 0; attempt < 25; attempt++) {
      try {
        const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
        if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
        return r.result?.value;
      } catch (e) {
        if (attempt < 24 && /context was destroyed|Cannot find context|navigated/i.test(e.message || '')) { await sleep(400); continue; }
        throw e;
      }
    }
  }
  const waitFor = (expr, tries = 360) => js(`(async()=>{ for(let i=0;i<${tries};i++){ try { const v=(${expr}); if(v) return v; } catch(e){} await new Promise(r=>setTimeout(r,250)); } return null; })()`);
  await send('Runtime.enable'); await send('Page.enable'); await sleep(1000);

  const ready = await waitFor(`document.readyState==='complete' && !!document.querySelector('.rt-welcome') && document.querySelector('#rt-sources')?.textContent==='2' && document.querySelector('#rt-mode-text')?.textContent==='本机网关已连接'`);
  assert.ok(ready, 'runtime page not ready');
  console.log('PASS load /assistant with seeded corpus');

  // Switch to Agentic mode.
  await js(`document.querySelector('[data-rt-mode="agentic"]').click(); true`);
  const switched = await waitFor(`document.querySelector('[data-rt-mode="agentic"]').classList.contains('active') && document.querySelector('.rt-suggest.four') && (document.querySelector('#rt-mode-hint')?.textContent||'').includes('多步检索')`);
  assert.ok(switched, 'Agentic mode switch did not activate');
  console.log('PASS switch to Agentic mode; welcome shows HITL suggestion');
  console.log('  hint:', await js(`document.querySelector('#rt-mode-hint').textContent`));

  // Ask the model to propose a knowledge card.
  await js(`document.querySelector('[data-suggestion^="请把发布窗口"]').click(); true`);
  const pendingShown = await waitFor(`document.querySelector('.rt-approval') && document.querySelector('[data-approval-action="approve"]') && document.querySelector('.rt-route.agentic')`);
  assert.ok(pendingShown, 'expected an approval card (model did not reach interrupt)');
  const pendingInfo = await js(`({title:document.querySelector('.rt-approval-title')?.textContent.trim(), statement:document.querySelector('.rt-approval-card p')?.textContent.trim(), quote:document.querySelector('.rt-approval-evidence span')?.textContent.trim(), trace:document.querySelector('.rt-trace summary')?.textContent.trim(), state:document.querySelector('.rt-approval-state')?.textContent.trim()})`);
  console.log('PASS interrupt: approval card shown before any write');
  console.log('  proposal:', JSON.stringify(pendingInfo));
  assert.ok(pendingInfo.title && pendingInfo.statement && pendingInfo.quote, 'approval card missing proposal fields');
  const mid = await stats();
  assert.equal(mid.knowledge_items, before.knowledge_items, 'knowledge must not change before approval');
  assert.equal(mid.current_version_id, before.current_version_id, 'version must not change before approval');
  console.log('PASS pre-approval database unchanged:', JSON.stringify({ items: mid.knowledge_items, version: mid.current_version_id }));

  // Reload while waiting: the pending approval should be restored from local state + SQLite checkpointer.
  await js('location.reload(); true');
  await sleep(900);
  const restoredPending = await waitFor(`document.querySelector('.rt-approval') && /^会话 /.test(document.querySelector('#rt-session-label')?.textContent||'') && document.querySelector('.rt-composer-tools')`);
  assert.ok(restoredPending, 'pending approval did not restore after reload');
  console.log('PASS reload during approval restored pending card');
  await js(`(()=>{const el=document.querySelector('.rt-approval-comment input'); if(el){ el.value='测试批准，请写入'; el.dispatchEvent(new Event('input',{bubbles:true})); } document.querySelector('[data-approval-action="approve"]').click(); return true;})()`);
  const approved = await waitFor(`!document.querySelector('.rt-approval') && document.querySelector('.rt-approved-line') && document.querySelector('.rt-answer')?.textContent?.trim() && document.querySelector('.rt-trace')`);
  assert.ok(approved, 'approval did not complete');
  const after = await stats();
  assert.equal(after.knowledge_items, before.knowledge_items + 1, 'approved knowledge card should be written');
  assert.notEqual(after.current_version_id, before.current_version_id, 'approval should create a new version');
  const finalInfo = await js(`({line:document.querySelector('.rt-approved-line')?.textContent.trim(), trace:document.querySelector('.rt-trace')?.textContent.replace(/\\s+/g,' ').trim().slice(0,260), answer:(document.querySelector('.rt-address')?.textContent||document.querySelector('.rt-answer')?.textContent||'').replace(/\\s+/g,' ').trim().slice(0,180)})`);
  console.log('PASS approve: knowledge written, version created');
  console.log('  db:', JSON.stringify({ items: after.knowledge_items, version: after.current_version_id }));
  console.log('  ui:', JSON.stringify(finalInfo));
  assert.ok((finalInfo.trace || '').includes('人工批准'), 'trace should show human approval');

  // New chat, propose again, reject this time.
  await js(`document.querySelector('#new-chat-top').click(); true`);
  assert.ok(await waitFor(`document.querySelector('.rt-welcome') && document.querySelector('.rt-suggest.four')`), 'new chat did not reset to welcome');
  await js(`(()=>{const el=document.querySelector('#rt-input'); el.value='请把“Windows 发布脚本中项目路径包含空格时，调用外部命令必须用引号包裹路径，或者使用参数数组传参”这条规则写入知识库，生成一条规则类知识卡片。'; el.dispatchEvent(new Event('input',{bubbles:true})); document.querySelector('#rt-send').click(); return true;})()`);
  assert.ok(await waitFor(`document.querySelector('.rt-approval') && document.querySelector('[data-approval-action="reject"]')`), 'second approval card did not appear');
  const countBeforeReject = (await stats()).knowledge_items;
  await js(`document.querySelector('[data-approval-action="reject"]').click(); true`);
  const rejected = await waitFor(`!document.querySelector('.rt-approval') && document.querySelector('.rt-rejected-line') && document.querySelector('.rt-answer')?.textContent?.trim()`);
  assert.ok(rejected, 'rejection did not complete');
  const afterReject = await stats();
  assert.equal(afterReject.knowledge_items, countBeforeReject, 'rejected proposal must not write knowledge');
  console.log('PASS reject: no knowledge written');

  assert.deepEqual(exceptions, [], 'JS exceptions were thrown');
  console.log('PASS no JS runtime exceptions');
  console.log('AGENTIC E2E OK');
} catch (err) {
  console.error('FAIL:', err?.stack || err);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  try { chrome.kill(); } catch {}
  await sleep(350);
  try { rmSync(PROFILE, { recursive: true, force: true }); } catch {}
  if (process.exitCode === 1) process.exit(1);
}
