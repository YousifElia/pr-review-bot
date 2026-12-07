"""One review job: review a PR, post it if asked, and record everything in the store.

Used by the watcher (away mode), the chatbot's review tool, and `python -m prbot review N --post`.
"""

from __future__ import annotations

from dataclasses import dataclass

from .fixer import reader
from .github import GitHub
from .llm import Ollama
from .post import check_suggestions, review_payload
from .review import SEVERITIES, PullReview, review_pull
from .store import Store


@dataclass
class JobResult:
    review: PullReview
    url: str | None
    posted: bool

    @property
    def comments(self) -> list[dict]:
        return [c.model_dump() for c in self.review.comments]

    def summary(self) -> dict:
        """What the chatbot gets back from its review tool."""
        return {
            "pr": self.review.number,
            "title": self.review.title,
            "commit": self.review.head_sha[:7],
            "posted": self.posted,
            "url": self.url,
            "seconds": round(self.review.seconds, 1),
            "comments": [{"file": c.file, "line": c.line, "severity": c.severity,
                          "category": c.category, "comment": c.comment} for c in self.review.comments],
        }


def describe_counts(comments: list[dict]) -> str:
    """'2 comments (1 critical, 1 minor)' or 'no problems found'."""
    if not comments:
        return "no problems found"
    counts = {s: sum(1 for c in comments if c["severity"] == s) for s in SEVERITIES}
    breakdown = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    return f"{len(comments)} comment{'s' if len(comments) != 1 else ''} ({breakdown})"


def run_review_job(gh: GitHub, llm: Ollama, store: Store, number: int, post: bool, source: str,
                   pr: dict | None = None, keep_nits: bool = False, retriever=None, think: bool = False,
                   security: bool = False) -> JobResult:
    pr = pr or gh.pull(number)
    head, title = pr["head"]["sha"], pr["title"]
    earlier = store.earlier_findings(number, head)  # what the bot flagged on this PR's older commits (D57)
    review_id = store.start_review(number, head, title, llm.model, source)
    store.event("review_started", f'Started reviewing PR #{number} "{title}" (commit {head[:7]}) with {llm.model}',
                pr=number)
    try:
        review = review_pull(gh, llm, number, keep_nits=keep_nits, pr=pr, retriever=retriever, think=think,
                             security=security, earlier=earlier)
        url = None
        left_out: list[str] = []
        if post:
            read = reader(gh, review.head_sha)  # the repo at the reviewed commit, each file fetched once
            left_out = check_suggestions(review, read)  # drops suggested changes that wouldn't run (D57)
            texts = {c.file: read(c.file) for c in review.comments if c.suggestion}
            body, inline = review_payload(review, llm.model, texts)
            url = gh.create_review(number, review.head_sha, body, inline).get("html_url")
    except Exception as exc:
        store.fail_review(review_id, str(exc))
        store.event("review_failed", f"Reviewing PR #{number} failed: {exc}"[:300], pr=number)
        raise

    result = JobResult(review=review, url=url, posted=post)
    store.finish_review(review_id, result.comments, review.seconds, posted=post, url=url)
    where = "posted on GitHub" if post else "not posted"
    dropped = (f"; left out {len(left_out)} suggested change{'s' if len(left_out) != 1 else ''} that wouldn't run"
               if left_out else "")
    store.event("review_posted" if post else "review_done",
                f'Reviewed PR #{number} "{title}" ({where}): {describe_counts(result.comments)}, '
                f'{review.seconds:.0f} s{dropped}', pr=number)
    return result
