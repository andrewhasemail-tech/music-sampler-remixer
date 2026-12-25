// Runs the same jobs on several models and shows which ones got them done, how long they took and what they cost.
//
//   import { compareRoutes } from './compare.mjs';
//   const compare = compareRoutes(agent, tasks);      // agent comes from createAgent()
//   if (await compare(req, res)) return;              // then open /agent-compare in the app
//
// Each task is { name, system, prompt, schema, check, judge, preview }. Use the app's real prompt and schema.
//   check(answer)    true when the job is done, or a short sentence saying what is wrong. For things with a right answer.
//   judge: true      the person picks the best result without seeing which model made it. For things like how a part sounds.
//   preview(answer)  what the person judges: text, or { type: 'audio/wav', data: Buffer }. Images work too.
// A task needs check, judge or both.
//
// For an app whose agent does the work itself in several steps, or whose server is not Node.js, give the task
//   run({ connection, model, signal })   instead of system, prompt and schema.
// It resets a throwaway copy of a project, has the app do the job with that model, and returns { answer, cost, billing, actual },
// where answer is what the app ended up with. The app must enforce its own spending limit there.
// A comparison never runs the agent's suggested actions and never changes the model the app is using.

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const PREVIEW_TYPES = /^(audio\/(wav|mpeg|ogg|mp4)|image\/(png|jpeg|webp))$/;

// These say something about the setup or the service, not about how good the model is, so they do not count against it.
const NOT_THE_MODEL = new Set(['setup', 'limit', 'paid-off', 'offline', 'stopped', 'failed', 'too-long']);
// After one of these, the rest of that model's jobs would fail the same way.
const GIVE_UP = new Set(['setup', 'limit', 'paid-off', 'offline', 'stopped']);

export async function runComparison(agent, tasks, models, { runs = 1, signal, onResult = () => {} } = {}) {
  if (!agent.canCompare) throw new Error('Update agent-models.mjs first. This copy cannot compare models.');
  // One at a time: two local models at once would slow each other down and spoil the times.
  for (const use of models) {
    let skip = null;
    for (const task of tasks) for (let run = 1; run <= runs; run++) {
      const result = { ...use, task: task.name, run };
      if (signal?.aborted) skip = 'Stopped.';
      if (skip) { onResult({ ...result, outcome: 'not run', note: skip }); continue; }
      const start = Date.now();
      try {
        const r = task.run ? await task.run({ ...use, signal })
          : await agent.ask({ system: task.system, prompt: task.prompt, schema: task.schema, minutes: task.minutes, signal, use });
        Object.assign(result, { seconds: (Date.now() - start) / 1000, cost: r.cost, billing: r.billing, actual: r.actual, answer: r.answer });
        try {
          const verdict = task.check ? await task.check(r.answer) : true;
          result.outcome = !task.check ? 'answered' : verdict === true ? 'done' : 'wrong';
          if (verdict !== true) result.note = String(verdict || 'Did not do the job.');
          if (task.judge) {
            const p = task.preview ? await task.preview(r.answer) : JSON.stringify(r.answer, null, 2);
            if (typeof p !== 'string' && !PREVIEW_TYPES.test(p?.type)) throw new Error('preview must return text, audio or an image');
            result.preview = p;
          }
        } catch (e) { result.outcome = 'not run'; result.note = `The task itself broke: ${e.message}`; }
      } catch (e) {
        result.seconds = (Date.now() - start) / 1000;
        result.outcome = NOT_THE_MODEL.has(e.code) || !e.code ? 'not run' : 'wrong';
        result.note = e.message;
        if (GIVE_UP.has(e.code)) skip = e.message;
      }
      onResult(result);
    }
  }
}

const middle = (list) => { const s = [...list].sort((a, b) => a - b); return s.length ? (s[(s.length - 1) >> 1] + s[s.length >> 1]) / 2 : null; };

