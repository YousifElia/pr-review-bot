from prbot.agent import Agent, Answer, ToolStep, Tools
from prbot.llm import ChatResult
from prbot.store import Store

EPOCH = "2000-01-01T00:00:00+00:00"


def reply(text: str = "", calls: tuple = ()) -> ChatResult:
    """A model reply, as Ollama would return it: text, tool calls, or both."""
    tool_calls = [{"name": name, "arguments": args} for name, args in calls]
    message = {"role": "assistant", "content": text,
               "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in tool_calls]}
    return ChatResult(content=text, thinking="", prompt_tokens=0, output_tokens=0, seconds=0.0,
                      tokens_per_second=None, tool_calls=tool_calls, message=message)


class ScriptedLLM:
    """Plays back fixed replies and remembers every conversation it was sent."""

    model = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    def chat(self, messages, schema=None, think=False, temperature=0.0, tools=None):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


class FakeTools:
    def __init__(self):
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        return {"events": ["Reviewed PR #1"]}


def test_tool_call_then_answer():
    llm = ScriptedLLM([reply(calls=[("get_activity", {"since": "last_visit"})]), reply("You had one review.")])
    tools = FakeTools()
    steps = list(Agent(llm, tools, "me/demo", EPOCH).run([], "catch me up"))
    assert isinstance(steps[0], ToolStep) and steps[0].name == "get_activity"
    assert isinstance(steps[1], Answer) and steps[1].text == "You had one review."
    assert tools.calls == [("get_activity", {"since": "last_visit"})]
    tool_result = llm.seen[1][-1]  # what the model got back on its second turn
    assert tool_result["role"] == "tool" and "Reviewed PR #1" in tool_result["content"]


def test_gives_up_after_too_many_tool_rounds():
    llm = ScriptedLLM([reply(calls=[("get_activity", {})])] * 5)
    steps = list(Agent(llm, FakeTools(), "me/demo", EPOCH, max_steps=3).run([], "loop forever"))
    assert sum(isinstance(s, ToolStep) for s in steps) == 3
    assert isinstance(steps[-1], Answer) and "3 rounds" in steps[-1].text


def test_activity_lists_security_findings_under_needs_attention(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    for pr, category, severity in [(1, "bug", "minor"), (2, "security", "major")]:
        rid = store.start_review(pr, f"sha{pr}", f"PR {pr}", "m", "watcher")
        store.finish_review(rid, [{"file": "a.py", "line": 1, "severity": severity, "category": category,
                                   "comment": "c"}], 1.0, posted=True, url=None)
    activity = Tools(store, gh=None, review_job=None, last_visit=EPOCH).get_activity()
    assert [r["pr"] for r in activity["needs_attention"]] == [2]
    assert [r["pr"] for r in activity["reviews"]] == [1, 2]


def test_reviews_found_on_github_carry_a_note_instead_of_a_comment_count(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    store.record_existing(2, "b1", "Speed up lookups", "u", submitted_at="2026-12-02T00:39:59Z")
    [review] = Tools(store, gh=None, review_job=None, last_visit=EPOCH).get_activity()["reviews"]
    assert "note" in review and "comments" not in review
    assert store.latest_review(2)["finished_at"] == "2026-12-02T00:39:59+00:00"  # GitHub's time, not "now"


def test_activity_window_comes_from_code_not_from_the_model(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    store.event("pr_opened", "PR #1 is open", pr=1)
    tools = Tools(store, gh=None, review_job=None, last_visit="2999-01-01T00:00:00+00:00")
    assert tools.get_activity()["events"] == []  # nothing since the (future) previous visit
    assert len(tools.get_activity(hours_back=1)["events"]) == 1  # the user asked for the last hour
    assert "bad arguments" in tools.call("get_activity", {"since": "2026-12-01T20:06"})["error"]


def test_bad_tool_calls_come_back_as_errors_the_model_can_read(tmp_path):
    tools = Tools(Store(tmp_path / "t.sqlite"), gh=None, review_job=None, last_visit=EPOCH)
    assert "no tool" in tools.call("delete_repo", {})["error"]
    assert "bad arguments" in tools.call("get_review", {"number": 3})["error"]
    assert "no review" in tools.call("get_review", {"pr": 3})["error"]
