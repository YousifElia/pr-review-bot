import json

import httpx
import pytest

from bakeoff import eval_run
from prbot.llm import ChatResult


def test_a_ci_job_counts_as_failed_only_if_every_run_of_it_failed(tmp_path, monkeypatch):
    cache = tmp_path / "ci_cache.json"
    cache.write_text(json.dumps({
        "abc": {"build (3.12, ubuntu-22.04)": ["failure", "failure"],
                "build (3.14, windows-latest)": ["cancelled", "success"],  # one run hung, its twin passed (PR #34)
                "urllib3 1.x": ["failure", "failure"]},
        "old": ["build (3.12, ubuntu-22.04)"],  # the old cache format kept only failed names: not trusted
    }), encoding="utf-8")
    monkeypatch.setattr(eval_run, "CI_CACHE", cache)

    def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(eval_run.httpx, "get", offline)
    assert eval_run.failed_checks("owner/repo", "abc") == {"build (3.12, ubuntu-22.04)", "urllib3 1.x"}
    assert eval_run.ci_failed("owner/repo", "abc", on_main={"urllib3 1.x"}) is True
    assert eval_run.failed_checks("owner/repo", "old") is None  # refetched; offline means unknown


class FakeJudge:
    """Stands in for the judge model. thinking_times_out: thinking runs past the HTTP timeout."""

    def __init__(self, answer: dict | None, thinking_times_out: bool = False):
        self.answer = answer
        self.thinking_times_out = thinking_times_out
        self.thinks: list[bool] = []

    def chat(self, messages, schema=None, think=False, temperature=0.0):
        self.thinks.append(think)
        if (think and self.thinking_times_out) or self.answer is None:
            raise httpx.ReadTimeout("timed out")
        return ChatResult(content=json.dumps(self.answer), thinking="", prompt_tokens=1, output_tokens=1,
                          seconds=1.0, tokens_per_second=None)


COMMENT = {"line": 3, "severity": "major", "category": "bug", "comment": "Leaks the token."}
SAME_PROBLEM = {"comment_says": "leaks the token", "same_problem": True, "same_consequence": True}


def test_a_judge_that_thinks_past_the_timeout_answers_without_thinking():
    llm = FakeJudge(SAME_PROBLEM, thinking_times_out=True)
    assert eval_run.judge(llm, "Leaks the token to another host.", COMMENT)["verdict"] == "correct"
    assert llm.thinks == [True, False]
    with pytest.raises(httpx.TimeoutException):  # stuck even without thinking: stop, --resume carries on
        eval_run.judge(FakeJudge(None), "why", COMMENT)


def test_judge_verdicts_are_saved_as_they_come_and_reused_on_resume(tmp_path):
    def run_rows():
        return [{"setting": "A", "pr": 1, "id": "bug-1", "hit": COMMENT},
                {"setting": "A", "pr": 2, "id": "bug-2", "hit": None}]  # missed: nothing to judge

    path = tmp_path / "eval-x-judge.jsonl"
    rows, llm = run_rows(), FakeJudge(SAME_PROBLEM)
    eval_run.judge_rows(llm, rows, {"bug-1": "Leaks the token."}, path)
    assert rows[0]["judge"]["verdict"] == "correct" and "judge" not in rows[1]
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1

    rows, llm = run_rows(), FakeJudge(SAME_PROBLEM)  # resumed: the saved verdict is reused
    eval_run.judge_rows(llm, rows, {"bug-1": "Leaks the token."}, path)
    assert llm.thinks == [] and rows[0]["judge"]["verdict"] == "correct"


def test_a_label_with_the_whole_comment_matches_only_that_comment():
    skip = "The change adds an extra character to the position increment, causing slices to skip over one byte."
    overlap = "The change adds an extra character to the position increment, causing slices to overlap by one byte."
    opening_words = {"id": "b", "comment_starts": "The change adds an extra character"}  # the first labels
    whole = {"id": "b", "comment": skip}
    assert eval_run.label_matches(opening_words, "b", skip) and eval_run.label_matches(opening_words, "b", overlap)
    assert eval_run.label_matches(whole, "b", skip) and not eval_run.label_matches(whole, "b", overlap)
    assert not eval_run.label_matches(whole, "another-bug", skip)
