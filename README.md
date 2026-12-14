# Music Sampler & Remixer

A Windows desktop app that splits a song into drums, bass, vocals and other,
lets you change each part, and exports the result. Everything except the
assistant works offline once set up.

## Use it

Double-click **Music Sampler Remixer** on the desktop, or `run.bat` in this folder.

![The Mixer](docs/screenshot-v4.png)

**Stem Lab: take a song apart**

1. Open a song or video, or drop one on the window.
2. Click **Separate**. On a laptop without an NVIDIA card this takes a bit over
   twice the song's length. The result is saved in `cache`, so it happens once per song.
3. Click a stem to change its gain, pitch, tempo, EQ, reverb, trim or loop.
   Use M to mute and S to solo. Opening a song always starts with every control at its default.
4. Press **Send to Mixer** on the parts you want. They arrive as they sound now. The small arrow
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

## The assistant

Type in the Assistant panel to get ideas, or to have it change and export things for you. It
needs the internet and [Claude Code](https://code.claude.com), signed in with a Claude account.
Your messages, the names of songs and tracks, and the control settings are sent to Claude. The audio is not.

The assistant can only use the app's own controls (see `app/assistant/mcp_server.py`). It has no
access to your files or to commands, and its exports never replace existing files.

## Set it up on another PC

Needs Python 3.11 and FFmpeg.

    py -3.11 -m venv .venv
    .venv\Scripts\pip install torch==2.15.0 torchaudio==2.11.1 --index-url https://download.pytorch.org/whl/cpu
    .venv\Scripts\pip install -r requirements.txt

The first split downloads the Demucs model (84 MB). After that no internet is needed.

## Code

- `app/engine`: decoding and encoding, separation, effects, mixing, mixer projects
- `app/ui`: the window
- `app/assistant`: running Claude, and the tools it can use
- `assets`: the icon, and the script that draws it
- `tests`: `test_pipeline.py` and `test_mixer.py` check the engine, `test_window.py` and
  `test_mixer_window.py` drive the two views, `test_assistant.py` checks the assistant's tools (add `--live` to also ask Claude)

If something goes wrong, look in `logs/app.log`.

## Licences to know about

Pedalboard is GPLv3, so distributing the app to others means following the GPL or
replacing that library.
