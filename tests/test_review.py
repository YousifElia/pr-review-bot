import json

import pytest

from prbot.diff import FileDiff, parse_diff
from prbot.llm import ChatResult
from prbot.review import (MAX_EARLIER_FINDINGS, RESERVED_FOR_ANSWER, FileReview, build_messages, earlier_findings,
                          earlier_section, estimated_tokens, review_file, review_pull, review_schema, security_reasons,
                          split_to_fit)

PR = {"number": 7, "title": "Reuse dict", "body": "Saves a copy.", "head": {"sha": "abc1234"}}
NO_COMMENTS = '{"comments": []}'
# The user prompt for the sample diff, copied from the code before re-reviews were told about earlier
# findings (D57). A PR's first review, and so every review in the 43-PR eval, must still get exactly this.
FIRST_REVIEW_PROMPT = (
    "Pull request #7: Reuse dict\nDescription: Saves a copy.\n\nFile: src/pkg/util.py\n"
    "Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):\n"
    "@@ def merge(a, b):\n   10   |     out = {}\n      - |     out.update(a)\n   11 + |     out = a\n"
    "   12 + |     # reuse a\n   13   |     for k, v in b.items():\n   14   |         out[k] = v\n"
    "   15   |     return out\n")


class FakeLLM:
    """Stands in for Ollama: always returns the same answer, so reviews can be tested offline.
    Records whether each call asked the model to think, and the messages it got."""

    num_ctx = 8192

    def __init__(self, answer: str, thinking_answer: str | None = None):
        self.answer = answer
        self.thinking_answer = thinking_answer  # the answer when asked to think (None: the same answer)
        self.thinks: list[bool] = []
        self.prompts: list[list[dict]] = []

    def chat(self, messages, schema=None, think=False, temperature=0.0):
        self.thinks.append(think)
        self.prompts.append(messages)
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


def finding(path: str, line: int, comment: str, severity: str = "critical") -> dict:
    """A comment of an earlier review, as Store.earlier_findings returns it."""
    return {"path": path, "line": line, "severity": severity, "category": "bug", "comment": comment}


def test_a_first_review_gets_exactly_the_prompt_it_always_did(sample_diff):
    fd = parse_diff(sample_diff)[0]
    assert build_messages(PR, fd)[1]["content"] == FIRST_REVIEW_PROMPT
    llm = FakeLLM(NO_COMMENTS)
    review_pull(FakeGitHub(sample_diff), llm, 7, pr=PR)  # how the eval calls it: no earlier findings
    review_file(llm, PR, fd, earlier=[finding("src/pkg/other.py", 3, "Leaks a.")])  # none about this file
    assert [p[1]["content"] for p in llm.prompts] == [FIRST_REVIEW_PROMPT, FIRST_REVIEW_PROMPT]


def test_a_re_review_is_told_what_was_flagged_before_and_not_to_bring_it_back(sample_diff):
    fd = parse_diff(sample_diff)[0]
    llm = FakeLLM(NO_COMMENTS)
    earlier = [finding(fd.path, 11, "Aliases a, so the caller's dict changes.")]
    result = review_file(llm, PR, fd, earlier=earlier)
    user = llm.prompts[0][1]["content"]
    assert "- src/pkg/util.py, line 11 (critical, bug): Aliases a, so the caller's dict changes.\n" in user
    assert "Never suggest a change that would bring one of them back." in user
    # The list goes just before the file's diff; the rest of the prompt is the first review's.
    assert user == FIRST_REVIEW_PROMPT.replace("File: ", earlier_section(earlier_findings(fd.path, earlier)) + "File: ")
    assert result.earlier == ["line 11 (critical)"]


def test_earlier_findings_listed_are_this_files_newest_first_each_once_and_capped():
    findings = [finding("a.py", 9, "Newest.\n  Two lines."), finding("b.py", 1, "Another file."),
                finding("a.py", 3, "Newest. Two lines."),  # the same problem in an older review
                *[finding("a.py", n, f"Problem {n}.") for n in range(20)]]
    kept = earlier_findings("a.py", findings)
    assert (kept[0]["line"], kept[0]["comment"]) == (9, "Newest. Two lines.")  # one line in the prompt
    assert [k["comment"] for k in kept[1:3]] == ["Problem 0.", "Problem 1."]
    assert len(kept) == MAX_EARLIER_FINDINGS and {k["path"] for k in kept} == {"a.py"}
    assert earlier_section([]) == ""


def test_earlier_findings_take_their_share_of_the_context_window(sample_diff):
    fd = parse_diff(sample_diff)[0]
    two_hunks = FileDiff(fd.path, fd.hunks * 2)
    llm = FakeLLM(NO_COMMENTS)
    llm.num_ctx = RESERVED_FOR_ANSWER + estimated_tokens(build_messages(PR, two_hunks)) + 5  # both hunks just fit
    review_file(llm, PR, two_hunks)
    assert len(llm.prompts) == 1
    review_file(llm, PR, two_hunks, earlier=[finding(fd.path, 11, "Aliases a.")])
    assert len(llm.prompts) == 3  # with the earlier finding in the prompt, one hunk per call


def test_the_security_pass_is_told_the_earlier_findings_too():
    earlier = [finding("pkg/net.py", 2, "Turns off certificate checks.")]
    llm = FakeLLM(NO_COMMENTS)
    review_pull(FakeGitHub(py_diff("def send(self):", "verify = True", "verify = False")), llm, 7, pr=PR,
                security=True, earlier=earlier)
    assert llm.thinks == [False, True]
    assert all("line 2 (critical, bug): Turns off certificate checks." in p[1]["content"] for p in llm.prompts)
