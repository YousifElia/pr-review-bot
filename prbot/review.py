"""Review a pull request one file at a time with a local model.

For each changed file:
  1. render its hunks with a line number on every line (diff.render)
  2. build a JSON schema whose `line` field only allows lines GitHub accepts
  3. ask the model; Ollama turns the schema into a grammar, so the answer always parses
  4. validate the answer with pydantic, drop nitpicks, keep one comment per line
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

from .diff import FileDiff, parse_diff, render
from .github import GitHub
from .llm import Ollama, chat_json

SEVERITIES = ["critical", "major", "minor", "nit"]
CATEGORIES = ["bug", "security", "performance", "maintainability", "style"]
MAX_COMMENTS_PER_FILE = 5
MAX_EARLIER_FINDINGS = 10  # per file, in a re-review's prompt (D57)
CHARS_PER_TOKEN = 3.5  # rough average for code; only used to keep prompts inside the context window
RESERVED_FOR_ANSWER = 1500  # tokens left free for the model's reply

# Security pass (Phase 6, D48): a file whose changed lines or enclosing function mention one of these
# gets a second review with thinking on. Thinking explained security bugs better but costs ~6x the
# time, so it's spent only where a mistake leaks credentials or weakens TLS. Matched lowercase.
SECURITY_WORDS = (
    "auth", "password", "passwd", "credential", "token", "secret", "netrc", "cookie",  # credentials
    "proxy", "proxies", "redirect", "https", "tls", "ssl", "cert", "verify",  # transport
    "nonce", "random", "hashlib", "hmac",  # crypto and randomness
    "subprocess", "os.system", "shell=", "eval(", "exec(", "pickle", "os.path", "pathlib",  # code and files
)

SYSTEM_PROMPT = """You are a careful senior Python reviewer. You review one file of a pull request at a time.

Rules:
- Look for real problems that the added lines (+) introduce: bugs, security holes, broken promises made by docstrings or nearby code, performance traps.
- Removed lines (-) show what the code did before. Use them to understand the change; you cannot comment on them.
- Lines starting with '@@' show the nearest function or class definition above that part of the file.
- Related code from the repository's main branch may come before the diff. Use it to understand what the changed code is supposed to do and how it is used; you can only comment on lines of the diff.
- Ignore style, naming and formatting.
- Every comment must use a line number from the left column of the diff.
- If the change is correct, answer {"comments": []}. An empty review is the right answer when nothing is wrong.
- Each comment says what is wrong, why it matters, and how to fix it, in at most three sentences.

Answer with JSON only, in this shape:
{"comments": [{"file": ..., "line": ..., "comment": ..., "category": ..., "severity": ..., "suggestion": optional replacement code for that line (Python code only, no prose)}]}"""


class Comment(BaseModel):
    file: str
    line: int
    comment: str
    category: Literal["bug", "security", "performance", "maintainability", "style"]
    severity: Literal["critical", "major", "minor", "nit"]
    suggestion: str | None = None


class FileReview(BaseModel):
    comments: list[Comment]


def review_schema(fd: FileDiff) -> dict:
    """JSON schema for Ollama's `format` field (DECISIONS.md D5).

    `line` is an enum of the commentable lines, so the model can't cite a line GitHub would
    reject. `comment` comes before `category` and `severity`: the model explains, then labels.
    """
    return {
        "type": "object",
        "properties": {
            "comments": {
                "type": "array",
                "maxItems": MAX_COMMENTS_PER_FILE,
                "items": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "enum": [fd.path]},
                        "line": {"type": "integer", "enum": fd.commentable_lines},
                        "comment": {"type": "string"},
                        "category": {"type": "string", "enum": CATEGORIES},
                        "severity": {"type": "string", "enum": SEVERITIES},
                        "suggestion": {"type": "string"},
                    },
                    "required": ["file", "line", "comment", "category", "severity"],
                },
            }
        },
        "required": ["comments"],
    }


def earlier_findings(path: str, findings: list[dict] | None) -> list[dict]:
    """The findings of the bot's reviews of the PR's older commits (Store.earlier_findings) that are
    about this file: newest review first, a comment repeated word for word only once, at most
    MAX_EARLIER_FINDINGS."""
    kept, seen = [], set()
    for f in findings or []:
        text = " ".join(f["comment"].split())  # one line each in the prompt's list
        if f["path"] == path and text not in seen:
            seen.add(text)
            kept.append({**f, "comment": text})
    return kept[:MAX_EARLIER_FINDINGS]


def earlier_section(findings: list[dict]) -> str:
    """The part of a re-review's prompt that lists what the bot flagged before (D57). On PR #45 a
    re-review, not knowing its own first review, advised undoing the fix of a critical bug.
    Empty without earlier findings: a PR's first review gets exactly the prompt it always did."""
    if not findings:
        return ""
    listed = "\n".join(f"- {f['path']}, line {f['line']} ({f['severity']}, {f['category']}): {f['comment']}"
                       for f in findings)
    return ("Your earlier reviews of this pull request, of older commits, flagged these problems in this file "
            "(the code may have changed since, so the line numbers may have moved):\n"
            f"{listed}\n"
            "Comment on one of them again only if the diff below still has that problem. "
            "Never suggest a change that would bring one of them back.\n\n")


