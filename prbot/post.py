"""Turn a PullReview into one GitHub review: a summary plus inline comments."""

from __future__ import annotations

from . import fixcheck
from .fixer import apply_replacement, replacement_block
from .review import SEVERITIES, Comment, PullReview

FOOTER = "<sub>pr-review-bot · local model via Ollama · automated review, can be wrong</sub>"


def check_suggestions(review: PullReview, read: fixcheck.ReadFile) -> list[str]:
    """Check each suggestion the way the fixer checks a fix (fixcheck.py, D55): put in place of its line
    in the file at the reviewed commit, the file must still compile and every name it adds must exist.
    A suggestion that fails is dropped and its comment is posted without it, so nobody can commit
    code that wouldn't run with one click (D57). On PR #45 the first review's suggested change used
    `CaseInsensitiveDict`, whose import the PR had removed.

    A suggestion that doesn't parse in place (often prose) isn't checked: it's shown as plain text,
    as before. Returns why each suggestion was dropped; the reasons also go to the file's warnings."""
    left_out = []
    for f in review.files:
        for i, c in enumerate(f.comments):
            fix = (c.suggestion or "").strip()
            old = read(c.file) if fix else None
            new = apply_replacement(old, c.line, fix) if old else None
            problems = fixcheck.problems(old, new, c.file, read) if new else []
            if problems:
                f.comments[i] = c.model_copy(update={"suggestion": None})
                f.warnings.append(f"left out the suggested change on line {c.line}: {'; '.join(problems)}")
                left_out.append(f"{c.file}, line {c.line}: {'; '.join(problems)}")
    return left_out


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