// One line for each model. picks holds the index of each result the person chose as best.
export function summarise(results, picks = []) {
  const rows = new Map();
  results.forEach((r, i) => {
    const key = `${r.connection} ${r.model}`;
    if (!rows.has(key)) rows.set(key, { connection: r.connection, model: r.model, actual: '', done: 0, judged: 0, notRun: 0, picked: 0, cost: 0, billing: '', times: [] });
    const row = rows.get(key);
    if (r.outcome === 'not run') row.notRun++; else row.times.push(r.seconds);
    if (r.outcome === 'done' || r.outcome === 'wrong') { row.judged++; if (r.outcome === 'done') row.done++; }
    row.actual ||= r.actual || ''; row.billing ||= r.billing || ''; row.cost += r.cost || 0;
    if (picks.includes(i)) row.picked++;
  });
  return [...rows.values()].map(({ times, ...row }) => ({ ...row, seconds: middle(times) }));
}

// The rounds the person judges: every model's result for the same job and the same repeat.
export function roundsOf(results) {
  const rounds = new Map();
  results.forEach((r, i) => { if (r.preview !== undefined) { const k = `${r.task} ${r.run}`; rounds.set(k, [...(rounds.get(k) || []), i]); } });
  return [...rounds.values()].filter((list) => list.length > 1);
}

