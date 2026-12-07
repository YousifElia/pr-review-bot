"""Fixes for the bot's own findings, committed only after a person types "apply".

propose(): for each finding in the PR's latest review (up to 3), ask the model for replacement code
for that one line and check the patched file: it must compile, and every name it adds must exist
(fixcheck.py). A fix that fails gets one more try, with the reason; then a unified diff is built.
Nothing changes on GitHub; the proposal is stored until someone confirms.

apply(): commit the stored proposal to the PR's branch, but only if the branch hasn't moved since
the proposal and the branch lives in this repo (not a fork).

The model never decides to commit. In the chat, the word "apply" is handled by code before the
model sees the message (DECISIONS.md D6).
"""

from __future__ import annotations

import ast
import difflib
import json
import textwrap
from dataclasses import asdict, dataclass

from . import fixcheck
from .github import GitHub, GitHubError
from .llm import Ollama, chat_json
from .store import SEVERITY_RANK, Store, utc_now

MAX_FIXES = 3
FIX_SCHEMA = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}, "replacement": {"type": "string"}},
    "required": ["explanation", "replacement"],
}
FIX_PROMPT = """You fix one problem in a Python file. You get the problem, the code around it with line numbers, and the number of the line to replace (marked with >).

Answer with JSON:
- explanation: one sentence on what your fix changes.
- replacement: the new code for that one line. It may be several lines. Code only: no markdown, no line numbers. Keep the indentation of the original line and change as little as possible.

Use only names that exist. If your code needs something the file may not import, import it in your replacement (an import inside a function is fine)."""
RETRY_PROMPT = "That replacement can't be used: {reasons}. Write the replacement for the same line again, fixing this."


@dataclass
class Fix:
    path: str
    line: int
    problem: str
    explanation: str
    replacement: str
    ok: bool
    reason: str = ""
    retried_because: str = ""  # why the model's first answer was turned down, if it was


def _strip_fences(code: str) -> str:
    lines = code.strip("\n").splitlines()
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines)


def replacement_block(original_line: str, replacement: str) -> str:
    """The replacement re-indented to sit where the original line was (no trailing newline)."""
    indent = original_line[: len(original_line) - len(original_line.lstrip())]
    body = textwrap.dedent(_strip_fences(replacement)).splitlines()
    return "\n".join(indent + line if line.strip() else "" for line in body)


def apply_replacement(text: str, line: int, replacement: str) -> str | None:
    """The file with `line` (1-based) replaced. None unless the result differs and still parses."""
    lines = text.splitlines(keepends=True)
    if not 1 <= line <= len(lines) or not replacement.strip():
        return None
    original = lines[line - 1]
    ending = original[len(original.rstrip("\r\n")):]  # keep the line's own line ending
    block = replacement_block(original.rstrip("\r\n"), replacement)
    new_text = "".join(lines[: line - 1]) + block + ending + "".join(lines[line:])
    if new_text == text:
        return None
    try:
        ast.parse(new_text)
    except SyntaxError:
        return None
    return new_text


def _numbered(text: str, line: int, before: int = 20, after: int = 10) -> str:
    lines = text.splitlines()
    lo, hi = max(1, line - before), min(len(lines), line + after)
    return "\n".join(f"{n:>5}{' >' if n == line else '  '} | {lines[n - 1]}" for n in range(lo, hi + 1))


def reader(gh: GitHub, ref: str) -> fixcheck.ReadFile:
    """The repo's files at `ref`, for the checks (fixes here, review suggestions in jobs.py): None for a
    file that doesn't exist. Cached."""
    cache: dict[str, str | None] = {}

    def read(path: str) -> str | None:
        if path not in cache:
            try:
                cache[path] = gh.get_file(path, ref)[0]
            except GitHubError as exc:
                if exc.status != 404:
                    raise
                cache[path] = None
        return cache[path]
    return read


def _try_fix(llm: Ollama, messages: list[dict], think: bool, text: str, line: int, path: str,
             read: fixcheck.ReadFile) -> tuple[dict, str | None, list[str], str]:
    """Ask for a fix; if it can't be used, ask once more with the reasons.
    Returns (answer, new text or None, reasons it can't be used, why the first answer was turned down)."""
    first_problem = ""
    for attempt in range(2):
        answer, _ = chat_json(llm, messages, FIX_SCHEMA, think)  # asks again without thinking if thinking ran out of room
        new_text = apply_replacement(text, line, answer["replacement"])
        reasons = (["the result didn't parse as Python or changed nothing"] if new_text is None
                   else fixcheck.problems(text, new_text, path, read))
        if not reasons:
            return answer, new_text, [], first_problem
        if attempt == 0:
            first_problem = "; ".join(reasons)
            messages = messages + [{"role": "assistant", "content": json.dumps(answer)},
                                   {"role": "user", "content": RETRY_PROMPT.format(reasons=first_problem)}]
    return answer, None, reasons, first_problem


