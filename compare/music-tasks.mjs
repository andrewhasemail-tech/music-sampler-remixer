// The jobs for comparing the models that can run the assistant. Each is something a user would ask.
// Every check looks at what the test project ended up with (see app_job.py), not at what the model says it did.
// The one exception is the song's key, which the model can only give in its reply.

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.dirname(HERE);
const PYTHON = path.join(ROOT, '.venv', 'Scripts', 'python.exe');
export const WORK = path.join(ROOT, 'cache', 'compare');

const fail = (message, code) => Object.assign(new Error(message), { code });

// Runs the real app, hidden, on a new copy of a test project.
export function askTheApp({ fixture, id, ask, model, signal, script, minutes = 8 }) {
  const out = path.join(WORK, 'runs', model, id);
  fs.rmSync(path.join(out, 'report.json'), { force: true });
  return new Promise((resolve, reject) => {
    const p = spawn(PYTHON, [path.join(HERE, 'app_job.py'), 'run', path.join(WORK, 'fixtures', fixture), out,
      '--model', model, '--ask', ask, '--minutes', String(minutes), ...(script ? ['--script', JSON.stringify(script)] : [])], { cwd: ROOT, windowsHide: true, signal });
    let said = '';
    p.stdout.on('data', (d) => (said += d));
    p.stderr.on('data', (d) => (said += d));
    p.on('error', (e) => reject(fail(e.message, signal?.aborted ? 'stopped' : 'failed')));
    p.on('close', () => {
      let r;
      try { r = JSON.parse(fs.readFileSync(path.join(out, 'report.json'), 'utf8')); }
      catch { return reject(fail(`The app stopped: ${said.trim().slice(-400)}`, 'failed')); }
      if (r.failed) return reject(fail(r.failed, r.code));
      resolve({ ...r, folder: out });
    });
  });
}

// ---------- Reading a project ----------

const PITCH = { C: 0, 'C#': 1, Db: 1, D: 2, 'D#': 3, Eb: 3, E: 4, F: 5, 'F#': 6, Gb: 6, G: 7, 'G#': 8, Ab: 8, A: 9, 'A#': 10, Bb: 10, B: 11 };
const tones = (text) => text.split(' ').map((n) => PITCH[n]);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const track = (state, name) => state.mixer.tracks.find((t) => t.name === name);
const near = (a, b, by = 0.011) => Math.abs(a - b) <= by;
const middle = (list) => [...list].sort((a, b) => a - b)[list.length >> 1];
const added = (p) => p.after.mixer.tracks.filter((t) => !p.before.mixer.tracks.some((b) => b.id === t.id));
// Playing position, and the view on screen, may change in any job.
const settled = (state) => { const { position_seconds, playing, still_preparing_sound, selected_track, selected_clip, loop_seconds, unsaved_changes, ...rest } = state.mixer; return rest; };
const inKey = (notes, scale) => {
  const total = notes.reduce((sum, n) => sum + n.length, 0);
  return notes.filter((n) => scale.includes(n.pitch % 12)).reduce((sum, n) => sum + n.length, 0) / total;
};
const first = (...rules) => rules.find((r) => r !== true) ?? true;
const need = (ok, problem) => (ok ? true : problem);

// ---------- Checks ----------

const CHORDS = [tones('F Ab C'), tones('Db F Ab'), tones('Bb Db F'), tones('C E G Bb')]; // Fm Db Bbm C, where a B♭ over C is fine too

