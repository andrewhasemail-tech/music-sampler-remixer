# How accurate the analysis and part copying are

Measured with `tests/measure_accuracy.py` in December 2026, in two ways:

1. **Made-up music with known answers.** The app's own synth plays parts whose every note,
   chord and beat is known, so the results can be scored exactly.
2. **Four real songs** that had been split into parts: a trap song, a live recording of a
   singer-songwriter with a band, and two songs by an old-time blues/folk musician (one studio,
   one live). There is no written answer for these (nobody tapped the beat or wrote down the notes),
   so they are checked against each other and by ear, and the numbers below say what each one
   really measures.

## Made-up music (known answers)

| What | Result |
|---|---|
| Tempo, 6 tempos from 78 to 174 BPM | 5 exact; 78 BPM read as 156 (double) |
| Key, 8 keys | 7 right; F# minor read as A major (its relative major, which uses the same notes) |
| Chords, one per bar | 100% of bars right |
| Loudness, 997 Hz tone at -23 dBFS | -23.0 LUFS (exactly right). On a real song it agreed with FFmpeg's EBU R128 meter within 0.1 LU |
| Drum hits after a drum split, straight and triplet hi-hats | kick 97%, snare 100%, hi-hat 99% |
| Bass line, "Fat Bass" sound | note score 0.86, played back 0.97 alike |
| Bass line, "808 Sub" sound | note score 0.71, played back 0.90 |
| Melody, "Square Lead" | note score 0.45, played back 0.89 |
| Melody, "Pluck" | note score 0.50, played back 0.83 |
| Arpeggio, "Electric Keys" | note score 0.50, played back 0.94 |
| Chords, "Electric Keys" | note score 0.58, played back 0.81 |
| Chords, "Warm Pad" (slow, soft) | note score 0.08, played back 0.75 |

"Note score" is the standard F-measure (mir_eval, a note counts when its pitch is right and it
starts within 50 ms): 1.0 means every note found and nothing extra. "Played back" compares the
copy, played with a plain sound, with the original: how alike their notes (pitch classes) and
attacks are.

What this shows: **bass lines and single drum hits copy well; melodies and chords are found
in the right notes but not always as the same individual notes.** Repeated notes, held pad
chords and fast melodies get merged or split differently from how they were played. Soft pads
(slow attack) are the worst case: the notes are mostly right in pitch (0.75 alike played back)
but their starts are smeared, so few notes line up exactly.

## Real songs

Copies are of one minute of each part, from 0:30.

| | Trap song | Live singer-songwriter | Blues, studio | Blues, live |
|---|---|---|---|---|
| Tempo | 150.9 BPM, steady (wobble 2%) | 143 BPM, drifts (35%) | 126 BPM, drifts (50%) | 107.5 BPM, drifts (21%); the Mixer's older detector said 104.3 |
| Key (how sure) | C major (0.3, probably wrong) | Eb major (0.39) | Eb minor (0.76) | Bb major (0.69) |
| Chords in that key | 71% | 83% | 45% | 79% |
| Bass copy: notes, pitch / timing match | 178, 0.77 / 0.50 | 25, 0.82 / 0.13 | 182, 0.95 / 0.73 | 56, 0.83 / 0.21 |
| Vocal tune copy | 15, 0.80 / 0.14 | 235, 0.82 / 0.67 | 123, 0.84 / 0.70 | 160, 0.79 / 0.57 |
| Guitar copy | 15, 0.60 / 0.09 | 188, 0.78 / 0.59 | 300, 0.83 / 0.66 | (no guitar part) |
| Piano copy | (none) | 32, 0.79 / 0.12 | (none) | (none) |
| "Other" copy | 13, 0.81 / 0.03 | 12, 0.69 / 0.04 | 73, 0.86 / 0.28 | 567, 0.92 / 0.67 |
| Drums, after a drum split | 100% of hits kept on the grid | (not split) | (not split) | (not split) |

The trap song's bass was re-measured after a last change to the code; the other one-note-at-a-time
copies (vocals, the other basses) were measured just before it, which changes them very little.

How to read this:

- **Tempo**: "wobble" is how far the beats drift from a perfectly even beat. The trap song is
  steady (2%). The live recordings drift a lot (21–50%), because they were played without a
  click track; for those the BPM is an average and the copy's grid won't match every bar.
- **Key**: "sure" is the analysis's own confidence. On the trap song it is 0.3 (unsure), and the
  vocal's most used notes don't agree with the key it picked, so that key is probably wrong.
  Blues uses dominant-7th chords that are "outside" any one key, so a low "chords in key" share
  (45%) is normal there.
- **Pitch match** and **timing match** compare the copy, played back, with the original part.
  Pitch match is how alike the notes are (1.0 = same notes in the same proportions); timing
  match is the share of attacks that line up within 70 ms.
- **Drums**: the share shows how many hits found in the drum parts the copy kept on its grid.
  It checks the copying, not the hearing: it does not say whether the drum split itself found
  every hit.

## Where copies will be rough

- **Sound.** The copy picks the closest of the synth's sounds and tunes its filter and envelope.
  It gets the general character (dark/bright, plucky/held) but will never sound like the real
  instrument, a real guitar or a voice. For drums, "the song's own drums" uses hits cut out of the
  song, which is much closer.
- **Vocals.** Only the tune is copied, as synth notes. Words can't be reproduced.
- **Thick chords** (strummed guitar, piano with both hands, pads): most notes are right but some
  are missing or extra, and the timing is loose.
- **Parts that play rarely or quietly** (a guitar fill, a piano in the background) give very few
  notes and low timing match: on the real songs, several such parts were copied as 12–32 notes.
- **Songs played without a click track** drift away from the grid; the copy will drift from the
  original over time.
- **Tempo half or double.** A song at 78 BPM may be read as 156 (and the other way round). The
  assistant is told to mention it; you can just say "it's actually half that".
- **Relative keys** (A minor vs C major) share the same notes and are easy to confuse.
- **Mixes are only as good as the split.** Parts are copied from the split song, so bleed between
  parts (a bit of guitar in the vocal, say) turns into wrong notes.

## Checking it yourself

    .venv\Scripts\python tests\measure_accuracy.py "song one.mp3" "song two.mp3"

Split each song first (the real-song part reads the split parts). Without songs it measures only
the made-up music.
