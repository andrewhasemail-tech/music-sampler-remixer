"""Checks choosing the assistant's model. Run: .venv\\Scripts\\python tests\\test_models.py

Stand-ins on this computer play Ollama, LM Studio and OpenRouter, so nothing is sent or spent.
The app, its tools and the process that runs the model are real.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
work = Path(tempfile.mkdtemp(prefix="remixer-models-"))
os.environ["REMIXER_PROJECTS"] = str(work / "projects")
os.environ["REMIXER_ASSISTANT_SETTINGS"] = str(work / "settings" / "assistant.json")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from app.assistant import models
from app.ui.assistant_panel import ACTIVITY
from app.ui.main_window import MainWindow
from app.ui.model_dialog import ModelDialog

calls = []       # (path, body, key) of every request
answers = []     # what the model says next: text, or a (tool, arguments) pair
problem = []     # makes the next model request fail with this status
PRICE = {"prompt": "0.000001", "completion": "0.000002"}


class StandIn(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, answer, status=200):
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        calls.append((self.path, None, self.headers.get("Authorization")))
        self.reply({
            "/api/tags": {"models": [
                {"name": "tiny:2b", "size": 2.7e9, "capabilities": ["completion", "tools"]},
                {"name": "notools:1b", "size": 1e9, "capabilities": ["completion"]},
                {"name": "huge:cloud", "size": 0}, {"name": "far", "remote_host": "https://ollama.com"}]},
            "/api/v1/models": {"models": [
                {"type": "llm", "key": "local/one", "display_name": "Local One", "size_bytes": 3e9,
                 "loaded_instances": [{"config": {"context_length": 32768}}]},
                {"type": "llm", "key": "local/small", "display_name": "Small room",
                 "loaded_instances": [{"config": {"context_length": 4096}}]},
                {"type": "embedding", "key": "embed"}]},
            "/v1/models": {"data": [
                {"id": "g/x", "name": "X", "pricing": PRICE, "supported_parameters": ["tools"]},
                {"id": "g/plain", "name": "No tools", "pricing": PRICE, "supported_parameters": []},
                {"id": "auto", "pricing": {"prompt": "-1", "completion": "-1"},
                 "supported_parameters": ["tools"]}]},
        }[self.path])

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        calls.append((self.path, body, self.headers.get("Authorization")))
        if self.path == "/api/show":
            return self.reply({"capabilities": ["completion", "tools", "thinking"],
                               "model_info": {"x.context_length": 262144}})
        if problem:
            return self.reply({"error": {"message": "boom"}}, problem.pop())
        answer = answers.pop(0)
        if answer == "slow":
            time.sleep(20)
            return None
        if self.path == "/api/chat":
            message = ({"content": answer} if isinstance(answer, str) else {"content": "", "tool_calls": [
                {"type": "function", "function": {"name": answer[0], "arguments": answer[1]}}]})
            lines = [{"message": message, "done": False}, {"message": {"content": ""}, "done": True,
                                                           "done_reason": "stop"}]
            return self.reply(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
        message = ({"content": answer} if isinstance(answer, str) else {"content": None, "tool_calls": [
            {"id": "77", "type": "function",
             "function": {"name": answer[0], "arguments": json.dumps(answer[1])}}]})
        return self.reply({"choices": [{"message": message, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0123}})


def refused(action, words):
    try:
        action()
    except models.ModelError as error:
        assert words in str(error), error
    else:
        raise AssertionError(f"not refused: {words}")


def main():
    def crash(*error):
        sys.__excepthook__(*error)
        os._exit(1)

    sys.excepthook = crash
    app = QApplication([])

    def wait(condition, timeout=60):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    # ---- the rules, before anything runs ----
    assert models.choice() == models.DEFAULT
    refused(lambda: models.choose("openrouter", "g/x"), "costs money")
    refused(lambda: models.choose("claude-plan", "--bare"), "Pick")
    refused(lambda: models.set_paid(True, 0), "between")
    refused(lambda: models.set_key("köy"), "characters")
    models._file().parent.mkdir(exist_ok=True)
    models._file().write_text("{", encoding="utf-8")
    refused(models.spent, "damaged")
    models._file().unlink()
    os.environ["REMIXER_TEST_SERVERS"] = '{"openrouter": "https://evil.example"}'
    assert models.address("openrouter") == "https://openrouter.ai/api"
    print("PASS  paid stays off, a model can't be a flag, damaged settings don't forget spending")

    server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{server.server_port}"
    os.environ["REMIXER_TEST_SERVERS"] = json.dumps(dict.fromkeys(("ollama", "lmstudio", "openrouter"), here))

    window = MainWindow()
    panel = window.assistant
    panel.account.refresh = lambda: None  # Claude itself is checked in test_assistant.py
    assert panel._model.text() == "Claude Sonnet ▾"

    def shown():
        return [panel._list.itemAt(i).widget().text() for i in range(panel._list.count() - 1)]

    def ask(text, *replies):
        answers[:] = replies
        calls.clear()
        assert panel.ask(text), panel._state
        assert not panel._model.isEnabled()
        wait(lambda: not panel.conversation.busy)
        return [body for path, body, _key in calls if body and path != "/api/show"]

    def pick(connection, model):
        dialog = ModelDialog(panel)
        dialog._where.setCurrentIndex(dialog._where.findData(connection))
        wait(lambda: dialog._ready)
        names = [dialog._what.itemText(i) for i in range(dialog._what.count())]
        dialog._what.setCurrentIndex(dialog._what.findData(model))
        dialog._use.click()
        assert dialog.result() == dialog.DialogCode.Accepted, dialog._problem.text()
        panel.use_model(models.choice())
        wait(lambda: panel._state != "checking")
        return names

    # ---- each choice uses the same tools, for real ----
    for connection, model, path in (("ollama", "tiny:2b", "/api/chat"),
                                    ("lmstudio", "local/one", "/v1/chat/completions")):
        names = pick(connection, model)
        assert panel._state == "ready" and model in panel._model.text()
        assert names == {"ollama": ["tiny:2b (2.7 GB)"],
                         "lmstudio": ["Local One (3.0 GB)", "Small room"]}[connection], names
        window.mixer.new()
        sent = ask("make it quieter — ünïcode", ("get_mixer", {}),
                   ("set_master", {"volume_percent": "70", "reverb_percent": None}),
                   ("set_master", {"volume_percent": 900}), ("no_such_tool", {}), "Done, **70%**.")
        assert window.mixer.project.master.volume == 0.7
        assert panel._reply_text.strip() == "Done, **70%**."
        assert all(path == called for called, body, _ in calls if body and called != "/api/show")
        assert len(sent) == 5 and all(len(body["tools"]) == len(ACTIVITY) for body in sent)
        assert sent[0]["messages"][-1] == {"role": "user", "content": "make it quieter — ünïcode"}
        results = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
        assert "tracks" in results[0] and all("rror" in r or "nknown" in r for r in results[2:]), results
        if connection == "ollama":
            assert sent[0]["think"] is False and sent[0]["options"]["num_ctx"] == 16384
            assert not any("anyOf" in json.dumps(tool) for tool in sent[0]["tools"])
        sent = ask("and now?", "Still 70%.")
        assert [m["content"] for m in sent[0]["messages"] if m["role"] == "user"] == [
            "make it quieter — ünïcode", "and now?"]
        print(f"PASS  {connection}: lists its models, changes the app, corrects itself, remembers")

    pick("lmstudio", "local/small")
    assert not ask("hi") and "4096" in shown()[-1]
    print("PASS  lmstudio: a model loaded with too little room is explained")

    # ---- stopping and failing ----
    pick("ollama", "tiny:2b")
    assert "hasn't seen" in shown()[-1]
    answers[:] = ["slow"]
    panel.ask("slow")
    wait(lambda: not answers)
    started = time.time()
    panel._on_stop()
    assert not panel.conversation.busy and time.time() - started < 5
    problem.append(500)
    assert len(ask("fail")) == 1 and "boom" in shown()[-1]
    wait(lambda: panel._state == "ready")

    os.environ["REMIXER_TEST_SERVERS"] = '{"ollama": "http://127.0.0.1:9"}'  # nothing answers there
    calls.clear()
    panel.ask("anyone?")
    wait(lambda: not panel.conversation.busy)
    assert "Ollama isn't running" in shown()[-1]
    assert not any(body for _path, body, _key in calls)  # no other model was asked
    wait(lambda: panel._state == "unavailable")
    assert "Ollama isn't running" in panel._notice.text() and not panel.ask("again")
    assert models.choice()["connection"] == "ollama"
    os.environ["REMIXER_TEST_SERVERS"] = json.dumps(dict.fromkeys(("ollama", "lmstudio", "openrouter"), here))
    panel._on_fix()
    wait(lambda: panel._state == "ready")
    print("PASS  stop works, and a failure is shown without using another model")

    # ---- paid ----
    dialog = ModelDialog(panel)
    dialog._where.setCurrentIndex(dialog._where.findData("openrouter"))
    wait(lambda: "keys" in dialog._problem.text())
    assert not dialog._use.isEnabled() and "off" in dialog._spent.text()
    dialog._key.setText("sk-secret")
    dialog._change(lambda: models.set_key("sk-secret"))
    wait(lambda: dialog._ready)
    assert dialog._what.count() == 1 and not dialog._use.isEnabled()
    dialog._limit.setValue(0.01)
    dialog._turn_on.click()
    wait(lambda: dialog._ready)
    assert dialog._use.isEnabled()
    dialog.reject()

    pick("openrouter", "g/x")
    assert not ask("hello") and "Not sent" in shown()[-1] and models.spent() == 0
    models.set_paid(True, 5)
    wait(lambda: panel._state == "ready")
    sent = ask("quieter", ("set_master", {"volume_percent": 60}), "Done.")
    assert window.mixer.project.master.volume == 0.6 and len(sent) == 2
    assert abs(models.spent() - 0.0246) < 1e-9, models.spent()
    assert sent[0]["provider"]["require_parameters"] and all(
        key == "Bearer sk-secret" for path, _body, key in calls if path.startswith("/v1"))
    problem.append(500)
    ask("fail")
    assert models.spent() > 0.0246 + 0.016  # may still be billed, so it stays counted
    wait(lambda: panel._state == "ready")
    logs = (ROOT / "logs" / "app.log")
    assert not logs.exists() or "sk-secret" not in logs.read_text(encoding="utf-8", errors="replace")
    models.set_paid(False)
    assert not ask("again") and "turned off" in shown()[-1]
    print("PASS  paid: off at first, stops at the limit before sending, counts every request")

    window.close()
    server.shutdown()
    shutil.rmtree(work)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
