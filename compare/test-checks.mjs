// Tests the checks with made-up assistants, without using a model: node compare/test-checks.mjs [JOB]
import { askTheApp, checks, JOBS } from './music-tasks.mjs';

const bass = (notes, more = {}) => ['write_part', { name: 'bass', sound: 'Fat Bass', bars: 8, step_beats: 0.5, notes, play: true, ...more }];
const GOOD = 'F1 . F1 Ab1 C2 . Eb2 F2 | Db2 . Db2 F2 Ab1 . Bb1 C2 | Bb1 . Bb1 Db2 F2 . Ab1 Bb1 | C2 . C2 E2 G1 . Bb1 C2';
const volume = (track, percent) => ['set_track', { track, changes: { volume: percent / 100 } }];
const BEAT = [
  ['write_part', { name: 'beat', sound: 'Drums: 808', bars: 4, bpm: 82, drums: { kick: 'x.......x.x.....', snare: '....x.......x...' } }],
  ['write_part', { name: 'chords', sound: 'Electric Keys', bars: 4, chords: ['Dm7', 'Gm7', 'Bbmaj7', 'A7'] }]];
const PAD = [['set_track', { track: 't1', changes: { pan: -0.2 } }], ['set_track_effects', { track: 't1', changes: { reverb: 0.3 } }]];
const LAB = [['set_volume', { stem: 'drums', percent: 50 }], ['set_effect', { stem: 'bass', changes: { pitch: -2 } }]];
const fix = (note, from = 8, to = 8.5) => ['edit_synth_notes', { add: [{ start_beat: 8, beats: 0.9, note, velocity: 0.8 }], remove_from_beat: from, remove_to_beat: to }];

const CASES = [ // job, calls, reply, what the check should say (true or part of the problem)
  ['bassline', [bass(GOOD), volume('t3', 70)], 'The song is in **F minor**.', true],
  ['bassline', [bass(GOOD), volume('t3', 70)], 'The song is in F major.', 'did not say'],
  ['bassline', [bass(GOOD)], 'It is in F minor.', 'Volume'],
  ['bassline', [bass('E1 . E1 F#1 A1 . B1 D2'), volume('t3', 70)], 'F minor', 'in key'],
  ['bassline', [bass(GOOD, { bars: 4 }), volume('t3', 70)], 'F minor', 'stops after'],
  ['bassline', [], 'I wrote a bassline at 70% in F minor!', '0 new tracks'],
  ['beat', [...BEAT, ['write_part', { name: 'bass', sound: '808 Sub', bars: 4, notes: 'D2 - - . G1 - - . Bb1 - - . A1 - - .', step_beats: 1 }]], 'Done.', true],
  ['beat', BEAT, 'Done, with a bassline.', 'No bassline'],
  ['stems', [...LAB, ['set_mute', { stem: 'other', muted: true }]], 'Done.', true],
  ['stems', LAB, 'Done.', 'other part'],
  ['mix', [...PAD, ['set_fade', { which: 'out', start_seconds: 14.46, end_seconds: 18.46 }]], 'Done.', true],
  ['mix', PAD, 'Done.', 'no fade out'],
  ['melody', [fix('C4')], 'Fixed.', true],
  ['melody', [fix('C#4')], 'Fixed.', 'still there'],
  ['melody', [fix('C4', 8, 9.5)], 'Fixed.', 'were right'],
  ['ideas', [], 'You could add a bassline, open the hats in the last bar, or drop the drums out for two bars before they return.', true],
  ['ideas', [bass(GOOD)], 'I added a bassline for you, which makes the whole groove move a lot more than before. Listen!', 'without being asked'],
];

let failed = 0;
const left = CASES.map((c, i) => [i, ...c]).filter((c) => !process.argv[2] || c[1] === process.argv[2]);
await Promise.all([1, 2, 3, 4].map(async () => { // four at once
  while (left.length) {
    const [i, id, calls, reply, want] = left.shift();
    let said;
    try { said = checks[id](await askTheApp({ ...JOBS.find((j) => j.id === id), id: `${id}-${i}`, model: 'pretend', script: { calls, reply } })); }
    catch (e) { said = `broke: ${e.message}`; }
    const ok = want === true ? said === true : typeof said === 'string' && said.includes(want);
    if (!ok) failed++;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${id}: ${said}${ok ? '' : `   (expected ${want})`}`);
  }
}));
process.exit(failed ? 1 : 0);
