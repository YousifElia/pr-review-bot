import json

import pytest

from prbot.diff import FileDiff, parse_diff
from prbot.llm import ChatResult
from prbot.review import (FileReview, build_messages, estimated_tokens, review_file, review_pull, review_schema,
                          security_reasons, split_to_fit)

PR = {"number": 7, "title": "Reuse dict", "body": "Saves a copy.", "head": {"sha": "abc1234"}}
NO_COMMENTS = '{"comments": []}'


class FakeLLM:
    """Stands in for Ollama: always returns the same answer, so reviews can be tested offline.
    Records whether each call asked the model to think."""

    num_ctx = 8192

    def __init__(self, answer: str, thinking_answer: str | None = None):
        self.answer = answer
        self.thinking_answer = thinking_answer  # the answer when asked to think (None: the same answer)
        self.thinks: list[bool] = []

    def chat(self, messages, schema=None, think=False, temperature=0.0):
        self.thinks.append(think)
        content = self.thinking_answer if think and self.thinking_answer is not None else self.answer
        return ChatResult(content=content, thinking="", prompt_tokens=100, output_tokens=20,
                          seconds=1.0, tokens_per_second=20.0, done_reason="length" if content == "" else "stop")


class FakeGitHub:
    def __init__(self, diff_text: str):
        self.diff_text = diff_text

    def pull_diff(self, number):
        return self.diff_text


def py_diff(header: str, removed: str, added: str, kept: str = "x = 1") -> str:
    """A one-hunk diff of pkg/net.py: one unchanged line (new line 1), then one line replaced (new line 2)."""
    return ("diff --git a/pkg/net.py b/pkg/net.py\nindex 1111111..2222222 100644\n--- a/pkg/net.py\n+++ b/pkg/net.py\n"
            f"@@ -1,2 +1,2 @@ {header}\n {kept}\n-{removed}\n+{added}\n")


def test_style_and_nit_comments_are_dropped_unless_asked(sample_diff):
    fd = parse_diff(sample_diff)[0]
    answer = json.dumps({"comments": [
        {"file": fd.path, "line": 11, "comment": "Aliases a.", "category": "bug", "severity": "major"},
        {"file": fd.path, "line": 12, "comment": "Docstring placement.", "category": "style", "severity": "minor"},
        {"file": fd.path, "line": 13, "comment": "Rename k.", "category": "maintainability", "severity": "nit"},
    ]})
    result = review_file(FakeLLM(answer), PR, fd)
    assert [c.line for c in result.comments] == [11]
    assert result.dropped == 2
    assert len(review_file(FakeLLM(answer), PR, fd, keep_nits=True).comments) == 3


def test_one_comment_per_line_keeps_the_most_severe(sample_diff):
    fd = parse_diff(sample_diff)[0]
    answer = json.dumps({"comments": [
        {"file": fd.path, "line": 11, "comment": "Minor thing.", "category": "bug", "severity": "minor"},
        {"file": fd.path, "line": 11, "comment": "Aliases a.", "category": "bug", "severity": "critical"},
    ]})
    [kept] = review_file(FakeLLM(answer), PR, fd).comments
    assert kept.severity == "critical"


def test_schema_only_allows_lines_and_file_from_the_diff(sample_diff):
    fd = parse_diff(sample_diff)[0]
    props = review_schema(fd)["properties"]["comments"]["items"]["properties"]
    assert props["line"]["enum"] == [10, 11, 12, 13, 14, 15]
    assert props["file"]["enum"] == ["src/pkg/util.py"]


def test_prompt_has_title_file_and_numbered_diff(sample_diff):
    user = build_messages(PR, parse_diff(sample_diff)[0])[1]["content"]
    assert "Pull request #7: Reuse dict" in user
    assert "File: src/pkg/util.py" in user
    assert "   11 + |     out = a" in user


def test_big_files_are_split_into_pieces_that_fit(sample_diff):
    fd = parse_diff(sample_diff)[0]
    two_hunks = FileDiff(fd.path, fd.hunks * 2)
    room_for_one = estimated_tokens(build_messages(PR, fd)) + 5
    assert len(split_to_fit(two_hunks, room_for_one, PR)) == 2
    assert len(split_to_fit(two_hunks, 10_000, PR)) == 1


def test_model_answer_validates_and_suggestion_is_optional():
    raw = '{"comments": [{"file": "a.py", "line": 3, "comment": "x", "category": "bug", "severity": "major"}]}'
    assert FileReview.model_validate_json(raw).comments[0].suggestion is None


def test_security_pass_looks_at_changed_lines_and_function_names_not_unchanged_lines():
    def reasons(*args, **kwargs):
        return security_reasons(parse_diff(py_diff(*args, **kwargs))[0])

    assert reasons("def merge(a, b):", "out = a", "out = b") == []
    assert reasons("def merge(a, b):", "out = a", "out = b", kept="token = a.token") == []  # unchanged line
    assert reasons("def merge(a, b):", "verify = True", "verify = False") == ["changes code that mentions verify"]
    assert reasons("def rebuild_auth(self, prep, resp):", "if moved:", "if not moved:") == [
        "changes code that mentions auth"]


def test_security_pass_also_runs_when_the_quick_review_flags_security():
    fd = parse_diff(py_diff("def merge(a, b):", "out = a", "out = b"))[0]
    flagged = json.dumps({"comments": [
        {"file": fd.path, "line": 2, "comment": "Leaks a.", "category": "security", "severity": "major"}]})
    assert security_reasons(fd, review_file(FakeLLM(flagged), PR, fd)) == ["the quick review flagged a security problem"]
    assert security_reasons(fd, review_file(FakeLLM(NO_COMMENTS), PR, fd)) == []


def test_security_pass_thinks_again_only_on_sensitive_files(sample_diff):
    diff = sample_diff + py_diff("def send(self):", "verify = True", "verify = False")
    llm = FakeLLM(NO_COMMENTS)
    plain, sensitive = review_pull(FakeGitHub(diff), llm, 7, pr=PR, security=True).files
    assert llm.thinks == [False, False, True]  # quick review of both files, then thinking on pkg/net.py
    assert (plain.path, plain.escalated, plain.seconds) == ("src/pkg/util.py", [], 1.0)
    assert sensitive.escalated == ["changes code that mentions verify"]
    assert (sensitive.seconds, sensitive.prompt_tokens) == (2.0, 200)  # both passes counted

    llm = FakeLLM(NO_COMMENTS)
    review_pull(FakeGitHub(diff), llm, 7, pr=PR, think=True, security=True)
    assert llm.thinks == [True, True]  # already thinking everywhere: no second pass


def test_thinking_that_runs_out_of_room_is_asked_again_without_thinking(sample_diff):
    fd = parse_diff(sample_diff)[0]
    answer = json.dumps({"comments": [
        {"file": fd.path, "line": 11, "comment": "Aliases a.", "category": "bug", "severity": "major"}]})
    llm = FakeLLM(answer, thinking_answer="")  # like PR #37: thinking filled the context, no answer
    result = review_file(llm, PR, fd, think=True)
    assert llm.thinks == [True, False]
    assert [c.line for c in result.comments] == [11]
    assert result.seconds == 2.0  # the wasted thinking counts too
    assert result.warnings == ["thinking used up the context window (20 tokens) before answering; "
                               "answered again without thinking"]


def test_an_invalid_answer_without_thinking_is_an_error(sample_diff):
    with pytest.raises(RuntimeError, match="isn't valid JSON"):
        review_file(FakeLLM("not json"), PR, parse_diff(sample_diff)[0])
