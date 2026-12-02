"""The chatbot's brain: a tool-calling loop around the local model.

The model never touches GitHub or the database itself. It can only ask for one of the tools
below; our code runs the tool and hands the result back as JSON. Then the model either asks
for another tool or answers in plain text (DECISIONS.md D17).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .store import Store, local_time

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "get_activity",
        "description": "What the bot did since the user's previous visit: PRs that opened or closed, reviews it "
                       "ran or posted, failures. Use for 'what happened', 'catch me up', 'while I was away'. "
                       "Call it with no arguments unless the user names a different time span.",
        "parameters": {"type": "object", "properties": {
            "hours_back": {"type": "integer",
                           "description": "Only if the user asks about a specific span, e.g. 48 for 'the last two days'. "
                                          "Leave it out for 'since my last visit'."},
        }, "required": []},
    }},
    {"type": "function", "function": {
        "name": "get_review",
        "description": "The bot's latest review of one pull request: status, model, and every comment "
                       "with file, line, severity and category.",
        "parameters": {"type": "object", "properties": {
            "pr": {"type": "integer", "description": "pull request number"},
        }, "required": ["pr"]},
    }},
    {"type": "function", "function": {
        "name": "list_pull_requests",
        "description": "The open pull requests right now, and whether the bot has reviewed their latest commit.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }},
    {"type": "function", "function": {
        "name": "review_pull_request",
        "description": "Review a pull request now with the local model. It is posted on GitHub only if post "
                       "is true; set post to true only when the user clearly asks to post.",
        "parameters": {"type": "object", "properties": {
            "pr": {"type": "integer", "description": "pull request number"},
            "post": {"type": "boolean", "description": "publish the review on GitHub"},
        }, "required": ["pr"]},
    }},
]

SYSTEM_PROMPT = """You are the assistant of pr-review-bot, which reviews pull requests in the GitHub repo {repo} with a local model, including while the developer is away.

How to answer:
- Use the tools for every fact about pull requests, reviews and activity. Never invent PR numbers, comments, times or results.
- For "what happened", "catch me up" or "while I was away", call get_activity with no arguments. Start with everything under needs_attention (security problems or critical/major findings), then summarize the rest briefly. Only reviews with status "posted on GitHub" are on GitHub; for "reviewed, not posted" you have the details (get_review) and can offer to post. If a review has a note instead of comments, say its details are on GitHub.
- To explain or discuss a finding, call get_review for that PR and mention the file and line.
- review_pull_request with post=true publishes on GitHub. Only do that when the user clearly asks to post.
- Be brief: a few bullet points with PR numbers and titles. Times are local.

Now: {now}. The user's previous visit: {last_visit}."""


@dataclass
class ToolStep:
    name: str
    arguments: dict
    result: dict


@dataclass
class Answer:
    text: str


# Status words for the model. In testing, a bare "reviewed" next to a "posted" review got blurred
# ("details are on GitHub" for reviews that were never posted), so spell it out.
STATUS_TEXT = {"posted": "posted on GitHub", "reviewed": "reviewed, not posted",
               "failed": "failed", "reviewing": "in progress"}


def needs_attention(review: dict) -> bool:
    """Decided by code from the schema's labels, not by the model: security, critical or major."""
    return "security" in review["categories"] or bool({"critical", "major"} & set(review["severities"]))


