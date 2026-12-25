"""Runs the assistant with a model other than Claude: Ollama, LM Studio or OpenRouter.

The app starts this as a separate process for each message, the way it starts Claude Code, and it
prints the same kind of lines. It gets the same instructions and the same tools (mcp_server.py)
as Claude, and nothing else: no files, commands or web.
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.assistant import mcp_server, models
from app.assistant.models import ModelError

MAX_STEPS = 16           # model requests for one message
MAX_RESULT = 8000        # characters of one tool result
MAX_LOCAL = 48000        # characters in one request, to fit models.CONTEXT
MAX_REMOTE = 100000
TIMEOUT = 1200           # a computer without a graphics card can take minutes to read the tools


def say(**line):
    print(json.dumps(line), flush=True)


def show_text(text, new=True):
    if new:
        say(type="stream_event", event={"type": "content_block_start", "content_block": {"type": "text"}})
    if text:
        say(type="stream_event", event={"type": "content_block_delta",
                                        "delta": {"type": "text_delta", "text": text}})


def compact(schema):
    """The same rules in fewer words, since a local model reads the tools slowly."""
    if isinstance(schema, list):
        return [compact(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "anyOf" in schema:  # an optional value: "integer or null"
        options = [option for option in schema["anyOf"] if option.get("type") != "null"]
        if len(options) == 1:
            schema = {**{k: v for k, v in schema.items() if k != "anyOf"}, **options[0]}
    result = {}
    for name, value in schema.items():
        if name == "properties":
            result[name] = {key: compact(item) for key, item in value.items()}
        elif name != "title" and not (name == "default" and value is None):
            result[name] = compact(value)
    return result


async def tools():
    return [{"type": "function", "function": {
        "name": tool.name, "description": " ".join(tool.description.split()),
        "parameters": compact(tool.input_schema)}} for tool in await mcp_server.server.list_tools()]


async def use_tool(name, arguments):
    try:
        if isinstance(arguments, str):
            arguments = json.loads(arguments or "{}")
        # Small models often write out options they don't need as null.
        arguments = {key: value for key, value in arguments.items() if value is not None}
        result = await mcp_server.server.call_tool(name, arguments)
        text = "\n".join(part.text for part in result.content if hasattr(part, "text"))
    except Exception as error:  # an unknown tool or wrong arguments: let the model correct itself
        text = json.dumps({"error": str(error)[:600]})
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + " … (the rest was left out)"


class Ollama:
    limit = MAX_LOCAL

    def __init__(self, model):
        self.model = model
        models.find(models.OLLAMA, model)
        self.url = models.address(models.OLLAMA)
        about = models.fetch(self.url + "/api/show", {"model": model}, timeout=30)
        abilities = about.get("capabilities") or []
        if "tools" not in abilities:
            raise ModelError(f"{model} can't use the app's controls. Pick a model that supports tools.")
        self.thinks = "thinking" in abilities
        own = next((value for key, value in (about.get("model_info") or {}).items()
                    if key.endswith(".context_length")), models.CONTEXT)
        self.context = min(models.CONTEXT, own)

    def ask(self, messages, offered):
        body = {"model": self.model, "messages": messages, "tools": offered, "stream": True,
                "truncate": False, "shift": False,  # otherwise the oldest text silently disappears
                "keep_alive": "30m",  # so the next answer needn't read the tools again
                "options": {"num_ctx": self.context, "num_predict": models.MAX_ANSWER_TOKENS,
                            "temperature": 0.2}}
        if self.thinks:
            body["think"] = False  # much faster on a home computer
        text, calls, last = "", [], {}
        with models.open_url(self.url + "/api/chat", body, timeout=TIMEOUT) as response:
            for line in response:
                last = json.loads(line)
                if last.get("error"):
                    raise ModelError(str(last["error"])[:300])
                part = last.get("message") or {}
                if part.get("content"):
                    show_text(part["content"], new=not text)
                    text += part["content"]
                calls += part.get("tool_calls") or []
        if not last.get("done"):
            raise ModelError("The model stopped before finishing its answer.")
        if last.get("done_reason") == "length":
            raise ModelError("The model ran out of room before finishing its answer.")
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = calls
        return message

    def result(self, call, text):
        return {"role": "tool", "tool_name": call["function"]["name"], "content": text}


class OpenAIStyle:
    """LM Studio and OpenRouter."""

    def __init__(self, connection, model):
        self.model = model
        self.url = models.address(connection) + "/v1/chat/completions"
        about = models.find(connection, model)
        self.paid = connection == models.OPENROUTER
        self.limit = MAX_REMOTE if self.paid else MAX_LOCAL
        self.key = models.load().get("key") if self.paid else None
        self.price = about.get("price")
        loaded = about.get("loaded_context")
        if loaded and loaded < models.CONTEXT:
            raise ModelError(f"{model} is loaded in LM Studio with room for {loaded} tokens, and the "
                             f"app's tools need more. Load it again with a context length of "
                             f"{models.CONTEXT}.")

    def ask(self, messages, offered):
        body = {"model": self.model, "messages": messages, "tools": offered, "stream": False,
                "max_tokens": models.MAX_ANSWER_TOKENS}
        held = 0
        if self.paid:
            # Refuse any host that can't use tools or charges more than the price shown.
            body["provider"] = {"require_parameters": True, "max_price": {
                "prompt": self.price["in"] * 1.001, "completion": self.price["out"] * 1.001}}
            held = models.hold(self.price, len(json.dumps(body, ensure_ascii=False).encode()))
        # If this fails, the held amount stays counted, because it may still be billed.
        answer = models.fetch(self.url, body, self.key, TIMEOUT)
        if self.paid:
            usage = answer.get("usage") or {}
            cost = usage.get("cost")
            if cost is None and "prompt_tokens" in usage and "completion_tokens" in usage:
                cost = (usage["prompt_tokens"] * self.price["in"]
                        + usage["completion_tokens"] * self.price["out"]) / 1e6
            if cost is not None:
                models.add_spending(cost - held)
        try:
            option = answer["choices"][0]
            message = option["message"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("The model gave an empty answer.") from None
        if option.get("finish_reason") == "length":
            raise ModelError("The model ran out of room before finishing its answer.")
        text = message.get("content") or ""
        if text:
            show_text(text)
        kept = {"role": "assistant", "content": text}
        if message.get("tool_calls"):
            kept["tool_calls"] = message["tool_calls"]
        return kept

    def result(self, call, text):
        return {"role": "tool", "tool_call_id": call["id"], "content": text}


async def reply(request):
    connection, name = request["connection"], request["model"]
    model = Ollama(name) if connection == models.OLLAMA else OpenAIStyle(connection, name)
    offered = await tools()
    system = {"role": "system", "content": request["system"]}
    earlier = request["history"]  # a list of messages for each turn
    turn = [{"role": "user", "content": request["message"]}]
    for _step in range(MAX_STEPS):
        def size():
            return len(json.dumps([system, offered, earlier, turn], ensure_ascii=False))

        while earlier and size() > model.limit:
            earlier = earlier[1:]  # forget the oldest turn
        if size() > model.limit:
            raise ModelError("This took more information than the model has room for. Ask for "
                             "something smaller, or pick another model.")
        message = model.ask([system, *(m for old in earlier for m in old), *turn], offered)
        turn.append(message)
        if not message.get("tool_calls"):
            if not message["content"].strip():
                raise ModelError("The model gave an empty answer. Try again, or pick another model.")
            return [*earlier, turn]
        for call in message["tool_calls"]:
            function = call["function"]
            say(type="stream_event", event={"type": "content_block_start", "content_block": {
                "type": "tool_use", "name": function["name"]}})
            turn.append(model.result(call, await use_tool(function["name"], function["arguments"])))
    raise ModelError("The model kept using the controls without finishing. Changes already made "
                     "are still in place.")


def main():
    try:
        history = asyncio.run(reply(json.loads(sys.stdin.buffer.read())))
    except ModelError as error:
        say(type="result", is_error=True, result=str(error))
        sys.exit(1)
    except (OSError, ValueError, KeyError) as error:
        say(type="result", is_error=True, result=f"The model's answer couldn't be read ({error!r}).")
        sys.exit(1)
    say(type="result", is_error=False, history=history)


if __name__ == "__main__":
    main()