// app: a short name. Past results are kept in the same folder as the app's other agent settings.
export function compareRoutes(agent, tasks, { app = 'my-app', folder = path.join(os.homedir(), '.app-agents') } = {}) {
  if (!/^[a-z0-9-]+$/.test(app)) throw new Error('Give the app a short name such as my-app.');
  for (const t of tasks) if (!t.name || !(t.check || t.judge)) throw new Error('Each task needs a name, and check, judge or both.');
  if (new Set(tasks.map((t) => t.name)).size !== tasks.length) throw new Error('Give each task a different name.');
  const file = path.join(folder, `${app}-comparisons.json`);
  const past = () => {
    let raw;
    try { raw = fs.readFileSync(file, 'utf8'); } catch (e) { if (e.code === 'ENOENT') return []; throw e; }
    try { return JSON.parse(raw); } catch { throw new Error(`The past results file is damaged: ${file}. Move it away to start a new one.`); }
  };
  const keep = (entry) => {
    const all = [...past(), entry];
    fs.mkdirSync(folder, { recursive: true, mode: 0o700 });
    fs.writeFileSync(`${file}.tmp`, JSON.stringify(all, null, 2), { mode: 0o600 });
    fs.renameSync(`${file}.tmp`, file);
  };
  let job = null; // one comparison at a time
  return async (req, res) => {
    const name = /^\/agent-compare(?:\/(\w+))?$/.exec(req.url.split('?')[0]);
    if (!name) return false;
    const send = (code, data) => { res.writeHead(code, { 'content-type': 'application/json', 'cache-control': 'no-store' }); res.end(JSON.stringify(data)); };
    // Other websites open in the browser must not be able to start or read a comparison.
    const host = req.headers.host || '', origin = req.headers.origin;
    if (!/^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(host) || (origin && origin !== `http://${host}`)) { send(403, { error: 'Not allowed.' }); return true; }
    const state = () => ({ running: !!job?.running, error: job?.error || '', total: job?.total || 0, tasks: tasks.map((t) => t.name), saved: !!job?.saved, id: job?.id || 0,
      results: (job?.results || []).map((r) => (r.preview && typeof r.preview !== 'string' ? { ...r, preview: { type: r.preview.type } } : r)),
      rounds: job && !job.running ? roundsOf(job.results) : [], summary: summarise(job?.results || [], job?.picks), past: past() });
    try {
      const post = req.method === 'POST' && /^application\/json/.test(req.headers['content-type'] || '');
      if (req.method === 'GET' && !name[1]) { res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' }); res.end(PAGE); }
      else if (req.method === 'GET' && name[1] === 'state') send(200, state());
      else if (req.method === 'GET' && name[1] === 'menu') send(200, await agent.menu());
      else if (req.method === 'GET' && name[1] === 'preview') {
        const p = job?.results[Number(new URL(req.url, 'http://x').searchParams.get('i'))]?.preview;
        if (!p?.data) send(404, { error: 'Not found.' });
        else { res.writeHead(200, { 'content-type': p.type, 'content-length': p.data.length, 'x-content-type-options': 'nosniff', 'cache-control': 'no-store' }); res.end(p.data); }
      } else if (post && name[1] === 'finish') {
        let body = '';
        for await (const part of req) { body += part; if (body.length > 10000) throw new Error('Too much data.'); }
        const { picks } = JSON.parse(body);
        if (!job || job.running || job.saved) throw new Error('There is nothing to save.');
        const rounds = roundsOf(job.results);
        // One pick at most from each round.
        if (!Array.isArray(picks) || new Set(picks.map((i) => rounds.findIndex((l) => l.includes(i)))).size !== picks.length
          || picks.some((i) => !rounds.some((l) => l.includes(i)))) throw new Error('Those picks do not match the results.');
        const entry = { date: new Date().toISOString(), tasks: tasks.map((t) => t.name), rounds: rounds.length, models: summarise(job.results, picks) };
        keep(entry); job.picks = picks; job.saved = true;
        send(200, state());
      } else if (post && name[1] === 'stop') { job?.stop.abort(); send(200, state()); }
      else if (post && name[1] === 'start') {
        let body = '';
        for await (const part of req) { body += part; if (body.length > 10000) throw new Error('Too much data.'); }
        const { models, runs } = JSON.parse(body);
        if (job?.running) throw new Error('A comparison is already running.');
        if (!Array.isArray(models) || !models.length || models.length > 6) throw new Error('Add between one and six models.');
        if (!Number.isInteger(runs) || runs < 1 || runs > 5) throw new Error('Repeat each job between one and five times.');
        const clean = models.map((m) => ({ connection: String(m.connection), model: String(m.model) }));
        const mine = job = { id: Date.now(), running: true, results: [], total: clean.length * tasks.length * runs, stop: new AbortController() };
        runComparison(agent, tasks, clean, { runs, signal: mine.stop.signal, onResult: (r) => mine.results.push(r) })
          .catch((e) => { mine.error = e.message; }).finally(() => {
            mine.running = false;
            // With nothing for the person to judge, the result is kept straight away.
            if (!mine.error && !roundsOf(mine.results).length && mine.results.some((r) => r.outcome !== 'not run')) {
              try { keep({ date: new Date().toISOString(), tasks: tasks.map((t) => t.name), rounds: 0, models: summarise(mine.results) }); mine.saved = true; }
              catch (e) { mine.error = e.message; }
            }
          });
        send(200, state());
      } else send(404, { error: 'Not found.' });
    } catch (e) { send(400, { error: e.message }); }
    return true;
  };
}

const PAGE = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Compare models</title>
<style>
:root{color-scheme:light dark}body{font:16px/1.45 system-ui;margin:2rem auto;max-width:64rem;padding:0 1rem}
select,input,button{font:inherit;max-width:100%}table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border-bottom:1px solid #8886;padding:.5rem;text-align:left;vertical-align:top}.wide{overflow-x:auto}
.done{color:light-dark(#176b2c,#7fd694)}.wrong{color:light-dark(#a3231b,#ff9d94)}pre{white-space:pre-wrap;margin:.3rem 0;font-size:.85rem}small{opacity:.8}
</style>
<h1>Compare models</h1>
<p>Every model gets the same jobs. Nothing in the app is changed, and the app keeps the model it is using now.</p>
<p><label>Where it runs <select id="where"></select></label> <label>Model <input id="model" list="models" autocomplete="off"></label><datalist id="models"></datalist> <button id="add">Add</button></p>
<ul id="picked"></ul>
<p><label>Do each job <select id="runs"><option value="1">once</option><option value="3" selected>3 times</option><option value="5">5 times</option></select></label>
<button id="start">Start</button> <button id="stop" hidden>Stop</button> <button id="save" hidden>Save results</button></p>
<p id="status" role="status"></p><div id="picks"></div><div class="wide" id="summary"></div><div class="wide" id="detail"></div><div class="wide" id="past"></div>
<script type="module">
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const call = async (name, body) => {
  const r = await fetch('/agent-compare/' + name, body && { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json(); if (!r.ok) throw new Error(d.error); return d;
};
const tag = { free: 'free', plan: 'in your plan', paid: 'costs money' };
let menu, picked = [], last, blind = {};
const labelOf = (id) => menu.connections.find((c) => c.id === id)?.label || id;
const fail = (e) => { $('status').textContent = e.message; };

function showModels() {
  const c = menu.connections.find((x) => x.id === $('where').value);
  $('models').replaceChildren(...c.models.map((m) => el('option', { value: m.id, label: m.name })));
  $('model').value = c.models.length === 1 ? c.models[0].id : '';
  $('model').placeholder = 'Pick or type a model';
}
function showPicked() {
  $('picked').replaceChildren(...picked.map((p, i) => el('li', {}, p.model + ' · ' + labelOf(p.connection) + ' ', el('button', { textContent: 'Remove', onclick: () => { picked.splice(i, 1); showPicked(); } }))));
}
$('where').onchange = showModels;
$('add').onclick = () => {
  const p = { connection: $('where').value, model: $('model').value.trim() };
  if (p.model && !picked.some((x) => x.connection === p.connection && x.model === p.model)) { picked.push(p); showPicked(); }
};
$('start').onclick = async () => {
  try { await call('start', { models: picked, runs: +$('runs').value }); poll(); } catch (e) { fail(e); }
};
$('stop').onclick = () => call('stop', {}).catch(fail);
$('save').onclick = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(last.results, null, 2)], { type: 'application/json' }));
  el('a', { href: url, download: 'model-comparison.json' }).click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
};

const row = (cell, items) => el('tr', {}, ...items.map((i) => el(cell, {}, i)));
const nameOf = (m) => m.model + (m.actual && m.actual !== m.model ? ' (' + m.actual + ')' : '');
const cells = (m, rounds) => [nameOf(m), m.judged ? m.done + ' of ' + m.judged + (m.notRun ? ' (' + m.notRun + ' not run)' : '') : m.notRun ? m.notRun + ' not run' : '-',
  rounds ? m.picked + ' of ' + rounds : '-', m.seconds == null ? '-' : m.seconds.toFixed(1) + ' s', m.billing === 'paid' ? '$' + m.cost.toFixed(4) : tag[m.billing] || '-'];
const HEAD = ['Model', 'Jobs done', 'Picked as best', 'Usual time', 'Cost'];

function showPreview(d, i) {
  const p = d.results[i].preview;
  if (typeof p === 'string') return el('pre', { textContent: p });
  const src = '/agent-compare/preview?i=' + i + '&id=' + d.id;
  return p.type.startsWith('audio/') ? el('audio', { controls: true, preload: 'none', src }) : el('img', { src, alt: 'Result', style: 'max-width:100%' });
}

// Blind picks: names, times and costs stay off the page until every round is answered.
function drawPicks(d) {
  if (blind.id !== d.id) blind = { id: d.id, at: 0, picks: [], order: d.rounds.map((l) => l.map((i) => [Math.random(), i]).sort((a, b) => a[0] - b[0]).map((x) => x[1])) };
  if (blind.at >= blind.order.length) return finish();
  const list = blind.order[blind.at], task = d.results[list[0]].task;
  const next = (i) => { if (i != null) blind.picks.push(i); blind.at++; drawPicks(d); };
  $('picks').replaceChildren(el('h2', { textContent: 'Which is best? ' + (blind.at + 1) + ' of ' + blind.order.length }), el('p', { textContent: task }),
    ...list.map((i, n) => el('p', {}, el('strong', { textContent: 'ABCDEF'[n] + ' ' }), showPreview(d, i), ' ', el('button', { textContent: 'Pick ' + 'ABCDEF'[n], onclick: () => next(i) }))),
    el('button', { textContent: 'No clear winner', onclick: () => next(null) }));
}
async function finish() {
  $('picks').replaceChildren();
  try { await call('finish', { picks: blind.picks }); } catch (e) { fail(e); }
  poll();
}

function draw(d) {
  last = d;
  const hide = !d.saved && (d.running || d.rounds.length > 0) && d.tasks.length > 0;
  $('summary').replaceChildren(); $('detail').replaceChildren(); $('picks').replaceChildren(); $('past').replaceChildren();
  if (!d.running && d.rounds.length && !d.saved) drawPicks(d);
  if (d.results.length && !hide) {
    $('summary').append(el('h2', { textContent: 'Results' }), el('table', {}, row('th', HEAD), ...d.summary.map((m) => row('td', cells(m, d.rounds.length)))));
    $('detail').append(el('h2', { textContent: 'Each job' }), el('table', {}, row('th', ['Job', ...d.summary.map((m) => m.model)]), ...d.tasks.map((t) => row('td', [t, ...d.summary.map((k) => {
      const box = el('div');
      d.results.forEach((r, i) => {
        if (r.task !== t || r.connection !== k.connection || r.model !== k.model) return;
        box.append(el('div', { className: r.outcome === 'not run' ? '' : r.outcome, textContent: { done: 'Done', wrong: 'Not done', answered: 'Answered', 'not run': 'Not run' }[r.outcome] + (r.seconds ? ' · ' + r.seconds.toFixed(1) + ' s' : '') }));
        if (r.note) box.append(el('small', { textContent: r.note }));
        if (r.preview && typeof r.preview !== 'string') box.append(showPreview(d, i));
        if (r.answer) box.append(el('details', {}, el('summary', { textContent: 'Answer' }), el('pre', { textContent: JSON.stringify(r.answer, null, 2) })));
      });
      return box;
    })]))));
  }
  if (d.past.length && !hide) {
    const same = (e) => JSON.stringify(e.tasks) === JSON.stringify(d.tasks);
    $('past').append(el('h2', { textContent: 'Past results' }), el('table', {}, row('th', ['Date', ...HEAD]),
      ...[...d.past].reverse().flatMap((e) => e.models.map((m) => row('td', [new Date(e.date).toLocaleDateString() + (same(e) ? '' : ' (different jobs)'), ...cells(m, e.rounds)])))));
  }
}
async function poll() {
  try {
    const d = await call('state');
    if (!last || !d.running || d.id !== last.id) draw(d);
    $('start').disabled = d.running; $('stop').hidden = !d.running; $('save').hidden = !d.saved;
    $('status').textContent = d.error || (d.running ? 'Running: ' + d.results.length + ' of ' + d.total + ' finished' : d.results.length ? (d.saved || !d.rounds.length ? 'Finished' : 'Finished. Pick the best of each to see which model made it.') : '');
    if (d.running) setTimeout(poll, 1000);
  } catch (e) { fail(e); }
}
try {
  menu = await call('menu');
  $('where').append(...menu.connections.map((c) => el('option', { value: c.id, disabled: !c.ready || (c.billing === 'paid' && !menu.paidOn),
    textContent: c.label + ' · ' + tag[c.billing] + (!c.ready ? ' · not set up' : c.billing === 'paid' && !menu.paidOn ? ' · turned off' : '') })));
  const first = menu.connections.find((c) => c.ready && (c.billing !== 'paid' || menu.paidOn));
  if (first) { $('where').value = first.id; showModels(); } else $('status').textContent = 'Set up a model in the app first.';
  poll();
} catch (e) { fail(e); }
</script></html>`;
