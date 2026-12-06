"""Rewrite the title and description of each kept bug's fix, so the pull request's text can't give the answer away.

    .venv\\Scripts\\python -m distill.retitle data\\distill\\run1 [--limit 5]

distill.plant asks for the fix's title and description in the same answer as the bug, and the
teacher says what they are: in run 1, 95 of the 131 clean_fix titles said "Restore" and no bug
title did. A model can learn "Restore in the title means say nothing" without reading the code.

Here the teacher sees the fix as a pull request of its own, in a fresh conversation: the function
after the change and the diff, plus three bugs' own titles and descriptions as examples of style.
Without them (the first try, fix_texts_v1.jsonl) the fixes came out as plain reports ("X now
returns Y instead of Z") while the bugs read like pitches ("Refactor X to avoid ..."), and a word
counter still told them apart 85% of the time; the eval's clean pull requests are pitches too.
Code rejects text that points back at an earlier version or says something was wrong (TELLS), with
one retry. Every answer is saved as it's made to fix_texts.jsonl in the run folder, and a later
run skips the functions already there. distill.build_dataset uses the accepted ones for the
clean_fix examples; distill.tells measures what the text still gives away.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from distill.plant import (CITES_A_LINE, TEACHER, TEMPERATURE, Reject, _text, read_jsonl,  # noqa: E402
                           wait_for_power)
from distill.sources import SITE_PACKAGES, find_candidates  # noqa: E402

FILE = "fix_texts.jsonl"
MAX_ATTEMPTS = 2  # a rejected answer gets one more try, with the reason
NUM_PREDICT = 400  # a title and two sentences take under 150 tokens; this only stops a runaway
STYLE_EXAMPLES = 3

SYSTEM = """You write pull requests for an AI code reviewer's training data. You get one change to a function in a Python package: the function as it is after the change, and the diff (lines starting with '-' are removed, lines starting with '+' are added). You also get a few pull requests about other code, as examples of style.

Write this change's pull request title and description the way its author presents it on GitHub: what the change is for, pitched like the examples (as a fix, a simplification, a refactor, an optimization or a small feature, whichever fits), in their style and length.
- title: at most 70 characters.
- description: one or two sentences.
- The examples are about other code: take only their style, never their content.
- Don't say the old code was wrong or that the change brings old code back: no words like restore, revert, again, original, previous, bug, wrong, incorrect, broken or inverted."""

SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}, "description": {"type": "string"}},
          "required": ["title", "description"]}

# Words that point back at an earlier version or say something was wrong. Most never appear in a
# bug's own title and description (plant.check_bug keeps those free of WORDS_THAT_NAME_THE_BUG),
# so in a fix's text they would tell the two apart. "back to" alone is allowed: "falls back to".
TELLS = re.compile(
    r"\b(restor\w*|revert\w*|undo|undoes|undone|undid|again|original\w*|previous\w*|formerly|"
    r"(put|puts|bring|brings|brought|change|changes|switch|switches|set|sets) back|regress\w*|reintroduc\w*|"
    r"bugs?|buggy|wrong\w*|incorrect\w*|broken|mistake\w*|mistaken\w*|accident\w*|erroneous\w*|invert\w*|"
    r"vulnerab\w*|insecure|exploit\w*|typos?|oversight)\b", re.IGNORECASE)

FEEDBACK = ("Write the title and description again without that: describe only what the code does after the change "
            "and why that's useful.")


def check_text(answer: dict) -> dict:
    """The answer's title and description, checked, or Reject."""
    fields = {"title": _text(answer, "title", 4, 100), "description": _text(answer, "description", 20, 600)}
    for key, value in fields.items():
        tell = TELLS.search(value)
        if tell:
            raise Reject(f'the {key} says "{tell.group()}", which points at an earlier version or at something wrong')
        if CITES_A_LINE.search(value):
            raise Reject(f"the {key} cites a line number")
    return fields


def function_after(rec: dict, candidates: dict, site: Path = SITE_PACKAGES) -> str | None:
    """The function as the fix leaves it: the package's own code, since the fix undoes the bug.
    None if it can't be found or no longer holds the fix's added lines (the package changed)."""
    c = candidates.get(rec["id"])
    if c is None:
        return None
    func = (site / c.rel_path).read_text(encoding="utf-8").splitlines()[c.start - 1:c.end]
    added = [line[1:].strip() for line in rec["reverse_diff"].splitlines()
             if line.startswith("+") and not line.startswith("+++") and line[1:].strip()]
    body = {line.strip() for line in func}
    return "\n".join(func) if all(a in body for a in added) else None


def style_examples(rec: dict, bugs: list[dict], n: int = STYLE_EXAMPLES) -> list[dict]:
    """Other bugs' own pull requests, the style the fix's text should match. Seeded by the fix's id,
    so a resumed run shows the same ones."""
    others = [b for b in bugs if b["id"] != rec["id"]]
    return random.Random(f"style:{rec['id']}").sample(others, min(n, len(others)))


