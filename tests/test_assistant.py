"""Checks the assistant. Run: .venv\\Scripts\\python tests\\test_assistant.py [--live]

Without --live, tools are called through the real MCP server but without Claude,
and a stand-in program plays Claude's part in the chat. With --live, it also asks
Claude for a change, which needs Claude Code signed in and uses your plan.
"""

import asyncio
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["REMIXER_PROJECTS"] = tempfile.mkdtemp(prefix="remixer-projects-")  # not the real ones
os.environ["REMIXER_ASSISTANT_SETTINGS"] = os.path.join(os.environ["REMIXER_PROJECTS"], "assistant.json")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from PySide6.QtWidgets import QApplication, QMessageBox

from app.assistant import claude
from app.engine import io, separation
from app.engine.effects import StemSettings
from app.ui.main_window import MainWindow
from test_pipeline import make_tune

# Acts like `claude -p`: replies to the message and reports how it was started.
FAKE_CLAUDE = '''
import json, os, sys, time
say = lambda **m: print(json.dumps(m), flush=True)
event = lambda **e: say(type="stream_event", event=e)
message = sys.stdin.buffer.read().decode("utf-8")  # whatever language Windows is set to
if message == "slow":
    time.sleep(60)
if message == "fail":
    say(type="result", is_error=True, result="Usage limit reached", session_id="x")
    sys.exit(1)
event(type="content_block_start", content_block={"type": "tool_use", "name": "mcp__remixer__get_state"})
event(type="content_block_start", content_block={"type": "text"})
for part in ("You said: ", message):
    event(type="content_block_delta", delta={"type": "text_delta", "text": part})
resumed = "--resume" in sys.argv
event(type="content_block_start", content_block={"type": "text"})
event(type="content_block_delta", delta={"type": "text_delta", "text": f"resumed={resumed}"})
say(type="result", is_error=False, result="", session_id="session-1")
'''


