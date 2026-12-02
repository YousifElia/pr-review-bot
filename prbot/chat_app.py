"""The chat page (Gradio).

    python -m prbot chat        then open http://127.0.0.1:7860

When the page opens, it sums up everything since your previous visit. Each tool the model
uses shows up as a collapsible step above the answer.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")  # no usage reporting to Gradio's servers

import gradio as gr  # noqa: E402

from .agent import Agent, Answer, ToolStep, Tools  # noqa: E402
from .config import DB_PATH, ROOT, Settings, load_settings  # noqa: E402
from .github import GitHub  # noqa: E402
from .jobs import run_review_job  # noqa: E402
from .llm import Ollama  # noqa: E402
from .store import Store, local_time, utc_now  # noqa: E402

CATCH_UP = "Catch me up: what happened since my last visit?"
EXAMPLES = [
    "What did you do while I was away?",
    "Which PRs are open, and which have you reviewed?",
    "Explain the problem you found in PR #2.",
    "Review PR #3, but don't post it.",
]


def _text(content) -> str | None:
    """Plain text of a chat message (Gradio may hand back a string or a list of parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
        return "\n".join(parts) if parts else None
    return None


def _for_model(history: list) -> list[dict]:
    """Earlier turns for the model: plain user and assistant text only. Tool steps were shown to
    the user but aren't resent; the model calls the tool again if it needs fresh data."""
    out = []
    for m in history:
        m = m if isinstance(m, dict) else {"role": m.role, "content": m.content, "metadata": m.metadata}
        text = _text(m.get("content"))
        if m.get("role") in ("user", "assistant") and text and not (m.get("metadata") or {}).get("title"):
            out.append({"role": m["role"], "content": text})
    return out


def _step_message(step: ToolStep) -> dict:
    args = ", ".join(f"{k}={v!r}" for k, v in step.arguments.items())
    shown = json.dumps(step.result, indent=1, default=str)
    if len(shown) > 2000:
        shown = shown[:2000] + "\n..."
    return {"role": "assistant", "content": f"```json\n{shown}\n```",
            "metadata": {"title": f"Used tool: {step.name}({args})", "status": "done"}}


def _answer_message(answer: Answer) -> dict:
    return {"role": "assistant", "content": answer.text}


def build(settings: Settings, model: str | None = None) -> gr.Blocks:
    store = Store(DB_PATH)
    gh = GitHub(settings.github_repo, settings.github_token)
    llm = Ollama(settings.ollama_url, model or settings.model, settings.num_ctx)

    def make_agent(previous_visit: str) -> Agent:
        def review_job(number: int, post: bool):
            return run_review_job(gh, llm, store, number, post=post, source="chat")
        return Agent(llm, Tools(store, gh, review_job, previous_visit), settings.github_repo, previous_visit)

    def on_load():
        """Runs every time the page opens: remember the visit, and catch the user up."""
        day_ago = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
        recorded = store.get_state("last_chat_visit")
        previous = recorded or day_ago  # first visit ever: look back 24 hours
        store.set_state("last_chat_visit", utc_now())
        if not store.events_since(previous, limit=1):
            when = f"your last visit ({local_time(previous)})" if recorded else "the last 24 hours"
            return [{"role": "assistant", "content": f"Welcome back. Nothing new since {when}."}], previous
        messages = []
        for step in make_agent(previous).run([], CATCH_UP):
            messages.append(_step_message(step) if isinstance(step, ToolStep) else _answer_message(step))
        return messages, previous

    def respond(message: str, history: list, previous: str):
        if not message.strip():
            yield "", history
            return
        earlier = _for_model(history)
        history = list(history) + [{"role": "user", "content": message}]
        yield "", history
        for step in make_agent(previous).run(earlier, message):
            history.append(_step_message(step) if isinstance(step, ToolStep) else _answer_message(step))
            yield "", history

    with gr.Blocks(title="pr-review-bot", analytics_enabled=False) as app:
        gr.Markdown(f"## pr-review-bot\nWatching **{settings.github_repo}** with `{llm.model}` running locally. "
                    "Ask what happened while you were away, ask about a finding, or have it review a PR.")
        chatbot = gr.Chatbot(label="Chat", height=600)
        previous_visit = gr.State()
        box = gr.Textbox(placeholder="e.g. What did you do while I was away?", show_label=False, autofocus=True)
        gr.Examples(EXAMPLES, inputs=box, label="Try")
        app.load(on_load, outputs=[chatbot, previous_visit])
        box.submit(respond, [box, chatbot, previous_visit], [box, chatbot])
    return app


def run_chat(port: int = 7860, model: str | None = None) -> None:
    os.chdir(ROOT)  # Gradio keeps a .gradio cache folder in the current directory; keep it in the project
    settings = load_settings()
    build(settings, model).queue().launch(server_name="127.0.0.1", server_port=port)
