from prbot.post import check_suggestions, comment_body, review_payload
from prbot.review import Comment, FileResult, PullReview

COMMENT = Comment(file="a.py", line=3, comment="Mutates the caller's dict.", category="bug",
                  severity="major", suggestion="out = dict(a)")


def test_comment_body_has_severity_category_and_fix():
    body = comment_body(COMMENT)
    assert body.startswith("**Major · bug**")
    assert "**Possible fix:** out = dict(a)" in body
    assert "```suggestion" not in body  # without the file we can't check it, so no one-click button


def test_suggestions_that_parse_in_place_become_github_suggested_changes():
    file_text = "def f(a):\n    out = a\n    return out\n"
    body = comment_body(COMMENT.model_copy(update={"line": 2}), file_text)
    assert "```suggestion\n    out = dict(a)\n```" in body  # re-indented to match line 2
    prose = COMMENT.model_copy(update={"line": 2, "suggestion": "Copy the dict first."})
    assert "```suggestion" not in comment_body(prose, file_text)


def test_review_payload_comments_on_the_new_side_of_the_diff():
    review = PullReview(
        number=1, title="t", head_sha="abcdef1234",
        files=[FileResult(path="a.py", comments=[COMMENT], dropped=0, seconds=2.0,
                          prompt_tokens=10, output_tokens=5, tokens_per_second=20.0)],
        skipped_files=["README.md"],
    )
    body, comments = review_payload(review, "qwen3:8b")
    assert comments == [{"path": "a.py", "line": 3, "side": "RIGHT", "body": comment_body(COMMENT)}]
    assert "abcdef1" in body and "qwen3:8b" in body and "`README.md`" in body


def test_suggestions_that_fail_the_fix_checks_are_dropped_and_their_comments_kept():
    file_text = "def f(a):\n    out = a\n    return out\n"
    prose = COMMENT.model_copy(update={"line": 1, "suggestion": "Copy the dict first."})  # doesn't parse there
    good = COMMENT.model_copy(update={"line": 2})  # out = dict(a)
    made_up = COMMENT.model_copy(update={"line": 3, "suggestion": "return copy_dict(out)"})
    review = PullReview(number=1, title="t", head_sha="abcdef1234", skipped_files=[], files=[
        FileResult(path="a.py", comments=[prose, good, made_up], dropped=0, seconds=1.0, prompt_tokens=10,
                   output_tokens=5, tokens_per_second=None)])
    [why] = check_suggestions(review, {"a.py": file_text}.get)
    assert why.startswith("a.py, line 3: `copy_dict` isn't defined or imported anywhere in a.py")
    assert [c.suggestion for c in review.comments] == ["Copy the dict first.", "out = dict(a)", None]
    assert [c.comment for c in review.comments] == [COMMENT.comment] * 3
    assert review.files[0].warnings[0].startswith("left out the suggested change on line 3: `copy_dict`")
    bodies = [comment_body(c, file_text) for c in review.comments]
    assert "**Possible fix:** Copy the dict first." in bodies[0]  # prose is still shown as text
    assert "```suggestion" in bodies[1]
    assert "```suggestion" not in bodies[2] and "Possible fix" not in bodies[2]
