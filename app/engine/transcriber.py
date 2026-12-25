"""Turning speech into text accurately, on this computer: Cohere Transcribe 2 (Apache 2.0) in a
llama.cpp server that only this app can use. It takes 2.3 GB of memory, so it's started when
someone talks and stopped once it hasn't been needed for a while."""

import io
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.request

import numpy as np

from app.engine.io import NO_WINDOW
from app.engine.separation import PROJECT

FOLDER = PROJECT / "models" / "cohere-transcribe-2.0"
SERVER = FOLDER / "llama" / "llama-server.exe"
MODEL = FOLDER / "cohere-transcribe-2.0-Q8_0.gguf"
EARS = FOLDER / "mmproj-cohere-transcribe-2.0-Q8_0.gguf"
RATE = 16000
IDLE = 600.0            # seconds without speech after which the memory is given back
STARTING = 90.0         # seconds it may take to start

_local = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # never through a proxy


def installed():
    return all(path.exists() for path in (SERVER, MODEL, EARS))


class Transcriber:
    def __init__(self):
        self._lock = threading.Lock()
        self._process = self._job = self._timer = None
        self._address = self._key = ""

    def start(self):
        """Start loading. Returns at once."""
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                with socket.socket() as free:
                    free.bind(("127.0.0.1", 0))
                    port = free.getsockname()[1]
                self._key = secrets.token_urlsafe(24)
                self._address = f"http://127.0.0.1:{port}"
                self._process = subprocess.Popen(
                    [str(SERVER), "-m", str(MODEL), "--mmproj", str(EARS), "--host", "127.0.0.1",
                     "--port", str(port), "-t", str(min(8, max(2, (os.cpu_count() or 4) // 2))),
                     "-c", "2048", "-np", "1", "--no-webui"],
                    env={**os.environ, "LLAMA_API_KEY": self._key}, cwd=str(FOLDER),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW)
                self._job = _end_with_this_app(self._process)
            self._wait_for_idle()

    def _wait_for_idle(self):
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE, self.stop)
        self._timer.daemon = True
        self._timer.start()

    def stop(self):
        with self._lock:
            process, self._process, self._job = self._process, None, None
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(10)

    def _ready(self):
        until = time.monotonic() + STARTING
        while time.monotonic() < until:
            process = self._process
            if process is None or process.poll() is not None:
                raise OSError("the speech program stopped")
            try:
                with _local.open(self._address + "/health", timeout=2) as answer:
                    if answer.status == 200:
                        return
            except OSError:
                pass            # 503 while it loads
            time.sleep(0.15)
        raise OSError("the speech program didn't start in time")

    def text(self, audio):
        """What is said in 16 kHz mono audio. Raises OSError if the program fails."""
        import soundfile
        self.start()
        self._ready()
        sound = io.BytesIO()
        soundfile.write(sound, np.asarray(audio, dtype=np.float32), RATE, format="WAV", subtype="PCM_16")
        line = secrets.token_hex(16)
        body = b"".join([
            *(f'--{line}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
              for name, value in (("model", "transcribe"), ("language", "en"))),
            f'--{line}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n".encode(), sound.getvalue(), f"\r\n--{line}--\r\n".encode()])
        request = urllib.request.Request(
            self._address + "/v1/audio/transcriptions", body,
            {"Content-Type": f"multipart/form-data; boundary={line}", "Authorization": f"Bearer {self._key}"})
        try:
            with _local.open(request, timeout=30 + 3 * len(audio) / RATE) as answer:
                return str(json.load(answer)["text"]).strip()
        except (ValueError, KeyError, TypeError) as error:
            raise OSError(f"the speech program gave no text ({error})") from None


def _end_with_this_app(process):
    """Windows ends the program with this app, even if the app crashes, while this is kept."""
    try:
        import win32job
        job = win32job.CreateJobObject(None, "")
        kind = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, kind)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, limits)
        win32job.AssignProcessToJobObject(job, int(process._handle))
        return job
    except Exception:
        return None             # `stop` still ends it when the app closes normally


transcriber = Transcriber()