def user_message(rec: dict, function: str | None, examples: list[dict] = ()) -> str:
    diff = rec["reverse_diff"]
    diff = diff[diff.index("@@"):] if "@@" in diff else diff  # from the first hunk: no git header lines
    style = "".join(f"{i}. Title: {e['title']}\n   Description: {e['description'] or '(none)'}\n"
                    for i, e in enumerate(examples, 1))
    style = f"Pull requests about other code (for their style only):\n{style}\n" if style else ""
    shown = f"The function after the change:\n```python\n{function}\n```\n\n" if function else ""
    return f"{style}File: {rec['repo_path']}\n\n{shown}The diff:\n```diff\n{diff.rstrip()}\n```\n"


def rewrite(llm, rec: dict, function: str | None, examples: list[dict] = ()) -> dict:
    """One fix: ask, check, and return the record to save (accepted or not)."""
    out = {"id": rec["id"], "model": llm.model, "function_shown": function is not None,
           "style_from": [e["id"] for e in examples]}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": user_message(rec, function, examples)}]
    began = time.monotonic()
    calls = []
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            out["attempts"] = attempt
            call = llm.chat(messages, schema=SCHEMA, think=False, temperature=TEMPERATURE, num_predict=NUM_PREDICT)
            calls.append(call)
            try:
                answer = json.loads(call.content)
            except json.JSONDecodeError as exc:
                raise Reject(f"the answer isn't valid JSON (done_reason {call.done_reason!r})") from exc
            try:
                out.update(check_text(answer))
                break
            except Reject as exc:
                if attempt == MAX_ATTEMPTS:
                    raise
                out["first_reason"] = str(exc)
                messages = messages + [{"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
                                       {"role": "user", "content": f"That can't be used: {exc}. {FEEDBACK}"}]
        out["accepted"] = True
    except Reject as exc:
        out["accepted"] = False
        out["reason"] = str(exc)
    except Exception as exc:  # a timeout or an Ollama error loses one fix, not the run
        out["accepted"] = False
        out["reason"] = f"error: {type(exc).__name__}: {str(exc)[:200]}"
    out["seconds"] = round(time.monotonic() - began, 1)
    out["output_tokens"] = sum(x.output_tokens for x in calls)
    out["prompt_tokens"] = sum(x.prompt_tokens for x in calls)
    out["made"] = datetime.now().isoformat(timespec="seconds")
    return out


def kept_bugs(folder: Path) -> list[dict]:
    """The bugs among the first record per function in raw.jsonl, as distill.build_dataset keeps them."""
    seen, bugs = set(), []
    for rec in read_jsonl(folder / "raw.jsonl"):
        if rec["id"] not in seen:
            seen.add(rec["id"])
            if rec["kind"] == "bug":
                bugs.append(rec)
    return bugs


def load_fix_texts(folder: Path, name: str = FILE) -> dict[str, dict] | None:
    """The accepted rewrites in a run folder, by function id; None if the folder has none at all."""
    path = folder / name
    if not path.exists():
        return None
    return {r["id"]: r for r in read_jsonl(path) if r.get("accepted")}


def main(argv: list[str] | None = None) -> None:
    from prbot.config import load_settings
    from prbot.llm import Ollama
    from prbot.watcher import keep_awake

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="a run folder with raw.jsonl from distill.plant")
    ap.add_argument("--limit", type=int, help="rewrite at most this many now (a trial)")
    ap.add_argument("--model", default=TEACHER)
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--allow-battery", action="store_true",
                    help="keep going on battery (by default the run pauses until the charger is back)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")

    folder = Path(args.folder) if Path(args.folder).is_absolute() else ROOT / args.folder
    out = folder / FILE
    done = {r["id"] for r in read_jsonl(out)} if out.exists() else set()
    bugs = kept_bugs(folder)
    todo = [r for r in bugs if r["id"] not in done][:args.limit]
    print(f"{len(bugs)} kept bugs, {len(done)} already rewritten, {len(todo)} to do now", flush=True)
    if not todo:
        return
    candidates = {c.id: c for c in find_candidates()[0]}
    llm = Ollama(load_settings(require_github=False).ollama_url, args.model, num_ctx=args.num_ctx)
    accepted = 0
    began = time.monotonic()
    waited = 0.0
    keep_awake(True)
    try:
        for i, rec in enumerate(todo, 1):
            waited += wait_for_power(args.allow_battery)
            result = rewrite(llm, rec, function_after(rec, candidates), style_examples(rec, bugs))
            with open(out, "a", encoding="utf-8") as f:
                f.write(json.dumps(result, ensure_ascii=False) + "\n")
            accepted += result["accepted"]
            verdict = f"ok: {result['title']}" if result["accepted"] else f"rejected: {result['reason']}"
            print(f"[{i}/{len(todo)}] {rec['id'][:60]:60} {result['seconds']:5.1f} s  {verdict}", flush=True)
    finally:
        keep_awake(False)
    elapsed = time.monotonic() - began - waited
    print(f"\n{accepted}/{len(todo)} accepted in {elapsed / 60:.1f} min ({elapsed / len(todo):.1f} s each)")


if __name__ == "__main__":
    main()