class Tools:
    """Everything the model is allowed to do. Each tool returns plain JSON-able data."""

    def __init__(self, store: Store, gh, review_job: Callable[[int, bool], object] | None, last_visit: str):
        self.store = store
        self.gh = gh
        self.review_job = review_job
        self.last_visit = last_visit

    def call(self, name: str, arguments: dict) -> dict:
        tools = {
            "get_activity": self.get_activity,
            "get_review": self.get_review,
            "list_pull_requests": self.list_pull_requests,
            "review_pull_request": self.review_pull_request,
        }
        if name not in tools:
            return {"error": f"there is no tool called {name}"}
        try:
            return tools[name](**arguments)
        except TypeError as exc:  # wrong or missing arguments: tell the model so it can retry
            return {"error": f"bad arguments for {name}: {exc}"}
        except Exception as exc:
            return {"error": f"{name} failed: {exc}"[:300]}

    def get_activity(self, hours_back: int | None = None) -> dict:
        # The code picks the time window. In testing, models given a free-form "since" argument
        # invented timestamps (one picked a minute after the activity and reported "nothing happened").
        if hours_back:
            start = (datetime.now(timezone.utc) - timedelta(hours=int(hours_back))).isoformat(timespec="seconds")
            since = f"{local_time(start)} ({int(hours_back)} hours back)"
        else:
            start = self.last_visit
            since = f"{local_time(start)} (the user's previous visit)"
        reviews = self.store.reviews_finished_since(start)
        brief = []
        for r in reviews:
            item = {"pr": r["pr"], "title": r["title"], "status": STATUS_TEXT.get(r["status"], r["status"]),
                    "when": local_time(r["finished_at"]), "url": r["review_url"]}
            if r["source"] == "github":  # found already posted; its comments weren't recorded
                item["note"] = "posted before the bot kept records; its comments are only on GitHub"
            else:
                item.update({"comments": r["comment_count"], "severities": r["severities"],
                             "categories": r["categories"], "model": r["model"]})
            brief.append(item)
        return {
            "since": since,
            "needs_attention": [b for b, r in zip(brief, reviews) if needs_attention(r)],
            "reviews": brief,
            "events": [f"{local_time(e['at'])}  {e['summary']}" for e in self.store.events_since(start)],
        }

    def get_review(self, pr: int) -> dict:
        review = self.store.latest_review(int(pr))
        if review is None:
            return {"pr": pr, "error": "no review of this PR is recorded yet"}
        return {
            "pr": review["pr"], "title": review["title"], "commit": review["head_sha"][:7],
            "status": STATUS_TEXT.get(review["status"], review["status"]), "model": review["model"],
            "url": review["review_url"],
            "when": local_time(review["finished_at"] or review["started_at"]),
            "comments": [{"file": c["path"], "line": c["line"], "severity": c["severity"],
                          "category": c["category"], "comment": c["comment"]} for c in review["comments"]],
        }

    def list_pull_requests(self) -> dict:
        pulls = []
        for p in self.gh.open_pulls():
            state = self.store.review_state(p["number"], p["head"]["sha"])
            pulls.append({"pr": p["number"], "title": p["title"], "author": p["user"]["login"],
                          "commit": p["head"]["sha"][:7],
                          "reviewed": bool(state and state["status"] in ("posted", "reviewed"))})
        return {"open_pull_requests": pulls}

    def review_pull_request(self, pr: int, post: bool = False) -> dict:
        return self.review_job(int(pr), bool(post)).summary()


class Agent:
    def __init__(self, llm, tools: Tools, repo: str, last_visit: str, max_steps: int = 6):
        self.llm = llm
        self.tools = tools
        self.repo = repo
        self.last_visit = last_visit
        self.max_steps = max_steps

    def _system(self) -> dict:
        now = datetime.now().astimezone().strftime("%a %Y-%m-%d %H:%M")
        return {"role": "system", "content": SYSTEM_PROMPT.format(
            repo=self.repo, now=now, last_visit=local_time(self.last_visit))}

    def run(self, history: list[dict], user_text: str) -> Iterator[ToolStep | Answer]:
        """Yields each tool call as it happens, then the final answer."""
        messages = [self._system(), *history, {"role": "user", "content": user_text}]
        for _ in range(self.max_steps):
            result = self.llm.chat(messages, tools=TOOL_SPECS, think=False)
            if not result.tool_calls:
                yield Answer(result.content.strip() or "(the model gave an empty answer)")
                return
            messages.append(result.message)  # the assistant turn that asked for the tools
            for call in result.tool_calls:
                output = self.tools.call(call["name"], call["arguments"])
                yield ToolStep(call["name"], call["arguments"], output)
                messages.append({"role": "tool", "tool_name": call["name"],
                                 "content": json.dumps(output, default=str)})
        yield Answer(f"I stopped after {self.max_steps} rounds of tool calls without an answer. "
                     "Try a more specific question.")