def build_messages(pr: dict, fd: FileDiff, context: str = "", earlier: str = "") -> list[dict]:
    """`earlier` is earlier_section(...) for this file: empty for a PR's first review."""
    description = (pr.get("body") or "(no description)").strip()[:2000]
    related = (f"Related code from the repository's main branch (for reference; you can only comment on the diff):\n"
               f"{context}\n\n" if context else "")
    user = (
        f"Pull request #{pr['number']}: {pr['title']}\n"
        f"Description: {description}\n\n"
        f"{related}"
        f"{earlier}"
        f"File: {fd.path}\n"
        "Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):\n"
        f"{render(fd)}\n"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def estimated_tokens(messages: list[dict]) -> int:
    return int(sum(len(m["content"]) for m in messages) / CHARS_PER_TOKEN)


def split_to_fit(fd: FileDiff, budget_tokens: int, pr: dict) -> list[FileDiff]:
    """Ollama silently cuts prompts longer than the context window, so a big file is reviewed
    in pieces: consecutive hunks are grouped until adding the next one would overflow."""
    groups: list[FileDiff] = []
    current = []
    for hunk in fd.hunks:
        candidate = FileDiff(fd.path, current + [hunk])
        if current and estimated_tokens(build_messages(pr, candidate)) > budget_tokens:
            groups.append(FileDiff(fd.path, current))
            current = [hunk]
        else:
            current.append(hunk)
    if current:
        groups.append(FileDiff(fd.path, current))
    return groups


@dataclass
class FileResult:
    path: str
    comments: list[Comment]
    dropped: int  # "nit" severity or "style" category, dropped unless keep_nits
    seconds: float
    prompt_tokens: int
    output_tokens: int
    tokens_per_second: float | None
    warnings: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)  # names of the related code chunks the model saw
    escalated: list[str] = field(default_factory=list)  # why the security pass reviewed it again (empty: it didn't)
    earlier: list[str] = field(default_factory=list)  # earlier findings the prompt listed, e.g. "line 381 (critical)"


@dataclass
class PullReview:
    number: int
    title: str
    head_sha: str
    files: list[FileResult]
    skipped_files: list[str]

    @property
    def comments(self) -> list[Comment]:
        return [c for f in self.files for c in f.comments]

    @property
    def seconds(self) -> float:
        return sum(f.seconds for f in self.files)


