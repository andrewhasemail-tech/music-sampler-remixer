// Runs the jobs on the Claude models and keeps the results in cache/compare.
//   node compare/run.mjs [--models claude-opus-5-6,haiku] [--jobs bassline,mix]
// First make the test projects: .venv\Scripts\python compare\app_job.py fixtures cache\compare\fixtures

import fs from 'node:fs';
import path from 'node:path';
import { runComparison } from './compare.mjs';
import { NEWEST, option, tasks, WORK } from './music-tasks.mjs';

const models = option('models', NEWEST);
const jobs = tasks.filter((t) => option('jobs', tasks.map((x) => x.id)).includes(t.id));

fs.mkdirSync(path.join(WORK, 'results'), { recursive: true });
await runComparison({ canCompare: true }, jobs, models.map((model) => ({ connection: 'claude-plan', model })), {
  onResult({ preview, answer, ...r }) {
    const job = jobs.find((t) => t.name === r.task).id;
    const kept = { ...r, job, app_seconds: answer?.seconds, api_price: answer?.api_price, turns: answer?.turns,
      tools: answer?.calls.map((c) => c.tool + (c.error ? ' (refused)' : '')), folder: answer?.folder, reply: answer?.reply };
    fs.writeFileSync(path.join(WORK, 'results', `${r.model}-${job}.json`), JSON.stringify(kept, null, 1));
    // No model is named next to a sound, so that reading this doesn't spoil the blind pick.
    console.log(`${r.model.padEnd(7)} ${job.padEnd(9)} ${r.outcome.padEnd(8)} ${(r.seconds || 0).toFixed(0)} s  ${r.note || ''}`);
  },
});