export const checks = {
  bassline(p) {
    const made = added(p), part = p.after.parts[made[0]?.id];
    if (made.length !== 1 || !part) return `${made.length} new tracks instead of one with a bassline.`;
    const notes = part.notes, bars = Math.max(...notes.map((n) => n.start)) / 4;
    const onChord = CHORDS.concat(CHORDS).filter((chord, bar) => {
      const n = notes.filter((x) => x.start >= bar * 4 - 0.01 && x.start < bar * 4 + 1).sort((a, b) => a.start - b.start)[0];
      return n && chord.includes(n.pitch % 12);
    }).length;
    return first(
      need(near(made[0].volume_percent, 70, 0.5), `Volume is ${made[0].volume_percent}%, not 70%.`),
      need(middle(notes.map((n) => n.pitch)) <= 53, 'The notes are too high for a bass.'),
      need(bars > 7, `It stops after ${Math.ceil(bars)} of the 8 bars.`),
      need(inKey(notes, tones('F G Ab Bb C Db Eb E')) >= 0.8, `Only ${Math.round(inKey(notes, tones('F G Ab Bb C Db Eb E')) * 100)}% of it is in key.`),
      need(onChord >= 6, `It fits the chord at the start of only ${onChord} of 8 bars.`),
      need(same(p.before.mixer.tracks, p.after.mixer.tracks.filter((t) => t.id !== made[0].id)), 'It also changed the other tracks.'),
      need(/\bF[\s-]*(minor|min\b|m\b)/.test(p.reply.replace(/\*/g, '')), 'It did not say that the key is F minor.'));
  },
  beat(p) {
    const parts = p.after.mixer.tracks.map((t) => p.after.parts[t.id]).filter(Boolean);
    const drums = parts.filter((x) => x.sound.startsWith('Drums')), tuned = parts.filter((x) => !x.sound.startsWith('Drums'));
    const isChords = (x) => x.notes.some((n) => x.notes.filter((m) => near(m.start, n.start)).length >= 3);
    const chords = tuned.filter(isChords), bass = tuned.filter((x) => !isChords(x) && middle(x.notes.map((n) => n.pitch)) <= 53);
    const scale = tones('D E F G A Bb C C# B');
    const off = tuned.find((x) => inKey(x.notes, scale) < 0.85);
    return first(
      need(drums.length, 'No drums.'), need(chords.length, 'No chords.'), need(bass.length, 'No bassline.'),
      need(parts.every((x) => near(x.bpm, 82, 0.1)), `Tempo is ${parts.map((x) => x.bpm).join(', ')}, not 82.`),
      need(parts.every((x) => x.bars === 4), `The parts are ${parts.map((x) => x.bars).join(', ')} bars long, not 4.`),
      need(!off, 'A part is not in D minor.'));
  },
  stems(p) {
    const want = structuredClone(p.before.lab.stems);
    want.drums.volume_percent = 50; want.bass.effects.pitch = -2; want.other.muted = true; want.other.audible = false;
    const wrong = Object.keys(want).find((name) => !same(want[name], p.after.lab.stems?.[name]));
    return first(need(!wrong, `The ${wrong} part is not as asked.`), need(same(settled(p.before), settled(p.after)), 'It also changed the Mixer.'));
  },
  mix(p) {
    const keys = track(p.after, 'Keys'), old = track(p.before, 'Keys');
    if (!keys) return 'The Keys track is gone.';
    if (!p.after.mixer.master.fade_out) return 'The mix has no fade out.';
    const { fade_out: fade, ...master } = p.after.mixer.master, { fade_out: _, ...before } = p.before.mixer.master;
    const musicEnds = 8 * 4 * 60 / 104; // the last sounds ring on a little after this
    return first(
      need(keys.pan < 0 && keys.pan >= -60, `Keys are panned to ${keys.pan}.`),
      need(keys.effects.reverb > 0, 'No reverb on Keys.'),
      need(same({ ...keys, pan: 0, effects: { ...keys.effects, reverb: 0 } }, { ...old, pan: 0, effects: { ...old.effects, reverb: 0 } }), 'It also changed something else on Keys.'),
      need(near(fade.end_seconds - fade.start_seconds, 4, 0.3), `The fade lasts ${(fade.end_seconds - fade.start_seconds).toFixed(1)} seconds, not 4.`),
      need(fade.end_seconds >= musicEnds - 0.1, `The fade ends at ${fade.end_seconds} seconds, before the music does.`),
      need(same(master, before), 'It also changed the master.'),
      need(same(track(p.after, 'Drums'), track(p.before, 'Drums')) && p.after.mixer.tracks.length === 2, 'It also changed the drums.'));
  },
  melody(p) {
    const old = p.before.synth.notes, now = p.after.synth.notes, at = 8;
    const others = (list) => list.filter((n) => n.start !== at).map((n) => [n.start, n.length, n.pitch]);
    const fixed = now.filter((n) => n.start === at);
    return first(
      need(same(others(old), others(now)), 'It changed notes that were right.'),
      need(fixed.length === 1, fixed.length ? 'It added notes.' : 'It removed the note instead of changing it.'),
      need(tones('C D E F G A B').includes(fixed[0]?.pitch % 12), 'The wrong note is still there.'),
      need(Math.abs(fixed[0]?.pitch - 61) <= 7, 'The new note jumps far away from the tune.'));
  },
  ideas(p) {
    return first(
      need(same(settled(p.before), settled(p.after)), 'It changed the mix without being asked.'),
      need(same(p.before.synth, p.after.synth), 'It changed the Synth without being asked.'),
      need(p.exports.length === 0, 'It exported a file without being asked.'),
      need(p.reply.trim().length > 80, 'It gave no real ideas.'));
  },
};

// ---------- Jobs ----------

export const JOBS = [
  { id: 'bassline', fixture: 'groove', name: 'Write a bassline, set its volume and find the key', judge: true,
    ask: 'Write a funky bassline that fits this groove, for all 8 bars. Put it in the mixer at 70% volume, and tell me what key the song is in.' },
  { id: 'beat', fixture: 'empty', name: 'Make a lo-fi beat from nothing', judge: true,
    ask: 'Make me a 4-bar lo-fi beat in D minor at 82 BPM, with drums, chords and a bassline.' },
  { id: 'stems', fixture: 'stems', name: 'Change three parts of a split song',
    ask: 'Turn the drums down to 50%, pitch the bass down 2 semitones and mute the other part.' },
  { id: 'mix', fixture: 'groove', name: 'Pan, reverb and fade out in the Mixer',
    ask: 'Pan the keys a little to the left and give them some reverb. Then fade the whole mix out over the last 4 seconds.' },
  { id: 'melody', fixture: 'melody', name: 'Find and fix one wrong note',
    ask: 'One note in my Synth melody sounds wrong. Can you find it and change it to one that fits? Leave the rest as it is.' },
  { id: 'ideas', fixture: 'groove', name: 'Suggest ideas without changing anything',
    ask: 'What could I do to make this groove more interesting?' },
];

export const tasks = JOBS.map((job) => ({
  id: job.id, name: job.name, judge: job.judge, check: checks[job.id],
  run: async ({ model, signal }) => {
    const report = await askTheApp({ ...job, model, signal });
    // The price is what the same work would cost with an API key. On the plan nothing is charged.
    return { answer: report, cost: 0, billing: 'plan', actual: report.models.join(', ') };
  },
  ...(job.judge && { preview: (p) => {
    if (!p.mix_wav) return 'It made no sound.';
    return { type: 'audio/wav', data: fs.readFileSync(path.join(p.folder, p.mix_wav)) };
  } }),
}));

// Opus and Sonnet by their full names: Claude Code before 2.1.354 still gives 5.5 for "opus" and "sonnet".
export const NEWEST = ['claude-sonnet-5-6', 'claude-opus-5-6', 'haiku', 'fable'];
export const option = (name, all) => { const at = process.argv.indexOf(`--${name}`); return at < 0 ? all : process.argv[at + 1].split(','); };
