"""Which model runs the assistant: the choices, whether each is ready, and the spending limit.

The rules here come from Andrew's shared model picker (agent-models.mjs):
- The app never changes to another model or service by itself. A failure is shown.
- Paid models are off until the user turns them on and sets a monthly limit, and a request is
  only sent if the most it could cost fits in what is left.

Only the standard library is used, because open_model.py also runs this outside the app.
"""

import json
import os
import re
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

CLAUDE, OLLAMA, LM_STUDIO, OPENROUTER = "claude-plan", "ollama", "lmstudio", "openrouter"
DEFAULT = {"connection": CLAUDE, "model": "sonnet"}
MAX_ANSWER_TOKENS = 8000  # includes any thinking the model does first
CONTEXT = 16384           # tokens for a local model to work with: more is slower and needs more memory

CONNECTIONS = {
    OLLAMA: {
        "label": "On this computer (Ollama)", "cost": "free", "offline": True,
        "note": "Free, and works without internet. Speed and quality depend on this computer and "
                "the model. The first answer is the slowest.",
        "help": "Ollama isn't running. Install it from ollama.com and start it, then download a "
                "model, for example with this in PowerShell:\n\nollama pull qwen3.5:2b"},
    LM_STUDIO: {
        "label": "On this computer (LM Studio)", "cost": "free", "offline": True,
        "note": "Free, and works without internet. Speed and quality depend on this computer and "
                "the model. The first answer is the slowest.",
        "help": "LM Studio isn't running. Install it from lmstudio.ai, download a model, and start "
                "its local server."},
    CLAUDE: {
        "label": "Claude (your Claude plan)", "cost": "in your plan", "offline": False,
        "note": "Uses your Claude plan's limits. It costs extra only if you turned on extra usage "
                "in your Claude settings.",
        "help": ""},
    OPENROUTER: {
        "label": "OpenRouter (Gemini, GPT, Grok…)", "cost": "costs money", "offline": False,
        "note": "Paid per question from credits you buy at OpenRouter. One question can take "
                "several requests, because the model looks at the app and then changes it.",
        "help": "Create a key at openrouter.ai/keys and paste it here."},
}

# These names always point to the newest model of each kind.
CLAUDE_MODELS = [{"id": name, "name": f"Claude {name.capitalize()} (newest)"}
                 for name in ("sonnet", "opus", "haiku", "fable")]


class ModelError(Exception):
    """Explains to the user why the chosen model can't be used."""


# ---- settings, kept outside the project because they can hold a key ----

def _file():
    chosen = os.environ.get("REMIXER_ASSISTANT_SETTINGS")
    return Path(chosen) if chosen else Path.home() / ".app-agents" / "music-remixer.json"


def load():
    try:
        settings = json.loads(_file().read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError
        return settings
    except FileNotFoundError:
        return {}
    except ValueError:
        # Starting again from nothing would forget what was already spent.
        raise ModelError(f"The assistant's settings file is damaged: {_file()}. "
                         "Fix or delete it.") from None


def save(**changes):
    settings = {**load(), **changes}
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def choice():
    saved = load().get("choice")
    return dict(saved) if saved and saved.get("connection") in CONNECTIONS else dict(DEFAULT)


def choose(connection, model):
    if connection not in CONNECTIONS or not re.fullmatch(r"[\w.:/@~+][\w.:/@~+-]{0,199}", model):
        raise ModelError("Pick a model.")
    if connection == OPENROUTER and not load().get("paid_on"):
        raise ModelError("This one costs money. Turn on paid models and set a monthly limit first.")
    save(choice={"connection": connection, "model": model})


def set_paid(on, monthly_limit=0.0):
    if on and not 0.01 <= monthly_limit <= 1000:
        raise ModelError("Set a monthly limit between $0.01 and $1,000.")
    save(paid_on=bool(on), monthly_limit=monthly_limit if on else 0)


def set_key(key):
    key = key.strip()
    if re.search(r"[^\x21-\x7e]", key):
        raise ModelError("That key has characters a key can't contain.")
    save(key=key)


def _month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def spent():
    return load().get("spent", {}).get(_month(), 0.0)


def add_spending(dollars):
    save(spent={**load().get("spent", {}), _month(): max(0.0, spent() + dollars)})


def hold(price, request_bytes):
    """Count the most a paid request could cost before sending it, or refuse. No text uses more
    than one token per byte."""
    settings = load()
    if not settings.get("paid_on"):
        raise ModelError("Paid models are turned off.")
    most = ((request_bytes + 500) * price["in"] + MAX_ANSWER_TOKENS * price["out"]) / 1e6
    left = max(0.0, settings.get("monthly_limit", 0) - spent())
    if most > left:
        raise ModelError(f"Not sent. This could cost up to ${most:.4f}, and ${left:.4f} is left "
                         "this month.")
    add_spending(most)
    return most


# ---- reaching the models ----

def address(connection):
    url = {OLLAMA: "http://127.0.0.1:11434", LM_STUDIO: "http://127.0.0.1:1234",
           OPENROUTER: "https://openrouter.ai/api"}[connection]
    # The tests use stand-ins, which can only be on this computer.
    stand_in = json.loads(os.environ.get("REMIXER_TEST_SERVERS", "{}")).get(connection)
    return stand_in if stand_in and urlsplit(stand_in).hostname == "127.0.0.1" else url


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_arguments):
        return None


