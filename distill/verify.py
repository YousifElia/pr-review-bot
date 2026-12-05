"""A second look at each planted bug, by the same teacher with thinking on.

Code checks prove that an edit changes the code, but not that it makes the code worse, or that the
comment says what really goes wrong. In pilot 4, 7 of 19 accepted "bugs" were harmless or even
improvements (a `.lower()` on keys that were already lowercase, a cleanup that ran at exit), and
3 more real bugs were explained wrongly. Training on those would teach the student to flag good
changes. So the teacher is asked, in a fresh conversation: for which input do the old and new
code differ, is the new behavior worse, and is the comment right? It sees other lines of the file
that use the same names, which the planting prompt didn't show (e.g. the dict whose keys were
already lowercase).

    .venv\\Scripts\\python -m distill.verify data\\distill\\pilot4   # check a run's accepted bugs again
"""

from __future__ import annotations

import argparse
import ast
import builtins
import json
import keyword
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from distill.edits import IDENTIFIER  # noqa: E402
from prbot.diff import parse_diff, render  # noqa: E402

VERIFY_BUDGET = 3000  # tokens of thinking plus answer; a check cut off there counts as a failed check
TEMPERATURE = 0.5  # greedy decoding sends thinking models into loops more often
MAX_PER_NAME, MAX_RELATED, TOO_COMMON = 6, 50, 25  # related lines: per name, in all; names on more lines are skipped
DEFINITION_LINES = 25  # lines shown of a module- or class-level assignment to a changed name
SKIP_NAMES = set(keyword.kwlist) | set(dir(builtins)) | {"self", "cls"}

VERIFY_SYSTEM = """You check training data for an AI code reviewer. Someone edited one Python function and wrote a review comment saying the edit causes a problem. Often the edit is actually harmless (it behaves the same, or differs in a way nobody would notice) or even an improvement, and often the comment is wrong about what happens. Check both strictly, using only the code you are shown.

You get the function before the edit, the edit as a diff (lines marked - are the original code, which works as its authors intended; lines marked + replace them), other lines of the same file that use the same names, and the comment.

Fields:
- input: a realistic input, call or state for which the edited code behaves differently from the original, or "none" if you can't find one.
- old_behavior: what the original code does for it.
- new_behavior: what the edited code does for it.
- harmful: true only if the edited behavior is worse for callers or users: a wrong result, a crash, lost data, a leak, a weaker check. False if it behaves the same, differs harmlessly, or is better.
- comment_right: true if the comment's main claim about what goes wrong is correct (it may leave out details); false if it describes something that doesn't actually happen.
- problem: one sentence: what is wrong with the edit or the comment, or "none".

Think briefly, then answer."""

SCHEMA = {"type": "object",
          "properties": {"input": {"type": "string"}, "old_behavior": {"type": "string"},
                         "new_behavior": {"type": "string"}, "harmful": {"type": "boolean"},
                         "comment_right": {"type": "boolean"}, "problem": {"type": "string"}},
          "required": ["input", "old_behavior", "new_behavior", "harmful", "comment_right", "problem"]}


BLIND_SYSTEM = """You check edits to Python functions. Someone edited one function. Often such an edit is harmless (it behaves the same, or differs in a way nobody would notice) or even an improvement; sometimes it breaks something. Decide which, using only the code you are shown.

You get the function before the edit, the edit as a diff (lines marked - are the original code, which works as its authors intended; lines marked + replace them), and other lines of the same file that use the same names.

Fields:
- input: a realistic input, call or state for which the edited code behaves differently from the original, or "none" if you can't find one.
- old_behavior: what the original code does for it.
- new_behavior: what the edited code does for it.
- harmful: true only if the edited behavior is worse for callers or users: a wrong result, a crash, lost data, a leak, a weaker check. False if it behaves the same, differs harmlessly, or is better."""

