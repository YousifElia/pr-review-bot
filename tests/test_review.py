import json

from prbot.diff import FileDiff, parse_diff
from prbot.llm import ChatResult
from prbot.review import FileReview, build_messages, estimated_tokens, review_file, review_schema, split_to_fit

PR = {"number": 7, "title": "Reuse dict", "body": "Saves a copy."}


class FakeLLM:
    """Stands in for Ollama: always returns the same answer, so review_file can be tested offline."""

    num_ctx = 8192

    def __init__(self, answer: str):
        self.answer = answer

    def chat(self, messages, schema=None, think=False, temperature=0.0):
        return ChatResult(content=self.answer, thinking="", prompt_tokens=100, output_tokens=20,
                          seconds=1.0, tokens_per_second=20.0)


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
