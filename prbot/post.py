"""Turn a PullReview into one GitHub review: a summary plus inline comments."""

from __future__ import annotations

from .review import SEVERITIES, Comment, PullReview

FOOTER = "<sub>pr-review-bot · local model via Ollama · automated review, can be wrong</sub>"


def comment_body(c: Comment) -> str:
    body = f"**{c.severity.capitalize()} · {c.category}**\n\n{c.comment.strip()}"
    if c.suggestion and c.suggestion.strip():
        # Phase 1 shows the fix as a plain code block. One-click GitHub "suggested changes" come in
        # Phase 3, once we check that a suggestion replaces exactly the lines it's attached to.
        body += f"\n\n**Possible fix:**\n```python\n{c.suggestion.strip()}\n```"
    return f"{body}\n\n{FOOTER}"


def review_payload(review: PullReview, model: str) -> tuple[str, list[dict]]:
    """(summary body, inline comments) ready for GitHub.create_review."""
    counts = {s: sum(1 for c in review.comments if c.severity == s) for s in SEVERITIES}
    breakdown = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    n = len(review.comments)
    files = f"{len(review.files)} file{'s' if len(review.files) != 1 else ''}"
    if n:
        result = f"{n} comment{'s' if n != 1 else ''} ({breakdown}) on {files}."
    else:
        result = f"No problems found in {files}."
    summary = f"**Automated review** of `{review.head_sha[:7]}` by `{model}`, running locally.\n\n{result} Took {review.seconds:.0f} s."
    if review.skipped_files:
        summary += "\n\nNot reviewed (not Python): " + ", ".join(f"`{p}`" for p in review.skipped_files)
    comments = [
        {"path": c.file, "line": c.line, "side": "RIGHT", "body": comment_body(c)}
        for c in review.comments
    ]
    return f"{summary}\n\n{FOOTER}", comments