BLIND_SCHEMA = {"type": "object",
                "properties": {k: SCHEMA["properties"][k] for k in ("input", "old_behavior", "new_behavior", "harmful")},
                "required": ["input", "old_behavior", "new_behavior", "harmful"]}


class Failed(Exception):
    """The check says the example is wrong (or couldn't decide); the message says why."""


def changed_names(diff: str) -> list[str]:
    """Identifiers on the diff's - and + lines, in order, without keywords, builtins and self."""
    names: list[str] = []
    for line in diff.splitlines():
        if line[:1] in "+-" and not line.startswith(("+++", "---")):
            for name in IDENTIFIER.findall(line[1:]):
                if name not in SKIP_NAMES and len(name) > 1 and name not in names:
                    names.append(name)
    return names


def _definitions(file_lines: list[str], names: list[str]) -> set[int]:
    """Lines of module- and class-level assignments to the names (up to DEFINITION_LINES each), so
    the check sees e.g. a dict's keys and not just `_ansi_colors = {`."""
    try:
        tree = ast.parse("\n".join(file_lines))
    except SyntaxError:
        return set()
    lines: set[int] = set()
    bodies = [tree.body] + [n.body for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for stmt in (s for body in bodies for s in body):
        targets = (stmt.targets if isinstance(stmt, ast.Assign) else
                   [stmt.target] if isinstance(stmt, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id in names for t in targets):
            lines.update(range(stmt.lineno, min(stmt.end_lineno, stmt.lineno + DEFINITION_LINES - 1) + 1))
    return lines


def related_lines(file_lines: list[str], start: int, end: int, names: list[str]) -> list[int]:
    """1-based numbers of lines outside the function (start..end) that define or use one of the
    names: definitions first, then a few uses per name, skipping names so common that their lines
    say little."""
    picked = {i for i in _definitions(file_lines, names) if not start <= i <= end}
    for name in names:
        word = re.compile(rf"\b{re.escape(name)}\b")
        hits = [i for i, line in enumerate(file_lines, 1) if not start <= i <= end and word.search(line)]
        if len(hits) <= TOO_COMMON:
            picked.update(hits[:MAX_PER_NAME])
    return sorted(picked)[:MAX_RELATED]


def _numbered(file_lines: list[str], numbers) -> str:
    return "\n".join(f"{i:>5} | {file_lines[i - 1].rstrip()[:160]}" for i in numbers)


def check_message(rec: dict, file_lines: list[str], start: int, end: int, with_comment: bool = True) -> str:
    related = related_lines(file_lines, start, end, changed_names(rec["diff"]))
    text = (f"File: {rec['repo_path']}\n\n"
            f"Function before the edit (file line numbers on the left):\n{_numbered(file_lines, range(start, end + 1))}\n\n"
            f"The edit:\n{render(parse_diff(rec['diff'])[0])}\n\n"
            f"Other lines in this file that use the same names:\n{_numbered(file_lines, related) if related else '(none)'}\n")
    return text + (f"\nReview comment on line {rec['comment_line']}:\n{rec['comment']}\n" if with_comment else "")


def blind_check(llm, rec: dict, file_lines: list[str], start: int, end: int, calls: list) -> dict:
    """Is the edit harmful? Asked without thinking and without the comment, which a quick check tends
    to believe: it passed `.lower()` on keys that were already lowercase because the comment said
    "red" would stop matching. Raises Failed if the edit looks harmless."""
    messages = [{"role": "system", "content": BLIND_SYSTEM},
                {"role": "user", "content": check_message(rec, file_lines, start, end, with_comment=False)}]
    call = llm.chat(messages, schema=BLIND_SCHEMA, think=False, temperature=TEMPERATURE, num_predict=1500)
    calls.append(call)
    try:
        verdict = json.loads(call.content)
    except json.JSONDecodeError as exc:
        raise Failed("the blind check didn't answer in JSON") from exc
    if not verdict.get("harmful"):
        raise Failed(f"the blind check found the edit harmless: {verdict.get('new_behavior', '')}"[:300])
    return verdict


def check(llm, rec: dict, file_lines: list[str], start: int, end: int, calls: list, think: bool = True,
          budget: int = VERIFY_BUDGET) -> dict:
    """The teacher's verdict on an accepted bug record; raises Failed unless the edit is harmful and
    the comment right. Every call is added to `calls`. Without thinking, the answer's first fields
    (an input, and what the old and new code do with it) are its only reasoning."""
    messages = [{"role": "system", "content": VERIFY_SYSTEM if think else VERIFY_SYSTEM.replace("Think briefly, then answer.", "").rstrip()},
                {"role": "user", "content": check_message(rec, file_lines, start, end)}]
    call = llm.chat(messages, schema=SCHEMA, think=think, temperature=TEMPERATURE, num_predict=budget)
    calls.append(call)
    try:
        verdict = json.loads(call.content)
    except json.JSONDecodeError as exc:
        why = "ran out of its budget" if call.done_reason == "length" else "didn't answer in JSON"
        raise Failed(f"the check {why}") from exc
    if not verdict.get("harmful"):
        raise Failed(f"the check found the edit harmless: {verdict.get('problem', '')}"[:300])
    if not verdict.get("comment_right"):
        raise Failed(f"the check found the comment wrong: {verdict.get('problem', '')}"[:300])
    return verdict


def main(argv: list[str] | None = None) -> None:
    from distill.plant import TEACHER, read_jsonl
    from distill.sources import SITE_PACKAGES, find_candidates
    from prbot.config import load_settings
    from prbot.llm import Ollama
    from prbot.watcher import keep_awake

    ap = argparse.ArgumentParser(description="Check a run's accepted bugs again (writes checked.jsonl in each folder).")
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--model", default=TEACHER)
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--no-think", dest="think", action="store_false", help="check without thinking")
    ap.add_argument("--budget", type=int, default=VERIFY_BUDGET, help="tokens per check, thinking included")
    ap.add_argument("--out-name", default="checked.jsonl", help="file name for the verdicts in each folder")
    ap.add_argument("--blind", action="store_true", help="only the blind check (no comment, no thinking)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")  # a reason may quote characters the console can't show

    candidates = {c.id: c for c in find_candidates()[0]}
    llm = Ollama(load_settings(require_github=False).ollama_url, args.model, num_ctx=args.num_ctx)
    keep_awake(True)
    try:
        for folder in map(Path, args.folders):
            out = folder / args.out_name
            done = {r["id"] for r in read_jsonl(out)} if out.exists() else set()
            for rec in read_jsonl(folder / "raw.jsonl"):
                if rec["kind"] != "bug" or rec["id"] in done:
                    continue
                c = candidates[rec["id"]]
                file_lines = (SITE_PACKAGES / c.rel_path).read_text(encoding="utf-8").splitlines()
                calls: list = []
                began = time.monotonic()
                row = {"id": rec["id"]}
                try:
                    if args.blind:
                        row["verdict"] = blind_check(llm, rec, file_lines, c.start, c.end, calls)
                    else:
                        row["verdict"] = check(llm, rec, file_lines, c.start, c.end, calls, args.think, args.budget)
                    row["passed"] = True
                except Failed as exc:
                    row["passed"], row["reason"] = False, str(exc)
                    if calls and calls[-1].content:
                        try:
                            row["verdict"] = json.loads(calls[-1].content)
                        except json.JSONDecodeError:
                            pass
                row["seconds"] = round(time.monotonic() - began, 1)
                row["output_tokens"] = sum(x.output_tokens for x in calls)
                with open(out, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{folder.name:8} {rec['id'][:66]:66} {row['seconds']:5.1f} s  "
                      f"{'passed' if row['passed'] else row['reason'][:90]}", flush=True)
    finally:
        keep_awake(False)


if __name__ == "__main__":
    main()
