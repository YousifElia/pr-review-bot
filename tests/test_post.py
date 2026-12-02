from prbot.post import comment_body, review_payload
from prbot.review import Comment, FileResult, PullReview

COMMENT = Comment(file="a.py", line=3, comment="Mutates the caller's dict.", category="bug",
                  severity="major", suggestion="out = dict(a)")


def test_comment_body_has_severity_category_and_fix():
    body = comment_body(COMMENT)
    assert body.startswith("**Major · bug**")
    assert "```python\nout = dict(a)\n```" in body
    assert "```suggestion" not in body  # one-click suggestions come in Phase 3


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
