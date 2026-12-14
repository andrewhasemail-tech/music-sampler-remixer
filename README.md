# Music Sampler & Remixer

A Windows desktop app that splits a song into drums, bass, vocals and other,
lets you change each part, and exports the result. It works offline once set up.

## Use it

Double-click **Music Sampler Remixer** on the desktop, or `run.bat` in this folder.

1. Open a song or video, or drop one on the window.
2. Click **Separate**. On a laptop without an NVIDIA card this takes a bit over
   twice the song's length. The result is saved in `cache`, so it happens once per song.
3. Click a stem to change its gain, pitch, tempo, EQ, reverb, trim or loop.
   Use M to mute and S to solo. Space plays and pauses.
4. Use the **Export** button on each track to choose what gets exported.
   **Match playback** sets them to what you can hear. Mute and solo only affect playback.
   Opening a song always starts with every control at its default.
5. Click **Export** at the top to save the chosen parts as one mix or as separate
   files, in MP3, WAV, FLAC, OGG, M4A, Opus, AIFF or WMA.

## Set it up on another PC

Needs Python 3.11 and FFmpeg.

    py -3.11 -m venv .venv
    .venv\Scripts\pip install torch==2.15.0 torchaudio==2.11.1 --index-url https://download.pytorch.org/whl/cpu
    .venv\Scripts\pip install -r requirements.txt

The first split downloads the Demucs model (84 MB). After that no internet is needed.

## Code

- `app/engine`: decoding and encoding, separation, effects, mixing
- `app/ui`: the window
- `assets`: the icon, and the script that draws it
- `tests`: `test_pipeline.py` checks the engine, `test_window.py` drives the window

If something goes wrong, look in `logs/app.log`.

## Licences to know about

Pedalboard is GPLv3, so distributing the app to others means following the GPL or
replacing that library.