def propose(gh: GitHub, llm: Ollama, store: Store, number: int, think: bool = True) -> dict:
    """think=True by default: fixes are rare, and without thinking the model wrote fixes that parsed
    but were wrong (see OBSERVATIONS.md)."""
    review = store.latest_review(number)
    if not review or not review["comments"]:
        return {"pr": number, "error": "there are no recorded findings for this PR yet; review it first"}
    pr = gh.pull(number)
    head = pr["head"]["sha"]
    if review["head_sha"] != head:
        return {"pr": number, "error": "the PR has new commits since its last review; review it again first"}

    findings = sorted(review["comments"], key=lambda c: SEVERITY_RANK.get(c["severity"], 9))[:MAX_FIXES]
    read = reader(gh, head)
    files: dict[str, dict] = {}
    fixes: list[Fix] = []
    # Bottom-up within each file, so a multi-line replacement doesn't shift the next target line.
    for c in sorted(findings, key=lambda c: (c["path"], -c["line"])):
        if c["path"] not in files:
            old, blob_sha = gh.get_file(c["path"], head)
            files[c["path"]] = {"old": old, "new": old, "blob_sha": blob_sha}
        f = files[c["path"]]
        messages = [
            {"role": "system", "content": FIX_PROMPT},
            {"role": "user", "content": f"Problem: {c['comment']}\nFile: {c['path']}\nLine to replace: {c['line']}\n"
                                        f"Code around it:\n{_numbered(f['new'], c['line'])}"},
        ]
        answer, new_text, reasons, first_problem = _try_fix(llm, messages, think, f["new"], c["line"], c["path"], read)
        if new_text is not None:
            f["new"] = new_text
        fixes.append(Fix(c["path"], c["line"], c["comment"], answer["explanation"], answer["replacement"],
                         ok=new_text is not None, reason="left out: " + "; ".join(reasons) if reasons else "",
                         retried_because=first_problem))

    changed = {path: f for path, f in files.items() if f["new"] != f["old"]}
    diff = "".join(
        "".join(difflib.unified_diff(f["old"].splitlines(keepends=True), f["new"].splitlines(keepends=True),
                                     fromfile=f"a/{path}", tofile=f"b/{path}", n=2))
        for path, f in changed.items())
    if changed:
        store.set_state(f"proposed_fix:{number}", json.dumps({
            "head_sha": head, "branch": pr["head"]["ref"], "head_repo": pr["head"]["repo"]["full_name"],
            "files": [{"path": p, "blob_sha": f["blob_sha"], "new_text": f["new"]} for p, f in changed.items()],
            "created_at": utc_now(),
        }))
        store.event("fix_proposed", f"Proposed a fix for PR #{number} ({len(changed)} file(s)); "
                                    "waiting for someone to type apply", pr=number)
    return {
        "pr": number,
        "title": review["title"],  # without it the chat model once made up a title for the PR
        "fixes": [asdict(f) for f in fixes],
        "diff": diff,
        "next_step": ("Show the user the diff. It is committed only if they type apply."
                      if changed else "No usable fix came out, so there is nothing to apply."),
    }


def apply(gh: GitHub, store: Store, number: int) -> dict:
    raw = store.get_state(f"proposed_fix:{number}")
    if not raw:
        return {"pr": number, "error": "there is no proposed fix for this PR"}
    proposal = json.loads(raw)
    pr = gh.pull(number)
    if pr["head"]["sha"] != proposal["head_sha"]:
        return {"pr": number, "error": "the PR branch changed since the fix was proposed; ask for a new fix"}
    if proposal["head_repo"] != gh.repo:
        return {"pr": number, "error": "this PR comes from a fork; the bot only commits to branches in its own repo"}
    commits = []
    for f in proposal["files"]:
        _, blob_sha = gh.get_file(f["path"], proposal["branch"])
        if blob_sha != f["blob_sha"]:
            return {"pr": number, "error": f"{f['path']} changed on the branch; ask for a new fix"}
        result = gh.put_file(f["path"], proposal["branch"], f["new_text"], blob_sha,
                             f"Fix review findings in {f['path']} (pr-review-bot, approved in chat)")
        commits.append(result["commit"]["html_url"])
    store.delete_state(f"proposed_fix:{number}")
    # Worded so the chat model can't mistake it for an approved or merged PR (it once said "approved and merged").
    store.event("fix_applied", f"Someone typed apply, so the proposed fix was committed to PR #{number}'s branch "
                               f"({len(commits)} commit(s)); the PR stays open", pr=number)
    return {"pr": number, "commits": commits}
