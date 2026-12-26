# Music Sampler & Remixer

A Windows desktop app that splits a song into drums, bass, vocals and other (and guitar and
piano when it hears them),
lets you change each part, and exports the result. Everything works offline
once set up, except the assistant when it runs on Claude or OpenRouter.

## Use it

Double-click **Music Sampler Remixer** on the desktop, or `run.bat` in this folder.

![The Mixer](docs/screenshot-v4.png)

**Update** (top right) looks for a newer version on GitHub and tells you what changed. If you
choose **Update and restart**, the app closes, installs it and opens again. Mixes, exports,
settings and downloaded models are kept. If the new version doesn't start, the old one is put back.
It never replaces a file with changes that weren't published; it says which ones instead.
This needs [Git](https://git-scm.com), signed in to GitHub. The published version is the `main` branch.

**Stem Lab: take a song apart**

1. Open a song or video, or drop one on the window.
2. Choose how many parts next to **Separate**, then click it. **Auto** listens to the song
   first (about 10 seconds), lists the instruments it heard, and adds **Guitar** and **Piano**
   parts only if they play. If a guitar or piano turns up in Other after a 4-part split, Auto
   goes on to 6 parts. **4 parts** and **6 parts** always give that many. The Other part is
   named after what is probably in it, such as "Other (synth, strings)". Splitting takes about
   as long as the song, or a bit more. Each result is saved in `cache`, and switching from
   6 parts to 4 reuses it. The Piano part is the least clean: expect some other sounds in it.
3. **Split** on the Drums part splits it into kick, snare, toms, hi-hat, ride and crash (about
   4 times the song's length; nearly silent ones stay in Other).
4. Click a stem to change its gain, pitch, tempo, EQ, reverb, trim or loop.
   Use M to mute and S to solo. Opening a song always starts with every control at its default.
5. Press **Send to Mixer** on the parts you want. They arrive as they sound now. The small arrow
   puts a part on an existing track. **Export to files** saves parts without the Mixer.

**Mixer: build the mix**

1. Drag a clip to move it, or its edges to trim it. Parts can come from different songs.
2. Click a track to change its effects on the right. Set its volume and pan on the left.
3. Press **Fade** to fade the selected clip, or the whole mix, in or out. Type when the fade starts
   and ends, or drag the round handles at a clip's top corners.
4. The bar at the bottom is the master. **Effects** shows its EQ, compressor, reverb and limiter.
5. **Export mix** saves everything as you hear it, in MP3, WAV, FLAC, OGG, M4A, Opus, AIFF or WMA.

| Key | Does |
| --- | --- |
| Space | Play or pause |
| S | Split the selected clip at the playhead |
| L | Loop the selected clip |
| F | Show the fade times |
| Ctrl+D, Delete | Duplicate or delete the selected clip |
| Ctrl+Z, Ctrl+Y | Undo, redo |
| Ctrl+S, Ctrl+O | Save or open a mix |
| Ctrl+wheel, Shift+wheel | Zoom, scroll along |

To loop a section, drag along the strip above the times, drag its yellow edges, or type the times
beside **Loop**. Double-click the strip to clear it. In the Stem Lab, drag across a waveform instead.
**Snap** lines clips and loops up with the beat.

The mix is saved by itself as you work and is there again next time. Mixes are small `.msrproj`
files; their sounds are in `projects/clips`, about 75 MB for each full-length part. Deleting
that folder breaks saved mixes.

## Analyze

**Analyze** (in the Stem Lab and the Mixer) listens to the song or the mix and shows, on the right:
the tempo and time signature, the key, the chords as a strip, the loudness (LUFS, the measure
streaming services use, with -14 marked), the tone in 7 bands with the usual level for a mix
marked, the stereo width, and the sections (verse- and chorus-like parts). Results are kept, so
asking again is instant. The assistant can do the same for one part, one Mixer track or a stretch
of time, compare two parts for frequencies that clash, and write down a melody.

How accurate it is, measured on made-up music with known answers and on real songs:
[docs/analysis-accuracy.md](docs/analysis-accuracy.md).

## The synth

The **Synth** tab is a synthesizer for making your own parts.

![The Synth tab](docs/screenshot-synth.png)

- **Play it** with the computer keyboard: A S D F G H J K are the white keys and W E T Y U the
  black ones, from C. **Z** and **X** move down and up an octave. You can also click the piano at
  the bottom, or plug in a MIDI keyboard before opening the tab.
- **Choose a sound** from the **Sound** list (15 of them: basses, pads, leads, keys, organs, bells…) and
  change it with the sliders on the right: three oscillators, the filter and its envelope, the
  volume envelope, the wobble (LFO) and the effects.
- **Record**: press **● Record**, wait for the 4 counting clicks, and play. It goes round the
  part (4 bars to start with) so you can add more each time. Press **Space** or **Stop** to end.
  The tempo comes from the Mixer when the part is empty.
- **Edit** in the piano roll: click to add a note, drag it to move, drag its right end to make it
  longer, right-click to delete. **Quantize** lines the notes up with the grid; **Undo** takes back
  the last change.
- **Send to Mixer** turns the part into sound with the current synth sound, on a new Mixer track
  (▾ picks a track). The notes stay in the Synth tab, so you can change the sound and send it again.
- **Hum it**: press **● Hum it**, then hum a tune, sing a riff ("da da dum") or beatbox ("boom ts
  kah ts"), and go quiet. It plays back as the instrument in **Play it with**, on a loop. Choose
  another instrument to hear the same hum with that. When the Mixer already has a beat, it counts
  you in and keeps to it; **With the mix** plays the mix meanwhile (use headphones). Separate
  notes ("da da da") are heard better than one long slide. If the timing is off, choose
  **Count me in**. The sound of your voice isn't saved or sent anywhere.

  ![Humming a riff](docs/screenshot-hum.png)
- **MIDI…** saves the notes as a `.mid` file for other music software, or opens one.
- **Instrument** (the first button): the synth, or an instrument sorted by type: piano, brass (trumpet,
  trombone, French horn, tuba…), saxophone, woodwind, strings, guitar, bass or drums, each with its versions,
  such as clean or muted. **Play it with**, beside **Hum it**, has the same types.
- **Copy a part…** listens to one part of the split song (bass, vocals, guitar, drums…), writes
  its notes on the song's beat, picks a sound close to it, and puts the copy on a Mixer track
  lined up under the original. **A/B** switches between hearing the original and the copy. The
  copy is a starting point: the notes are often close, the sound only roughly so (see
  [docs/analysis-accuracy.md](docs/analysis-accuracy.md)).

The assistant can choose sounds, write a bassline, chords, an arpeggio or a melody in a key, and
send it to the Mixer. It can also copy a part of the song and change the copy: move it up or down
in the key, change key, make it half-time or double-time, simplify or loosen it, fit it to new
chords, or change single notes. The synth's part and sound are kept in `projects/synth.json`.

## The assistant

Type in the Assistant panel to get ideas, or to have it change and export things for you.
Click the model's name at the top of the panel to choose what runs it:

| Choice | Cost | Internet | Tested on this app |
| --- | --- | --- | --- |
| **Claude** (Sonnet at first, or Opus, Haiku or Fable), through [Claude Code](https://code.claude.com) signed in with a Claude plan | In your plan | Needed | Yes |
| **Ollama** on this computer | Free | Not needed | Only with a stand-in, not a real model |
| **LM Studio** on this computer (load the model with a context length of 16384) | Free | Not needed | Only with a stand-in, not a real model |
| **OpenRouter**: Gemini, GPT, Grok and others | Paid per question | Needed | Only with a stand-in, not a real account |

Every choice gets the same instructions and the same tools. The app never changes to another model
by itself: if the chosen one fails, it says so. Changing between two rows of the table starts a new
conversation.

Paid models are off until you turn them on and set a monthly limit. A request is only sent if the
most it could cost fits in what is left. The choice, the limit, the spending and any OpenRouter key
(as plain text) are in `.app-agents/music-remixer.json` in your user folder, so don't share that file.

With Claude or OpenRouter, your messages, the names of songs and tracks, and the control settings
are sent over the internet. The audio is not. With Ollama or LM Studio nothing leaves the computer.
Without a graphics card, expect local answers to be slow.

Things to ask it: "analyze my song, is the mix muddy?", "what key and chords is this in?",
"compare the kick and the bass", "copy the bassline and play it with a different sound",
"move the copy up two steps in the key", "make the drums half-time".

It can also build a track from a sentence, such as "make a funky disco groove with organ chords
and a bassline": each instrument gets its own Mixer track, and the mix loops. Say "let me hum a
riff for the guitar" and it listens.

### Talking to the assistant

Press **Talk** (or F2), say what you want, and go quiet. You can hum in the middle: "play this on a
distorted guitar: da da dum". Your speech is turned into text on this computer; only the text is
sent to the assistant's model. **Speak** reads replies out loud with the voice in Windows.

Two speech models do this, both for English, and both are set up once:

- NVIDIA's Parakeet TDT 0.6B v2 (482 MB, CC BY 4.0) finds which parts are words and which are hums.
- Cohere Transcribe 2 (2.3 GB, Apache 2.0) writes down the words. It uses 2.3 GB of memory while you
  talk, and gives it back after 10 minutes without talking. Without it, Talk still works with
  Parakeet's words, about 3 seconds sooner but with more mistakes when it's noisy.

    curl.exe -L -o models\parakeet.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2
    tar -xf models\parakeet.tar.bz2 -C models
    mkdir models\cohere-transcribe-2.0\llama
    cd models\cohere-transcribe-2.0
    curl.exe -LO https://huggingface.co/ggml-org/cohere-transcribe-2.0-GGUF/resolve/main/cohere-transcribe-2.0-Q8_0.gguf
    curl.exe -LO https://huggingface.co/ggml-org/cohere-transcribe-2.0-GGUF/resolve/main/mmproj-cohere-transcribe-2.0-Q8_0.gguf
    curl.exe -L -o llama.zip https://github.com/ggml-org/llama.cpp/releases/download/b13710/llama-b13710-bin-win-cpu-x64.zip
    tar -xf llama.zip -C llama

[docs/speech-eval.md](docs/speech-eval.md) compares the speech models that were tried.

The assistant can only use the app's own controls (see `app/assistant/mcp_server.py`). It has no
access to your files or to commands, and its exports never replace existing files.

## Set it up on another PC

Needs Python 3.11 and FFmpeg.

    py -3.11 -m venv .venv
    .venv\Scripts\pip install torch==2.15.0 torchaudio==2.11.1 --index-url https://download.pytorch.org/whl/cpu
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\pip install basic-pitch==0.4.0 --no-deps

The first split downloads the Demucs models (84 MB for 4 parts, 55 MB for 6). Hearing which
instruments play needs PANNs CNN14 (Kong et al., 330 MB, CC BY 4.0) in `models`:

    curl.exe -L -o "models\Cnn14_mAP=0.431.pth" "https://zenodo.org/records/3987831/files/Cnn14_mAP=0.431.pth?download=1"

Without it, Auto uses 6 parts and drops a guitar or piano part that comes out nearly silent.
**Split** on the drums downloads MDX23C DrumSep (438 MB) the first time.
[docs/model-eval.md](docs/model-eval.md) compares the models that were tried.
After that no internet is needed.

## Code

- `app/engine`: decoding and encoding, separation, effects, mixing, mixer projects, the synth
  (`synth.py` makes the sound, `recorded.py` plays piano, brass, sax, woodwinds and strings from the recordings in the pretty-midi
  package's TimGM6mb sound bank, GPL-2, `synth_player.py` plays live and records)
- `app/ui`: the window
- `app/updater.py`: finding and installing new versions (its log is `logs/update.log`)
- `app/assistant`: the choice of model (`models.py`), running Claude (`claude.py`) or another model
  (`open_model.py`), and the tools they can use
- `assets`: the icon, and the script that draws it
- `tests`: `test_pipeline.py` and `test_mixer.py` check the engine, `test_parts.py` checks
  4 and 6 parts and hearing instruments, `test_window.py` and
  `test_mixer_window.py` drive the two views, `test_synth.py` checks the synth (pitch, envelopes,
  recording, MIDI files and its tab), `test_assistant.py` checks the assistant's tools (add `--live` to also ask Claude),
  `test_models.py` checks choosing a model, with stand-ins for Ollama, LM Studio and OpenRouter,
  `test_humming.py` checks humming, guitars and talking with made-up voices, `test_instruments.py` the real instruments,
  `test_updater.py` and `test_update_button.py` check updating, with a made-up GitHub,
  `test_analysis.py` checks analysis, copying parts and changing them.
  `measure_accuracy.py <songs>` measures accuracy (for songs, split them first).

If something goes wrong, look in `logs/app.log`.

## Licences to know about

Pedalboard is GPLv3, so distributing the app to others means following the GPL or
replacing that library.

The synth is written for this app (no outside synth code). It uses numba (BSD) to run fast enough
to play live, mido (MIT) and python-rtmidi (MIT) for MIDI files and keyboards.

Copying parts uses Spotify's basic-pitch (Apache-2.0) and its ONNX model to hear notes, pretty-midi
(MIT), mir_eval (MIT) to score copies, and librosa's pYIN (ISC) for single-note parts.