def main():
    def crash(*error):
        sys.__excepthook__(*error)
        os._exit(1)

    sys.excepthook = crash
    app = QApplication([])
    boxes = []
    QMessageBox.exec = lambda box: boxes.append(box.text())
    QMessageBox.warning = lambda _parent, _title, text: boxes.append(text)
    work = Path(tempfile.mkdtemp(prefix="remixer-assistant-"))
    made = []  # exports to clean up

    def wait(condition, timeout=180):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    window = MainWindow()
    panel = window.assistant
    bridge = panel.bridge

    def with_tools(calls):
        """Start the real MCP server and make calls, as Claude Code would."""
        outcome = {}
        server = StdioServerParameters(
            command=sys.executable, args=["-P", str(ROOT / "app/assistant/mcp_server.py")],
            env={**os.environ, "REMIXER_PORT": str(bridge.port), "REMIXER_TOKEN": bridge.token})

        async def run():
            async with Client(stdio_client(server)) as client:
                outcome["names"] = {tool.name for tool in (await client.list_tools()).tools}
                outcome["results"] = []
                for name, arguments in calls:
                    result = await client.call_tool(name, arguments)
                    text = result.content[0].text
                    outcome["results"].append(text if result.is_error else json.loads(text))

        def target():
            try:
                asyncio.run(run())
            except BaseException as error:
                outcome["failure"] = error

        thread = threading.Thread(target=target)
        thread.start()
        wait(lambda: not thread.is_alive())
        if "failure" in outcome:
            raise outcome["failure"]
        return outcome

    no_song = with_tools([("get_state", {}), ("set_volume", {"stem": "bass", "percent": 50}),
                          ("separate", {})])
    from app.ui.assistant_panel import ACTIVITY
    assert no_song["names"] == set(ACTIVITY)
    assert no_song["results"][0]["song"] is None
    assert all("error" in result for result in no_song["results"][1:])
    print("PASS  tools are offered, and say so when no song is open")

    song = work / "assistant test.wav"
    io.export(make_tune(8), song, "WAV", "Standard")
    separation.separate(song)
    window.open_song(song)
    wait(lambda: window.stems)

    results = with_tools([
        ("set_volume", {"stem": "drums", "percent": 50}),
        ("set_mute", {"stem": "other", "muted": True}),
        ("set_solo", {"stem": "bass", "solo": True}),
        ("set_effect", {"stem": "bass", "pitch_semitones": -2, "low_eq_db": 4, "reverb_percent": 20}),
        ("set_effect", {"stem": "bass", "tempo": 1.25}),
        ("set_effect", {"stem": "vocals", "trim_start_seconds": 1, "trim_end_seconds": 3, "loop": True}),
        ("set_export_selection", {"stems": ["bass", "drums"]}),
        ("playback", {"action": "seek", "seconds": 2}),
        ("get_state", {}),
    ])["results"]
    assert not any("error" in result for result in results), results
    state = results[-1]
    assert state["position_seconds"] == 2 and state["duration_seconds"] in (6.4, 8.0)
    stems = state["stems"]
    assert stems["drums"]["volume_percent"] == 50 and stems["other"]["muted"] and stems["bass"]["solo"]
    assert [name for name in stems if stems[name]["audible"]] == ["bass"]
    assert [name for name in stems if stems[name]["export"]] == ["drums", "bass"]
    assert window.settings["bass"] == StemSettings(pitch=-2, low_db=4, reverb=0.2, tempo=1.25)
    assert window.settings["drums"] == StemSettings(tempo=1.25)
    assert window.settings["vocals"] == StemSettings(trim_start=1, trim_end=3, loop=True, tempo=1.25)
    # The controls on screen have to match.
    assert window.rows["drums"]._volume.value() == 50 and window.rows["other"]._mute.isChecked()
    assert window.selected == "vocals" and window._effects._settings() == window.settings["vocals"]
    wait(lambda: window.rendered_with == window.settings and not window._rendering)
    assert window.player.length == round(len(window.stems["bass"]) / 1.25)
    print("PASS  tools change the app, the controls and the sound")

    before = dict(window.settings)
    results = with_tools([
        ("set_volume", {"stem": "drums", "percent": 900}),
        ("set_volume", {"stem": "piano", "percent": 50}),
        ("set_effect", {"stem": "bass", "pitch_semitones": 40}),
        ("set_effect", {"stem": "bass", "trim_start_seconds": 5, "trim_end_seconds": 2}),
        ("separate", {}),
        ("export", {"format": "WAV", "quality": "Small file"}),
    ])["results"]
    assert all("error" in result for result in results), results
    assert window.settings == before and window.channels["drums"].volume == 0.5
    print("PASS  impossible requests are refused and change nothing")

    results = with_tools([
        ("export", {"format": "MP3"}), ("export", {"format": "MP3"}),
        ("export", {"format": "FLAC", "separate_files": True}),
        ("reset_effects", {"stem": "bass"}),
    ])["results"]
    names = [[file["name"] for file in result["files"]] for result in results[:3]]
    made += [ROOT / "exports" / name for group in names for name in group]
    assert all(path.parent == ROOT / "exports" and path.exists() for path in made)
    assert len(set(made)) == 4 and len(names[2]) == 2 and not boxes
    assert abs(io.probe(made[0])["duration"] - 6.4) < 0.1
    assert window.settings["bass"] == StemSettings(tempo=1.25)
    print("PASS  exports are real, and never replace a file")

    # ---- the mixer ----
    mixer = window.mixer
    results = with_tools([
        ("get_mixer", {}), ("export_mix", {}), ("mixer_playback", {"action": "play"}),
        ("undo_mixer", {}), ("send_to_mixer", {"stems": ["drums", "bass"]}),
        ("set_track", {"track": "t2", "name": "Deep bass", "volume_percent": 80, "pan": -25}),
        ("set_track_effects", {"track": "t2", "pitch_semitones": -3, "reverb_percent": 10}),
        ("edit_clip", {"clip": "c1", "action": "move", "seconds": 2}),
        ("edit_clip", {"clip": "c1", "action": "split", "seconds": 4}),
        ("edit_clip", {"clip": "c1", "action": "duplicate"}),
        ("set_master", {"volume_percent": 90, "compressor_percent": 40, "limiter": False}),
        ("set_fade", {"which": "in", "start_seconds": 2, "end_seconds": 3, "clip": "c1"}),
        ("set_fade", {"which": "out", "start_seconds": 8, "end_seconds": 10, "curve": "linear"}),
        ("set_mixer_loop", {"on": True, "start_seconds": 1, "end_seconds": 5}),
        ("mixer_playback", {"action": "seek", "seconds": 3}),
        ("get_mixer", {}),
    ])["results"]
    assert results[0]["tracks"] == [] and all("error" in r for r in results[1:4]), results
    assert not any("error" in r for r in results[4:]), results
    mix = results[-1]
    drums, bass = mix["tracks"]
    assert bass["name"] == "Deep bass" and (bass["volume_percent"], bass["pan"]) == (80, -25)
    assert bass["effects"]["pitch"] == -3 and bass["effects"]["reverb"] == 0.1
    assert [clip["start_seconds"] for clip in drums["clips"]] == [2, 4, 8.4], drums
    assert mix["master"]["compressor"] == 0.4 and not mix["master"]["limiter"]
    assert mix["loop_seconds"] == [1, 5]
    assert mix["selected_track"] == mixer.selected_track and "selected_clip" in mix
    assert drums["clips"][0]["fade_in"] == {
        "start_seconds": 2, "end_seconds": 3, "curve": "smooth"}, drums
    assert mix["master"]["fade_out"]["start_seconds"] == 8 and not mix["master"]["fade_in"]
    assert mix["position_seconds"] == 3 and window.page == "mixer"
    assert window.mixer_view._headers["t2"].volume.value() == 80
    assert not window._master_panel._limiter.isChecked()
    project = mixer.project
    results = with_tools([
        ("set_track", {"track": "t9", "volume_percent": 50}),
        ("set_track", {"track": "t2", "pan": 300}),
        ("set_track_effects", {"track": "t2", "tempo": 9}),
        ("edit_clip", {"clip": "c1", "action": "split", "seconds": 60}),
        ("edit_clip", {"clip": "c1", "action": "move"}),
        ("set_master", {"volume_percent": 900}),
        ("set_fade", {"which": "in", "start_seconds": 0, "end_seconds": 90, "clip": "c1"}),
    ])["results"]
    assert all("error" in result for result in results) and mixer.project is project, results
    results = with_tools([
        ("export_mix", {"format": "WAV"}), ("export_mix", {"format": "WAV"}),
        ("delete_track", {"track": "t1"}), ("undo_mixer", {}), ("undo_mixer", {"action": "redo"}),
    ])["results"]
    assert not any("error" in result for result in results), results
    mixes = [ROOT / "exports" / result["files"][0]["name"] for result in results[:2]]
    made += mixes
    assert len(set(mixes)) == 2
    assert all(abs(io.probe(path)["duration"] - project.end) < 0.01 for path in mixes)
    assert len(results[3]["tracks"]) == 2 and len(results[4]["tracks"]) == 1 and not boxes
    print("PASS  mixer: send, edit, undo and export, refusing what's impossible")

    for line in (b'{"token": "wrong", "tool": "set_volume", "arguments": {"stem": "bass", "percent": 1}}\n',
                 b"GET / HTTP/1.1\r\n", b"[]\n"):
        stranger = socket.create_connection(("127.0.0.1", bridge.port))
        stranger.setblocking(False)
        stranger.sendall(line)
        answer = []

        def closed():
            try:
                answer.append(stranger.recv(1000))
                return True
            except BlockingIOError:
                return False
            except ConnectionError:
                return True

        wait(closed, 5)
        assert answer in ([], [b""]), answer
        stranger.close()
    assert window.channels["bass"].volume == 1.0
    print("PASS  other programs without the token are turned away")

    # ---- the chat, with a stand-in for Claude ----
    real_find, real_command = claude.find_claude, claude.Conversation.command
    (work / "fake.py").write_text(FAKE_CLAUDE, encoding="utf-8")
    command = real_command(panel.conversation)
    assert command[command.index("--tools") + 1] == "" and bridge.token not in " ".join(command)
    os.environ["ANTHROPIC_API_KEY"] = "must-not-be-passed-on"
    assert not [n for n in claude.clean_environment() if n.upper().startswith(("ANTHROPIC", "CLAUDE"))]
    del os.environ["ANTHROPIC_API_KEY"]

    claude.find_claude = lambda: None
    panel.account.shutdown()
    wait(lambda: panel.account._check is None)
    panel.account.refresh()
    assert panel._state == "missing" and not panel._notice.isHidden() and not panel.ask("hi")
    panel._set_state("signed_out")
    assert panel._fix.text() == "Sign in" and not panel._input.isEnabled()
    print("PASS  a missing install or login is explained")

    claude.find_claude = lambda: sys.executable
    claude.Conversation.command = lambda self: [str(work / "fake.py")] + real_command(self)
    panel.account.refresh = lambda: None
    panel._set_state("ready")
    panel._input.setText("make it wobble — ünïcode")
    panel._on_send()
    assert panel.conversation.busy and not panel._stop.isHidden() and not panel.ask("again")
    wait(lambda: not panel.conversation.busy)
    assert panel._reply_text == "You said: make it wobble — ünïcode\n\nresumed=False"
    panel.ask("and more")
    wait(lambda: not panel.conversation.busy)
    assert panel._reply_text.endswith("resumed=True")
    panel.ask("slow")
    started = time.time()
    panel._on_stop()
    assert not panel.conversation.busy and time.time() - started < 5
    panel.ask("fail")
    wait(lambda: not panel.conversation.busy)
    shown = [panel._list.itemAt(i).widget().text() for i in range(panel._list.count() - 1)]
    assert "Usage limit reached" in shown[-1]
    window.song = None
    window.open_song(song)
    wait(lambda: window.song)
    assert all(not chip.isHidden() for chip in panel._chips)
    panel.ask("new song")
    wait(lambda: not panel.conversation.busy)
    assert panel._reply_text.endswith("resumed=False")
    print("PASS  chat: reply, memory, stop, errors, fresh start for a new song")

    claude.find_claude, claude.Conversation.command = real_find, real_command
    if "--live" in sys.argv:
        panel.conversation.restart()
        panel.ask("turn the drums down to 50% and pitch the bass down 2 semitones")
        wait(lambda: not panel.conversation.busy)
        print("Claude:", panel._reply_text)
        assert window.channels["drums"].volume == 0.5 and window.settings["bass"].pitch == -2
        assert window.settings["drums"] == StemSettings() and window.channels["bass"].volume == 1.0
        panel.ask("now put back the last thing you changed on the bass")
        wait(lambda: not panel.conversation.busy)
        print("Claude:", panel._reply_text)
        assert window.settings["bass"].pitch == 0 and window.channels["drums"].volume == 0.5
        print("PASS  live: Claude changed the app and remembered the conversation")
        mixer.new()
        panel.ask("send the drums and bass to the mixer, pan the bass a little to the left and "
                  "make the drums start 2 seconds in")
        wait(lambda: not panel.conversation.busy)
        print("Claude:", panel._reply_text)
        drums, bass = mixer.project.tracks
        if bass.name.startswith("Drums"):
            drums, bass = bass, drums
        assert -0.6 < bass.pan < 0 and drums.pan == 0 and drums.clips[0].start == 2
        print("PASS  live: Claude worked in the mixer")

    window.close()
    for path in made:
        path.unlink()
    shutil.rmtree(work)
    shutil.rmtree(os.environ["REMIXER_PROJECTS"])
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
