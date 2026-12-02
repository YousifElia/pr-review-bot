"""Turn a PullReview into one GitHub review: a summary plus inline comments."""

from __future__ import annotations

from .fixer import apply_replacement, replacement_block
from .review import SEVERITIES, Comment, PullReview

FOOTER = "<sub>pr-review-bot · local model via Ollama · automated review, can be wrong</sub>"


def comment_body(c: Comment, file_text: str | None = None) -> str:
    """`file_text` is the file at the reviewed commit. With it, a suggestion that still parses when
    dropped in place of the commented line becomes a GitHub "suggested change" (one click to apply).
    Anything else is shown as plain text, so a bad suggestion can't be applied by accident."""
    body = f"**{c.severity.capitalize()} · {c.category}**\n\n{c.comment.strip()}"
    fix = (c.suggestion or "").strip()
    if fix:
        lines = file_text.splitlines() if file_text else []
        if file_text and 1 <= c.line <= len(lines) and apply_replacement(file_text, c.line, fix):
            body += f"\n\n```suggestion\n{replacement_block(lines[c.line - 1], fix)}\n```"
        elif "\n" in fix:
            body += f"\n\n**Possible fix:**\n```python\n{fix}\n```"
        else:
            body += f"\n\n**Possible fix:** {fix}"
    return f"{body}\n\n{FOOTER}"


def review_payload(review: PullReview, model: str, files: dict[str, str] | None = None) -> tuple[str, list[dict]]:
    """(summary body, inline comments) ready for GitHub.create_review. `files` maps a path to its
    text at the reviewed commit, for turning valid suggestions into suggested changes."""
    counts = {s: sum(1 for c in review.comments if c.severity == s) for s in SEVERITIES}
    breakdown = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    n = len(review.comments)
    file_count = f"{len(review.files)} file{'s' if len(review.files) != 1 else ''}"
    if n:
        result = f"{n} comment{'s' if n != 1 else ''} ({breakdown}) on {file_count}."
    else:
        result = f"No problems found in {file_count}."
    summary = f"**Automated review** of `{review.head_sha[:7]}` by `{model}`, running locally.\n\n{result} Took {review.seconds:.0f} s."
    if review.skipped_files:
        summary += "\n\nNot reviewed (not Python): " + ", ".join(f"`{p}`" for p in review.skipped_files)
    comments = [
        {"path": c.file, "line": c.line, "side": "RIGHT", "body": comment_body(c, (files or {}).get(c.file))}
        for c in review.comments
    ]
    return f"{summary}\n\n{FOOTER}", comments