def open_url(url, body=None, key=None, timeout=3.0):
    """Send a request and return the open response. Its problems become ModelErrors."""
    host = urlsplit(url)
    handlers = [_NoRedirects]
    if host.hostname == "127.0.0.1":
        handlers.append(urllib.request.ProxyHandler({}))  # Windows may have a proxy set
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(
        url, headers=headers, data=None if body is None else json.dumps(body).encode())
    try:
        return urllib.request.build_opener(*handlers).open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        text = error.read().decode("utf-8", "replace")
        try:
            said = json.loads(text)["error"]
            said = said["message"] if isinstance(said, dict) else said
        except (ValueError, KeyError, TypeError):
            said = text
        raise ModelError(f"{host.netloc} answered {error.code}: {str(said)[:300]}") from None
    except TimeoutError:
        raise ModelError("The model took too long to answer.") from None
    except (urllib.error.URLError, OSError) as error:
        if isinstance(getattr(error, "reason", None), TimeoutError):
            raise ModelError("The model took too long to answer.") from None
        raise ModelError(f"Could not reach {host.netloc}.") from None


def fetch(url, body=None, key=None, timeout=3.0):
    try:
        with open_url(url, body, key, timeout) as response:
            answer = json.loads(response.read())
    except TimeoutError:
        raise ModelError("The model took too long to answer.") from None
    except (ValueError, OSError):
        raise ModelError(f"{urlsplit(url).netloc} gave an answer that couldn't be read.") from None
    if isinstance(answer, dict) and answer.get("error"):
        said = answer["error"]
        raise ModelError(str(said.get("message", said) if isinstance(said, dict) else said)[:300])
    return answer


def _gigabytes(size):
    return f" ({size / 1e9:.1f} GB)" if size else ""


def _ollama_models():
    # Ollama also lists models that run on its own servers. Leaving those out keeps
    # "on this computer" true.
    return [{"id": m["name"], "name": m["name"] + _gigabytes(m.get("size"))}
            for m in fetch(address(OLLAMA) + "/api/tags").get("models") or []
            if not m.get("remote_host") and not m.get("remote_model")
            and not re.search(r"[:-]cloud$", m["name"])
            and "tools" in (m.get("capabilities") or ["tools"])]


def _lm_studio_models():
    return [{"id": m["key"], "name": (m.get("display_name") or m["key"]) + _gigabytes(m.get("size_bytes")),
             "loaded_context": max((i["config"].get("context_length") or 0
                                    for i in m.get("loaded_instances") or []), default=0)}
            for m in fetch(address(LM_STUDIO) + "/api/v1/models").get("models") or []
            if m.get("type") == "llm"]


def _openrouter_models():
    found = []
    for m in fetch(address(OPENROUTER) + "/v1/models", key=load().get("key"), timeout=15).get("data") or []:
        price = m.get("pricing") or {}
        try:
            price = {"in": float(price["prompt"]) * 1e6, "out": float(price["completion"]) * 1e6}
        except (KeyError, ValueError, TypeError):
            continue
        # A negative price marks a router without a fixed one.
        if min(price.values()) >= 0 and "tools" in (m.get("supported_parameters") or []):
            found.append({"id": m["id"], "price": price, "name":
                          f"{m.get('name') or m['id']} (${price['in']:.2f} in, ${price['out']:.2f} out)"})
    return found


def available(connection):
    """The models a connection offers. Raises a ModelError that says how to set it up."""
    about = CONNECTIONS[connection]
    if connection == CLAUDE:
        return CLAUDE_MODELS
    if connection == OPENROUTER:
        if not load().get("key"):
            raise ModelError(about["help"])
        return _openrouter_models()
    try:
        found = _ollama_models() if connection == OLLAMA else _lm_studio_models()
    except ModelError as error:
        raise ModelError(about["help"] if "Could not reach" in str(error) else str(error)) from None
    if not found:
        raise ModelError("It is running, but has no model that can use the app's controls yet. "
                         + ("Download one, for example: ollama pull qwen3.5:2b"
                            if connection == OLLAMA else "Download one in LM Studio."))
    return found


def find(connection, model):
    for each in available(connection):
        if each["id"] in (model, f"{model}:latest"):
            return each
    raise ModelError(f"{model} isn't available there any more. Pick another model.")