def review_file(llm: Ollama, pr: dict, fd: FileDiff, keep_nits: bool = False, retriever=None,
                think: bool = False, earlier: list[dict] | None = None) -> FileResult:
    context, context_names = retriever.context_for(fd) if retriever else ("", [])
    shown = earlier_findings(fd.path, earlier)
    flagged = earlier_section(shown)
    budget = llm.num_ctx - RESERVED_FOR_ANSWER
    # Related code and earlier findings take their share first. A PR's first review has no earlier
    # findings, so its budget (and its split into parts) is what it always was.
    diff_budget = budget - int(len(context) / CHARS_PER_TOKEN) - int(len(flagged) / CHARS_PER_TOKEN)
    kept: list[Comment] = []
    warnings: list[str] = []
    dropped = prompt_tokens = output_tokens = 0
    seconds = 0.0
    speeds: list[float] = []
    for part in split_to_fit(fd, diff_budget, pr):
        messages = build_messages(pr, part, context, flagged)
        if estimated_tokens(messages) > budget:
            warnings.append("one hunk is bigger than the context window; Ollama will cut the start of the prompt")
        answer, calls = chat_json(llm, messages, review_schema(part), think)
        if len(calls) > 1:
            first = calls[0]
            warnings.append(f"thinking used up the context window ({first.output_tokens} tokens) before answering; "
                            "answered again without thinking" if first.done_reason == "length" else
                            "the answer with thinking wasn't valid JSON; answered again without thinking")
        allowed = set(part.commentable_lines)
        for c in FileReview.model_validate(answer).comments:
            if c.file != fd.path or c.line not in allowed:  # impossible if the grammar held; checked anyway
                warnings.append(f"dropped a comment on line {c.line}: not part of the diff")
            elif (c.severity == "nit" or c.category == "style") and not keep_nits:
                # The prompt says "ignore style", but models don't always listen (see OBSERVATIONS.md),
                # so the code enforces it: the schema's labels let code decide what gets posted.
                dropped += 1
            else:
                kept.append(c)
        for result in calls:
            seconds += result.seconds
            prompt_tokens += result.prompt_tokens
            output_tokens += result.output_tokens
            if result.tokens_per_second:
                speeds.append(result.tokens_per_second)

    # One comment per line is enough: keep the most severe one.
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    best: dict[int, Comment] = {}
    for c in kept:
        if c.line not in best or rank[c.severity] < rank[best[c.line].severity]:
            best[c.line] = c
    return FileResult(
        path=fd.path,
        comments=sorted(best.values(), key=lambda c: c.line),
        dropped=dropped,
        seconds=seconds,
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        tokens_per_second=sum(speeds) / len(speeds) if speeds else None,
        warnings=warnings,
        context=context_names,
        earlier=[f"line {f['line']} ({f['severity']})" for f in shown],
    )


def security_reasons(fd: FileDiff, quick: FileResult | None = None) -> list[str]:
    """Why a file deserves a second review with thinking (an empty list: it doesn't).

    Looks at the changed lines (+ and -) and the function names in the hunk headers, not the
    unchanged context, so a typo fix in sessions.py doesn't count as touching redirects."""
    changed = [h.header for h in fd.hunks] + [ln.text for h in fd.hunks for ln in h.lines if ln.kind != " "]
    text = "\n".join(changed).lower()
    words = [w for w in SECURITY_WORDS if w in text]
    reasons = [f"changes code that mentions {', '.join(words)}"] if words else []
    if quick is not None and any(c.category == "security" for c in quick.comments):
        reasons.append("the quick review flagged a security problem")
    return reasons


def security_pass(llm: Ollama, pr: dict, fd: FileDiff, quick: FileResult, keep_nits: bool = False,
                  retriever=None, earlier: list[dict] | None = None) -> FileResult:
    """Review a security-sensitive file again with thinking on; that review replaces the quick one
    (thinking had fewer false alarms in the eval), and the time of both passes is counted."""
    reasons = security_reasons(fd, quick)
    if not reasons:
        return quick
    careful = review_file(llm, pr, fd, keep_nits, retriever, think=True, earlier=earlier)
    careful.seconds += quick.seconds
    careful.prompt_tokens += quick.prompt_tokens
    careful.output_tokens += quick.output_tokens
    careful.escalated = reasons
    return careful


def review_pull(gh: GitHub, llm: Ollama, number: int, keep_nits: bool = False,
                extensions: tuple[str, ...] = (".py",), pr: dict | None = None, retriever=None,
                think: bool = False, security: bool = False, earlier: list[dict] | None = None) -> PullReview:
    """Review every changed file. think=True thinks on every file; security=True reviews quickly
    first and thinks only on security-sensitive files (the Phase 6 security pass).

    earlier: the findings of the bot's reviews of this PR's older commits (Store.earlier_findings);
    each file's prompt lists the ones about it (D57). None, as in the eval: the prompts don't change."""
    pr = pr or gh.pull(number)  # the watcher already has the PR from its list
    diff_text = gh.pull_diff(number)
    reviewable = parse_diff(diff_text, extensions)
    reviewed_paths = {fd.path for fd in reviewable}
    skipped = [fd.path for fd in parse_diff(diff_text, extensions=()) if fd.path not in reviewed_paths]
    files = []
    for fd in reviewable:
        result = review_file(llm, pr, fd, keep_nits, retriever, think, earlier)
        if security and not think:
            result = security_pass(llm, pr, fd, result, keep_nits, retriever, earlier)
        files.append(result)
    return PullReview(number=number, title=pr["title"], head_sha=pr["head"]["sha"], files=files, skipped_files=skipped)
