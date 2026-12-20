#!/usr/bin/env node
/**
 * Runtime assistant page (/assistant) browser E2E.
 *
 * Requires: local service running on http://127.0.0.1:8790, Chrome installed,
 * Node.js >= 22 (built-in WebSocket), and the local LLM gateway for generated answers.
 *
 * Run:
 *   node tests/ui_runtime_e2e.mjs
 *   node tests/ui_runtime_e2e.mjs http://127.0.0.1:8790
 *
 * The script uses a throw-away Chrome profile, asks two real questions (multi-turn),
 * reloads to verify localStorage restoration, then resets the session.
 * It does not modify knowledge sources, prompts, or versions.
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const BASE = (process.argv[2] || 'http://127.0.0.1:8790').replace(/\/$/, '');
const CHROME = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 9350 + Math.floor(Math.random() * 120);
const PROFILE = join(tmpdir(), `pa-runtime-e2e-${Date.now()}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (!existsSync(CHROME)) {
  console.error(`Chrome not found: ${CHROME}\nSet CHROME_PATH to a Chrome/Edge executable and retry.`);
  process.exit(2);
}

const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  `--user-data-dir=${PROFILE}`, `--remote-debugging-port=${PORT}`, '--window-size=1440,1000',
  `${BASE}/assistant`,
], { stdio: 'ignore' });

let ws;
let page;
try {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = list.find((x) => x.type === 'page' && x.url.includes('/assistant'));
      if (page) break;
    } catch {}
    await sleep(250);
  }
  if (!page) throw new Error('Chrome page target not found (is Chrome available / port blocked?)');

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
        if (attempt < 24 && /context was destroyed|Cannot find context|navigated/i.test(e.message || '')) { await sleep(350); continue; }
        throw e;
      }
    }
  }
  const waitFor = (expr, tries = 240) => js(`(async()=>{ for(let i=0;i<${tries};i++){ try { const v=(${expr}); if(v) return v; } catch(e){} await new Promise(r=>setTimeout(r,250)); } return null; })()`);

  await send('Runtime.enable');
  await send('Page.enable');
  await sleep(900);

  const loaded = await waitFor(`document.readyState==='complete' && !!document.querySelector('.rt-welcome') && document.querySelector('#rt-sources')?.textContent !== '—'`);
  assert.ok(loaded, 'runtime welcome screen did not load');
  console.log('PASS load /assistant empty state');
  const initial = await js(`({
    sources: document.querySelector('#rt-sources').textContent,
    version: document.querySelector('#rt-version').textContent,
    mode: document.querySelector('#rt-mode-text').textContent,
    welcomeMeta: document.querySelector('.rt-welcome-meta')?.textContent
  })`);
  console.log('  state:', JSON.stringify(initial));
  assert.ok(['本机网关已连接', '证据模式'].includes(initial.mode), 'unexpected mode pill');
  assert.ok(initial.mode === '本机网关已连接', 'LLM gateway should be connected for this E2E');
  assert.equal(initial.version, 'v' + (await (await fetch(`${BASE}/api/stats`)).json()).current_version_id);

  // First turn: click a suggestion card.
  await js(`document.querySelector('[data-suggestion="什么时候可以上线？"]').click(); true`);
  const first = await waitFor(`(()=>{const rows=document.querySelectorAll('.rt-row.assistant'); if(rows.length<1 || document.querySelector('.rt-typing')) return null; const box=rows[rows.length-1]; const ans=box.querySelector('.rt-answer')?.textContent||''; return ans.trim() ? {answer: ans.replace(/\\s+/g,' ').slice(0,120), cites: box.querySelectorAll('.rt-cite').length, route: box.querySelector('.rt-route')?.textContent, mode: box.querySelector('.rt-mode-tag')?.textContent, users: document.querySelectorAll('.rt-row.user').length} : null;})()`);
  assert.ok(first, 'first answer timed out');
  assert.equal(first.users, 1);
  assert.ok(first.answer.length > 10, 'answer should not be empty');
  assert.ok(first.cites >= 1, 'knowledge answer should include citations');
  assert.match(first.route || '', /知识检索/);
  console.log('PASS turn 1: suggestion → answer + citations');
  console.log('  mode:', first.mode, '| citations:', first.cites, '| answer:', first.answer);

  // Second turn: type a follow-up; thread_id and history should continue.
  await js(`(()=>{const el=document.querySelector('#rt-input'); el.value='上线前需要做什么？'; el.dispatchEvent(new Event('input',{bubbles:true})); document.querySelector('#rt-send').click(); return true;})()`);
  const second = await waitFor(`(()=>{const rows=document.querySelectorAll('.rt-row.assistant'); if(rows.length<2 || document.querySelector('.rt-typing')) return null; const box=rows[1]; const ans=box.querySelector('.rt-answer')?.textContent||''; return ans.trim() ? {answer: ans.replace(/\\s+/g,' ').slice(0,120), cites: box.querySelectorAll('.rt-cite').length, users: document.querySelectorAll('.rt-row.user').length, session: document.querySelector('#rt-session-label')?.textContent} : null;})()`);
  assert.ok(second, 'second answer timed out');
  assert.equal(second.users, 2);
  assert.ok(second.answer.length > 10);
  assert.ok(second.cites >= 1);
  assert.match(second.session || '', /^会话 /);
  console.log('PASS turn 2: follow-up in same thread');
  console.log('  session:', second.session, '| citations:', second.cites, '| answer:', second.answer);

  // Reload: messages + thread_id should restore from localStorage.
  await js('location.reload(); true');
  await sleep(900);
  const restored = await waitFor(`(()=>{ const rows=document.querySelectorAll('.rt-row'); return rows.length===4 && !document.querySelector('.rt-welcome') && /^会话 /.test(document.querySelector('#rt-session-label')?.textContent||'') ? {rows:rows.length, users:document.querySelectorAll('.rt-row.user').length, replies:document.querySelectorAll('.rt-row.assistant').length, session:document.querySelector('#rt-session-label').textContent} : null; })()`);
  assert.ok(restored, 'messages/thread did not restore after reload');
  console.log('PASS reload: conversation restored', JSON.stringify(restored));

  // New chat: clear localStorage messages + thread.
  await js(`document.querySelector('#new-chat-top').click(); true`);
  const reset = await waitFor(`document.querySelector('.rt-welcome') && document.querySelectorAll('.rt-row').length===0 && !localStorage.getItem('reuse_runtime_messages_v1') && !localStorage.getItem('reuse_runtime_thread_id_v1')`);
  assert.ok(reset, 'new chat did not clear state');
  console.log('PASS new chat: welcome restored, local state cleared');

  assert.deepEqual(exceptions, [], 'JS exceptions were thrown');
  console.log('PASS no JS runtime exceptions');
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
