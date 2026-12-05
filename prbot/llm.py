"""Talk to Ollama over plain HTTP (DECISIONS.md D20), so every field we send is visible."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx


@dataclass
class ChatResult:
    content: str
    thinking: str
    prompt_tokens: int
    output_tokens: int
    seconds: float  # total time for this call, not counting loading the model
    tokens_per_second: float | None
    tool_calls: list[dict] = field(default_factory=list)  # [{"name": ..., "arguments": {...}}]
    message: dict = field(default_factory=dict)  # the raw assistant message, sent back with tool results
    done_reason: str = ""  # "stop", or "length" when the context window filled up before the answer ended


class Ollama:
    def __init__(self, url: str, model: str, num_ctx: int = 8192):
        self.model = model
        self.num_ctx = num_ctx
        self._http = httpx.Client(base_url=url, timeout=httpx.Timeout(900.0, connect=10.0))
        self._capabilities: set[str] | None = None

    def capabilities(self) -> set[str]:
        """What the model supports, e.g. {'completion', 'tools', 'thinking'}."""
        if self._capabilities is None:
            r = self._http.post("/api/show", json={"model": self.model})
            if r.status_code == 404:
                raise SystemExit(f"Model {self.model} isn't downloaded. Run: ollama pull {self.model}")
            r.raise_for_status()
            self._capabilities = set(r.json().get("capabilities", []))
        return self._capabilities

    def chat(self, messages: list[dict], schema: dict | None = None, think: bool = False,
             temperature: float = 0.0, tools: list[dict] | None = None,
             num_predict: int | None = None) -> ChatResult:
        body: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            # num_ctx is set on every call: Ollama silently cuts prompts that don't fit,
            # and a different value from one call to the next makes it reload the model.
            "options": {"temperature": temperature, "seed": 42, "num_ctx": self.num_ctx},
        }
        if num_predict is not None:  # a cap on the tokens generated, thinking included
            body["options"]["num_predict"] = num_predict
        if schema is not None:
            body["format"] = schema  # Ollama compiles this into a grammar (constrained decoding)
        if tools:
            body["tools"] = tools  # the model may answer with tool calls instead of text
        if "thinking" in self.capabilities():
            body["think"] = think  # thinking models: say explicitly whether to think
        r = self._http.post("/api/chat", json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"Ollama HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        message = data.get("message", {})
        output_tokens = data.get("eval_count") or 0
        generating_s = (data.get("eval_duration") or 0) / 1e9

        calls = []
        for call in message.get("tool_calls") or []:
            fn = call.get("function", {})
            args = fn.get("arguments") or {}
            if isinstance(args, str):  # some models send the arguments as a JSON string
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append({"name": fn.get("name", ""), "arguments": args})

        return ChatResult(
            content=message.get("content", ""),
            thinking=message.get("thinking") or "",
            prompt_tokens=data.get("prompt_eval_count") or 0,
            output_tokens=output_tokens,
            seconds=((data.get("total_duration") or 0) - (data.get("load_duration") or 0)) / 1e9,
            tokens_per_second=output_tokens / generating_s if generating_s else None,
            tool_calls=calls,
            message=message,
            done_reason=data.get("done_reason") or "",
        )


def chat_json(llm, messages: list[dict], schema: dict, think: bool = False) -> tuple[dict, list[ChatResult]]:
    """Ask for an answer matching `schema` and parse it. Returns the answer and every call made, so
    callers can count the time of all of them.

    With thinking on, the model can reason until the context window is full and never answer: on
    PR #37 of the 43-PR eval it thought for 7,674 tokens and returned nothing (done_reason "length").
    Then it's asked again without thinking. Without thinking, the schema's grammar keeps the
    answer valid, so a second failure is a real error."""
    calls = [llm.chat(messages, schema=schema, think=think)]
    if think and not _is_json(calls[0].content):
        calls.append(llm.chat(messages, schema=schema, think=False))
    try:
        return json.loads(calls[-1].content), calls
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"the model's answer isn't valid JSON (done_reason {calls[-1].done_reason!r}): "
                           f"{calls[-1].content[:100]!r}") from exc


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except json.JSONDecodeError:
        return False
