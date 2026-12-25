// Makes the page for the blind pick from the last results: node compare/blind.mjs
// The page's folder never names a model. Which letter is whose is only in cache/compare/key.json.
import { execFileSync } from 'node:child_process';
import { randomInt } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { NEWEST, option, WORK } from './music-tasks.mjs';

const page = path.join(WORK, 'page'), key = {};
if (fs.existsSync(path.join(WORK, 'key.json'))) throw new Error('There is already a blind pick. Move key.json away to start another.');
fs.rmSync(page, { recursive: true, force: true }); fs.mkdirSync(page, { recursive: true });
for (const [job, letters, kinds] of [['bassline', 'ABCD', { mix: 'mix.wav', solo: 'part.wav' }], ['beat', 'EFGH', { mix: 'mix.wav' }]]) {
  const models = option('models', NEWEST);
  for (let i = models.length - 1; i > 0; i--) { const j = randomInt(i + 1); [models[i], models[j]] = [models[j], models[i]]; }
  models.forEach((model, i) => {
    key[letters[i]] = `${model} ${job}`;
    for (const [kind, file] of Object.entries(kinds)) execFileSync('ffmpeg', ['-v', 'error', '-y', '-i', path.join(WORK, 'runs', model, job, file),
      '-map_metadata', '-1', '-b:a', '192k', path.join(page, `${letters[i]}-${kind}.mp3`)]);
  });
}
fs.copyFileSync(path.join(import.meta.dirname, 'pick-page.html'), path.join(page, 'index.html'));
fs.writeFileSync(path.join(WORK, 'key.json'), JSON.stringify(key, null, 1));
