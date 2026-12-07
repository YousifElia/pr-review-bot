"""run_review_job end to end, with a fake GitHub and a fake model, on a small copy of demo PR #45.

Two things it fixes after the PR #45 walkthrough (D57): a review of a new commit is told what the bot
flagged on the PR's older commits, and a suggested change that wouldn't run is left out of the
posted review (its comment is still posted)."""

import json

from prbot.diff import parse_diff
from prbot.github import GitHubError
from prbot.jobs import run_review_job
from prbot.llm import ChatResult
from prbot.review import build_messages
from prbot.store import Store

EPOCH = "2000-01-01T00:00:00+00:00"
PATH = "src/pkg/adapters.py"
# Like PR #45: the headers go into a plain dict, and the import the file no longer uses is removed.
DIFF = "\n".join([
    f"diff --git a/{PATH} b/{PATH}",
    "index 1111111..2222222 100644",
    f"--- a/{PATH}",
    f"+++ b/{PATH}",
    "@@ -1,8 +1,7 @@",
    " from .models import Response",
    "-from .structures import CaseInsensitiveDict",
    " ",
    " ",
    " def build_response(resp):",
    "     response = Response()",
    '-    response.headers = CaseInsensitiveDict(getattr(resp, "headers", {}))',
    '+    response.headers = dict(getattr(resp, "headers", {}))',
    "     return response",
]) + "\n"
REPO = {  # the repo at the PR's commit
    "src/pkg/__init__.py": "",
    "src/pkg/models.py": "class Response:\n    headers = None\n",
    "src/pkg/structures.py": "class CaseInsensitiveDict(dict):\n    pass\n",
    PATH: ("from .models import Response\n\n\ndef build_response(resp):\n    response = Response()\n"
           '    response.headers = dict(getattr(resp, "headers", {}))\n    return response\n'),
}
CRITICAL = {"file": PATH, "line": 6, "category": "bug", "severity": "critical",
            "comment": "A plain dict is case-sensitive, so headers['content-type'] raises KeyError."}


def pull(head: str) -> dict:
    return {"number": 45, "title": "Use a plain dict for response headers",
            "body": "Faster header lookups on the hot path.", "head": {"sha": head}}


class FakeGitHub:
    def __init__(self):
        self.posted: list[dict] = []

    def pull_diff(self, number):
        return DIFF

    def get_file(self, path, ref):
        if path not in REPO:
            raise GitHubError(f"GitHub GET {path} -> HTTP 404", 404)
        return REPO[path], "blob-sha"

    def create_review(self, number, commit_id, body, comments):
        self.posted.append({"commit_id": commit_id, "body": body, "comments": comments})
        return {"html_url": f"https://github.com/me/demo/pull/{number}#pullrequestreview-1"}


class FakeLLM:
    """Answers every file with these comments and keeps every prompt it got."""

    model = "fake-model"
    num_ctx = 8192

    def __init__(self, *comments: dict):
        self.answer = json.dumps({"comments": list(comments)})
        self.prompts: list[list[dict]] = []

    def chat(self, messages, schema=None, think=False, temperature=0.0):
        self.prompts.append(messages)
        return ChatResult(content=self.answer, thinking="", prompt_tokens=100, output_tokens=20,
                          seconds=1.0, tokens_per_second=20.0, done_reason="stop")


def review(store: Store, llm: FakeLLM, head: str, post: bool = True, gh: FakeGitHub | None = None):
    return run_review_job(gh or FakeGitHub(), llm, store, 45, post=post, source="watcher", pr=pull(head))


def test_a_prs_first_review_gets_the_prompt_it_always_did(tmp_path):
    llm = FakeLLM()
    review(Store(tmp_path / "t.sqlite"), llm, "b251c98")
    assert llm.prompts == [build_messages(pull("b251c98"), parse_diff(DIFF)[0])]


def test_a_new_commit_is_reviewed_knowing_what_the_bot_flagged_before(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    review(store, FakeLLM(CRITICAL), "b251c98")  # the first review finds the bug
    llm = FakeLLM()
    result = review(store, llm, "d29a650")  # the fix commit
    user = llm.prompts[0][1]["content"]
    assert f"- {PATH}, line 6 (critical, bug): {CRITICAL['comment']}\n" in user
    assert "Never suggest a change that would bring one of them back." in user
    assert result.review.files[0].earlier == ["line 6 (critical)"]


def test_a_finding_reaches_every_later_review_not_only_the_next_one(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    review(store, FakeLLM(CRITICAL), "b251c98")  # finds the bug
    review(store, FakeLLM(), "d29a650")  # the fix: nothing left to flag
    llm = FakeLLM()
    review(store, llm, "e6f7a81")  # one more commit
    assert CRITICAL["comment"] in llm.prompts[0][1]["content"]


def test_a_dry_run_reviewed_again_for_posting_gets_the_same_prompt(tmp_path):
    store, first, again = Store(tmp_path / "t.sqlite"), FakeLLM(CRITICAL), FakeLLM(CRITICAL)
    review(store, first, "b251c98", post=False)
    review(store, again, "b251c98", post=True)
    assert again.prompts == first.prompts  # the same commit: its own findings aren't "earlier" ones


def test_a_suggestion_that_would_not_run_is_posted_without_the_one_click_button(tmp_path):
    # PR #45's first review: the suggestion brings back CaseInsensitiveDict, but the PR removed its import.
    store, gh = Store(tmp_path / "t.sqlite"), FakeGitHub()
    suggested = {**CRITICAL, "suggestion": 'response.headers = CaseInsensitiveDict(getattr(resp, "headers", {}))'}
    result = review(store, FakeLLM(suggested), "b251c98", gh=gh)
    [posted] = gh.posted[0]["comments"]
    assert posted["line"] == 6 and CRITICAL["comment"] in posted["body"]  # the finding is still posted
    assert "```suggestion" not in posted["body"] and "Possible fix" not in posted["body"]
    [warning] = result.review.files[0].warnings
    assert warning.startswith("left out the suggested change on line 6: "
                              f"`CaseInsensitiveDict` isn't defined or imported anywhere in {PATH}")
    assert store.latest_review(45)["comments"][0]["suggestion"] is None
    assert store.events_since(EPOCH)[-1]["summary"].endswith("left out 1 suggested change that wouldn't run")


def test_a_suggestion_that_imports_what_it_uses_keeps_the_one_click_button(tmp_path):
    gh = FakeGitHub()
    fix = 'from .structures import CaseInsensitiveDict\nresponse.headers = CaseInsensitiveDict(getattr(resp, "headers", {}))'
    result = review(Store(tmp_path / "t.sqlite"), FakeLLM({**CRITICAL, "suggestion": fix}), "b251c98", gh=gh)
    [posted] = gh.posted[0]["comments"]
    assert ("```suggestion\n    from .structures import CaseInsensitiveDict\n"
            '    response.headers = CaseInsensitiveDict(getattr(resp, "headers", {}))\n```') in posted["body"]
    assert result.review.files[0].warnings == []
