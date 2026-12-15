# Which splitting models are worth adding

December 2026. Each model split the same 60 seconds of three songs: a blues song with guitar
("The Thing I Done"), a lo-fi rap song with loud drums ("CUTE DEPRESSED") and an opera
recording with orchestra ("Opera arias"). Everything ran on the CPU of the laptop the app was built
on (Intel i7-8565U, 4 cores), offline after a one-time download.

The parts were saved in `test-audio/model-eval/` to compare by ear, and deleted after
listening to save space. The script that made them isn't kept either; the numbers below are
what it measured.

## Results

| Model | Parts | Time for 60 s | Download | Leak between parts | Licence of the weights |
|---|---|---|---|---|---|
| Demucs htdemucs (the app's 4 parts) | drums, bass, vocals, other | 73 s | 84 MB | 0.05–0.10 | MIT |
| Demucs htdemucs_6s (the app's 6 parts) | + guitar, piano | 59 s | 55 MB | 0.05–0.10 | MIT |
| Demucs htdemucs_ft | drums, bass, vocals, other | 294 s | 320 MB | 0.04–0.09 | MIT |
| Mel-Band RoFormer vocals (Kim) | vocals, rest | 332 s | 913 MB | 0.02–0.06 | GPL-3.0 (model page tag) |
| BS-RoFormer SW (jarredou) | drums, bass, vocals, guitar, piano, other | 690 s | 699 MB | 0.02 | unclear, possibly CC BY-NC-SA |
| MDX23C DrumSep (aufr33, jarredou), on the drums part | kick, snare, toms, hi-hat, ride, crash | 495 s (250 s at the lighter setting the app uses) | 438 MB | 0.06–0.14 | not stated |

The models other than Demucs were run with
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) (MIT).

**Leak between parts** is how alike the parts' waveforms are, averaged over every pair: 0 means
fully separate. Lower is cleaner. It is a rough guide, not a replacement for listening.

Other checks:
- **Do the parts add back up to the song?** For htdemucs and htdemucs_6s the leftover is
  about 1 % of the song (-19 to -32 dB). htdemucs_ft leaves up to 15 % out (-8 to -20 dB),
  because each of its four sub-models makes only its own part.
- **Does each part sound like its instrument?** The app's instrument detector was run on each
  part. On "CUTE DEPRESSED" the 6-part split's guitar part scored 0.90 for guitar, although the
  whole song scored only 0.04: loud drums hid it. That is why Auto now listens to Other too.
- On the opera clip, which has no drums, the drum splitter only splits leakage, so its result
  there means nothing.

## What went into the app

- **Split drums** (MDX23C DrumSep): a new Split button on the Drums part. It is the only model
  that splits a part into more pieces than the app could before. It runs at the lighter of its
  settings, which is twice as fast; kick and snare come out almost the same as at the careful
  setting (-31 and -21 dB apart). About 4 minutes of work per minute of drums.
- **Auto looks inside Other**: after a 4-part split, if Other clearly holds guitar or piano, Auto
  goes on to the 6-part split. Guitar and piano parts are kept only when the detector hears that
  instrument in the part itself.

## What did not

- **BS-RoFormer SW** is the cleanest 6-part split, but at 11.5 minutes per minute of music, a
  song would take about 40 minutes, and its licence is unclear. Tested on one clip only.
- **htdemucs_ft** is four times slower than htdemucs, and its parts don't add back up to the song.
- **Mel-Band RoFormer vocals** gives cleaner vocals than Demucs on two of the three songs,
  but takes 5.5 times the song's length and gives only vocals and the rest. It could be added
  later as a slow "best vocals" choice.
- No open model that works offline splits synth, strings, brass or woodwind on their own.
