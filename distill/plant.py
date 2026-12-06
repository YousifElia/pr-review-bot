"""Ask a teacher model to add a realistic bug (or make a harmless edit) to a function from another
package, and keep the answer only if code can check it.

    .venv\\Scripts\\python -m distill.plant --jobs 30 --out data\\distill\\pilot
    .venv\\Scripts\\python -m distill.plant --jobs 1300 --out data\\distill\\run1   # carries on if stopped

Why plant bugs instead of asking the teacher to review diffs: the teacher made the change, so the
bug's line and its fix are known for certain, and the clean examples are checked by code (the syntax
trees match). A teacher reviewing diffs would pass on its own mistakes.

Every answer is saved as it's made: accepted ones to raw.jsonl, the rest to rejected.jsonl with the
reason. Each function is tried once; a later run skips every function already in either file.
"""

from __future__ import annotations

import argparse
import ast
import json
import random
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from distill.edits import (code_lines, equivalent, git_diff, invented_names, numbered,  # noqa: E402
                           only_strings_differ, replace_lines)
from distill import verify  # noqa: E402
from distill.sources import SITE_PACKAGES, Candidate, find_candidates, pick  # noqa: E402
from prbot.diff import parse_diff  # noqa: E402

TEACHER = "mimo-v2.6:9b-q4_K_M"  # the best explainer in the bake-off (D4) that fits this laptop
TEMPERATURE = 0.5  # some variety between answers; the grammar keeps every answer valid JSON
REFACTOR_SHARE = 0.25  # share of functions that get a harmless edit instead of a bug
SECURITY_SHARE = 0.65  # share of security-flavoured functions that get a security bug
MAX_BUG_LINES = 4  # lines a bug may change (removed and added, each), as the diff shows them
MAX_BUG_RANGE = 8  # lines the teacher may pick to replace (some of them come back unchanged)
MAX_REFACTOR_LINES = 12  # a rename has to cover every use of the name
MAX_ATTEMPTS = 2  # a rejected answer gets one more try, with the reason as feedback
THINK_BUDGET = 2500  # tokens of thinking plus answer (~70 s); every bug answer judged right in pilot 4 used under 1,900
ANSWER_BUDGET = 1500  # without thinking: an answer is 250-500 tokens, so this only stops a runaway

# Kinds of bugs, rotated so the teacher doesn't plant the same few. General classes only: none is
# taken from the eval set's bugs.
BUG_KINDS = [
    "an off-by-one or wrong boundary (an index, a slice, a range, < instead of <=)",
    "an inverted or wrong condition",
    "a wrong boolean operator or precedence (and/or, a misplaced not, `is` instead of ==)",
    "the wrong variable, attribute or argument used",
    "arguments passed in the wrong order, or one left out so a default is used",
    "a wrong default value",
    "None, an empty value or a missing key not handled",
    "a shared or caller-owned object mutated (a default argument, a dict or list that was passed in)",
    "an exception swallowed, the wrong exception caught, or an error path that returns a wrong value",
    "a resource (file, socket, lock, connection) not closed or released on some path",
    "bytes and str, or int and float, mixed up",
    "a loop that stops early, skips items, or changes what it iterates over",
    "a cached value that goes stale, or is shared when it shouldn't be",
    "the wrong value returned, or a call's result dropped",
    "a valid but unusual input sent down the wrong branch (case, whitespace, zero, an empty string)",
]
SECURITY_KINDS = [
    "a secret (password, token, cookie, auth header, API key) sent or kept where it shouldn't be, or written to a log or error message",
    "a certificate, hostname or signature check weakened or skipped",
    "a secret compared with == instead of a constant-time comparison",
    "a path check that lets a user-supplied path escape its directory",
    "user input put into HTML, a header, a URL or a shell command without escaping or validation",
    "random values used for security (tokens, nonces, ids) made predictable",
    "an insecure default (a check off by default, allow-all instead of deny)",
    "a limit removed or loosened (size, count, depth, time), allowing resource exhaustion",
    "a value controlled by the client or the remote side trusted without checking",
    "untrusted data parsed or loaded unsafely",
]
REFACTOR_KINDS = [
    "rename one local variable to a clearer name, changing every place it is used",
    "improve, correct or add a code comment",
    "improve or correct the docstring, or add a short one if there is none",
]

BUG_SYSTEM = """You create training data for an AI code reviewer. You get one Python function from an open-source package, with line numbers on the left. Edit 1 to 4 consecutive lines so the function gets a realistic bug, the kind a careful reviewer should catch in a pull request. Then write the review comment that reviewer would leave, and the pull request title and description its author would write.

The bug:
- changes what the function does for some realistic input: a wrong result, a crash, lost data, a leak, or a weaker check. Not a syntax error, not a typo in a message or log text, not a change to comments, docstrings or names only;
- looks like an honest edit: a simplification, a refactor, an optimization or a small feature that went wrong, in the code's own style;
- is of the kind the user asks for if that fits the function; otherwise pick another kind that fits.

Fields:
- idea: one sentence: the bug, and which input or caller it breaks.
- start, end: the first and last line number (left column) of the lines you replace.
- old_code: those lines exactly as they are now, without line numbers.
- new_code: the lines that replace them, indented like the code, without line numbers. They must differ from old_code: your change is what causes the bug.
- comment: the reviewer's comment on the changed code, written to the author: what is wrong, why it matters (which input or caller breaks), and how to fix it, in at most three sentences. Never say the bug was planted, added on purpose, or part of training data.
- category: "security" if the bug can leak a secret, weaken a security check or let an attacker in; otherwise "bug".
- severity: "critical" for security holes and data loss, "major" for wrong results or crashes in normal use, "minor" for rare edge cases.
- title, description: the pull request as its author presents it (what the change is for). They must not mention or hint at the bug.
- fix_title, fix_description: a later pull request that restores the correct code: what it fixes and why, in one or two sentences.

Think briefly: choose the bug, check that the new code really behaves differently and that your comment describes what actually goes wrong, then answer."""

REFACTOR_SYSTEM = """You create training data for an AI code reviewer. You get one Python function from an open-source package, with line numbers on the left. Make a small edit that keeps the behavior exactly the same: the kind of pull request a reviewer approves without comments.

Rules:
- Make the kind of edit the user asks for. Edit 1 to 12 consecutive lines.
- A renamed local variable must be renamed everywhere it is used, so only rename one whose uses all fall inside the lines you replace. Never rename a parameter, an attribute, a global or anything used outside the function, and never pick a name the function already uses.
- Change nothing else: no logic, no strings other than comments and docstrings, no type hints, no reformatting of other code.

Fields:
- idea: one sentence: the edit.
- start, end: the first and last line number (left column) of the lines you replace.
- old_code: those lines exactly as they are now, without line numbers.
- new_code: the lines that replace them, indented like the code, without line numbers.
- title, description: the pull request as its author presents it, in one or two sentences.

Think briefly, then answer."""

WORDS_THAT_GIVE_IT_AWAY = re.compile(
    r"\b(plant\w*|intentional\w*|deliberate\w*|on purpose|sabotag\w*|training data|"
    r"introduc\w* (a |an )?(subtle )?bug)", re.IGNORECASE)
CITES_A_LINE = re.compile(r"\blines? \d+", re.IGNORECASE)
CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")  # all but tab and newline
WORDS_THAT_NAME_THE_BUG = re.compile(r"\b(bug|bugs|buggy|vulnerab\w*|insecure|exploit\w*|regression)\b", re.IGNORECASE)


class Reject(Exception):
    """The teacher's answer can't be used; the message says why."""


def _schema(n: int, fields: dict) -> dict:
    lines = {"type": "integer", "enum": list(range(1, n + 1))}
    props = {"idea": {"type": "string"}, "start": lines, "end": lines, "old_code": {"type": "string"},
             "new_code": {"type": "string"}, **fields}
    return {"type": "object", "properties": props, "required": list(props)}


def bug_schema(n: int) -> dict:
    text = {"type": "string"}
    return _schema(n, {"comment": text, "category": {"type": "string", "enum": ["bug", "security"]},
                       "severity": {"type": "string", "enum": ["critical", "major", "minor"]},
                       "title": text, "description": text, "fix_title": text, "fix_description": text})


def refactor_schema(n: int) -> dict:
    return _schema(n, {"title": {"type": "string"}, "description": {"type": "string"}})


def task_for(c: Candidate) -> dict:
    """What to ask about this function. Seeded by its id, so a resumed run asks the same thing."""
    rng = random.Random(f"task:{c.id}")
    if rng.random() < REFACTOR_SHARE:
        return {"kind": "refactor", "ask": rng.choice(REFACTOR_KINDS)}
    if c.security and rng.random() < SECURITY_SHARE:
        return {"kind": "bug", "security": True, "ask": rng.choice(SECURITY_KINDS)}
    return {"kind": "bug", "security": False, "ask": rng.choice(BUG_KINDS)}


def repo_path_for(c: Candidate) -> str:
    """The path shown in the diff: half get a src/ layout, as many repos (and requests) use."""
    return ("src/" if random.Random(f"path:{c.id}").random() < 0.5 else "") + c.rel_path


def user_message(repo_path: str, task: dict, func_lines: list[str]) -> str:
    what = "Kind of bug to add" if task["kind"] == "bug" else "Kind of edit to make"
    return f"File: {repo_path}\n{what}: {task['ask']}\n\nFunction:\n{numbered(func_lines)}\n"


def _text(answer: dict, key: str, low: int, high: int) -> str:
    """The answer's text field, checked, with control characters written out (`\\r`, `\\x85`): a
    teacher that meant the text `'\\r\\n'` in a comment wrote a real line break."""
    value = CONTROL.sub(lambda m: m.group().encode("unicode_escape").decode("ascii"), str(answer.get(key, ""))).strip()
    if not low <= len(value) <= high:
        raise Reject(f"{key} has {len(value)} characters (allowed {low}-{high})")
    if WORDS_THAT_GIVE_IT_AWAY.search(value):
        raise Reject(f"{key} says the change was made on purpose")
    return value


def _edit(answer: dict, c: Candidate, file_lines: list[str], max_lines: int) -> tuple[list[str], list[str], list[str]]:
    """(function before, function after, file after) for the answer's edit."""
    start, end = int(answer["start"]), int(answer["end"])
    if end < start:
        raise Reject("end is before start")
    if end - start + 1 > max_lines:
        raise Reject(f"replaces {end - start + 1} lines (at most {max_lines})")
    func = file_lines[c.start - 1:c.end]
    if end > len(func):
        raise Reject(f"lines {start}-{end} are outside the function (1-{len(func)})")
    if code_lines(str(answer.get("old_code", ""))) != code_lines("\n".join(func[start - 1:end])):
        raise Reject(f"old_code isn't lines {start}-{end} as they are now")
    try:
        new_func = replace_lines(func, start, end, str(answer.get("new_code", "")))
    except ValueError as exc:
        raise Reject(str(exc)) from exc
    inserted = new_func[start - 1:len(new_func) - (len(func) - end)]
    if len(inserted) > max_lines + 2:
        raise Reject("the new code is much longer than the lines it replaces")
    # A model that copies one line too many duplicates a neighbour: the result often still parses.
    if inserted and end < len(func) and inserted[-1].strip() and inserted[-1].strip() == func[end].strip():
        raise Reject("the new code repeats the line after the lines it replaces")
    if inserted and start > 1 and inserted[0].strip() and inserted[0].strip() == func[start - 2].strip():
        raise Reject("the new code repeats the line before the lines it replaces")
    new_file = file_lines[:c.start - 1] + new_func + file_lines[c.end:]
    try:
        ast.parse("\n".join(new_file))
    except SyntaxError as exc:
        raise Reject(f"the edited file doesn't parse ({exc.msg})") from exc
    return func, new_func, new_file


def _single_hunk(diff: str):
    files = parse_diff(diff)
    if len(files) != 1 or len(files[0].hunks) != 1:
        raise Reject("the diff isn't one hunk in one file")
    return files[0]


def check_bug(answer: dict, c: Candidate, file_lines: list[str], repo_path: str) -> dict:
    """The accepted record's fields for a bug answer, or Reject."""
    if code_lines(str(answer.get("new_code", ""))) == code_lines(str(answer.get("old_code", ""))):
        raise Reject("new_code is the same as old_code, so nothing changes")
    func, new_func, new_file = _edit(answer, c, file_lines, MAX_BUG_RANGE)
    before, after = "\n".join(func), "\n".join(new_func)
    if equivalent(before, after):
        raise Reject("behaves the same as before (only comments, names or layout changed)")
    if only_strings_differ(before, after):
        raise Reject("only the text of a string changed")
    invented = invented_names("\n".join(file_lines), after)
    if invented:
        raise Reject(f"the new code uses {', '.join(invented)}, which this file never mentions, so it would crash "
                     f"(NameError, AttributeError) or set something nothing reads (use only names the file already has)")
    if CITES_A_LINE.search(str(answer.get("comment", ""))):
        raise Reject("the comment cites a line number (the teacher's numbering, not the file's)")
    fields = {
        "comment": _text(answer, "comment", 30, 700),
        "title": _text(answer, "title", 4, 120),
        "description": _text(answer, "description", 0, 800),
        "fix_title": _text(answer, "fix_title", 4, 120),
        "fix_description": _text(answer, "fix_description", 0, 800),
    }
    for key in ("title", "description"):
        if WORDS_THAT_NAME_THE_BUG.search(fields[key]):
            raise Reject(f"the pull request's {key} gives the bug away")
    diff = git_diff(repo_path, file_lines, new_file)
    fd = _single_hunk(diff)
    if not fd.added_lines:
        raise Reject("the edit only removes lines (a comment needs an added line)")
    removed = [ln for ln in fd.hunks[0].lines if ln.kind == "-"]
    added = [ln for ln in fd.hunks[0].lines if ln.kind == "+"]
    if len(removed) > MAX_BUG_LINES or len(added) > MAX_BUG_LINES:
        raise Reject(f"changes {len(removed)} lines into {len(added)} (at most {MAX_BUG_LINES} each)")
    reverse = git_diff(repo_path, new_file, file_lines)
    _single_hunk(reverse)
    return {
        **fields,
        "category": answer["category"],
        "severity": answer["severity"],
        "diff": diff,
        "reverse_diff": reverse,
        "comment_line": fd.added_lines[0],  # the first changed line of the new code
        # A one-line change gets the old line back as its suggested fix; longer ones get none, since
        # a suggestion replaces a single line.
        "suggestion": removed[0].text.strip() if len(removed) == 1 and len(added) == 1 else None,
    }


def check_refactor(answer: dict, c: Candidate, file_lines: list[str], repo_path: str) -> dict:
    func, new_func, new_file = _edit(answer, c, file_lines, MAX_REFACTOR_LINES)
    if [x.strip() for x in func] == [x.strip() for x in new_func]:
        raise Reject("nothing visible changed")
    if not equivalent("\n".join(func), "\n".join(new_func)):
        raise Reject("changes behavior (the code differs, not just comments, docstrings or a local name)")
    fields = {"title": _text(answer, "title", 4, 120), "description": _text(answer, "description", 0, 800)}
    diff = git_diff(repo_path, file_lines, new_file)
    _single_hunk(diff)
    return {**fields, "diff": diff}


FEEDBACK = {
    "bug": "old_code must be lines start to end exactly as they are now, and new_code must change them so the bug really happens.",
    "refactor": "old_code must be lines start to end exactly as they are now, and new_code may change only comments, "
                "docstrings or the name of one local variable (in every place it is used).",
}


SALVAGE = ("You ran out of thinking time. Your notes so far are below: answer now, from them, keeping to every "
           "rule above.\n\n<notes>\n{notes}\n</notes>")


def _ask(llm, messages: list[dict], schema: dict, think: bool, calls: list, salvage: bool = False) -> tuple[dict, bool]:
    """(answer, salvaged); every call made is added to `calls`, so a rejected answer's time and
    tokens are still counted.

    With thinking, generation stops at THINK_BUDGET tokens and a cut-off answer is rejected. With
    salvage, it is asked for again without thinking but with the notes it had made so far
    (salvaged=True). Pilot 4 tried that: 12 of 14 such answers passed the code checks, but only 1
    explained its bug correctly and 7 weren't bugs at all, while answers that finished thinking in
    time were mostly right (D53)."""
    call = llm.chat(messages, schema=schema, think=think, temperature=TEMPERATURE,
                    num_predict=THINK_BUDGET if think else ANSWER_BUDGET)
    calls.append(call)
    salvaged = False
    if salvage and think and call.done_reason == "length" and not _is_json(call.content) and call.thinking.strip():
        notes = SALVAGE.format(notes=call.thinking.strip())
        retry = messages[:-1] + [{"role": "user", "content": f"{messages[-1]['content']}\n\n{notes}"}]
        call = llm.chat(retry, schema=schema, think=False, temperature=TEMPERATURE, num_predict=ANSWER_BUDGET)
        calls.append(call)
        salvaged = True
    try:
        answer = json.loads(call.content)
    except json.JSONDecodeError as exc:
        if salvaged:
            why = f"written from its notes isn't valid JSON (done_reason {call.done_reason!r})"
        elif call.done_reason == "length":
            why = f"ran out of its {THINK_BUDGET if think else ANSWER_BUDGET}-token budget"
        else:
            why = f"isn't valid JSON (done_reason {call.done_reason!r})"
        raise Reject(f"the answer {why}") from exc
    return answer, salvaged


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except json.JSONDecodeError:
        return False


def run_job(llm, c: Candidate, think: bool, site: Path = SITE_PACKAGES, check_again: bool = True,
            salvage: bool = False) -> dict:
    """One function: ask, check, and return the record to save (accepted or rejected). With
    check_again, a bug that passes the code checks is also shown to the teacher in a fresh
    conversation, without the comment, and kept only if the edit looks harmful (verify.blind_check)."""
    task = task_for(c)
    repo_path = repo_path_for(c)
    record = {"id": c.id, "kind": task["kind"], "task": task, "package": c.package, "rel_path": c.rel_path,
              "repo_path": repo_path, "qualname": c.qualname, "security_function": c.security,
              "model": llm.model, "think": think,
              "config": {"think_budget": THINK_BUDGET if think else None, "salvage": salvage,
                         "check": "blind" if check_again else None}}
    file_lines = (site / c.rel_path).read_text(encoding="utf-8").splitlines()
    func = file_lines[c.start - 1:c.end]
    is_bug = task["kind"] == "bug"
    check = check_bug if is_bug else check_refactor
    schema = (bug_schema if is_bug else refactor_schema)(len(func))
    messages = [{"role": "system", "content": BUG_SYSTEM if is_bug else REFACTOR_SYSTEM},
                {"role": "user", "content": user_message(repo_path, task, func)}]
    began = time.monotonic()
    calls = []
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            record["attempts"] = attempt
            answer, salvaged = _ask(llm, messages, schema, think, calls, salvage)
            record["answer"] = answer
            record["salvaged"] = salvaged
            try:
                record.update(check(answer, c, file_lines, repo_path))
                break
            except Reject as exc:
                if attempt == MAX_ATTEMPTS:
                    raise
                # One more try, with the reason: most rejected answers are near misses (D52).
                record["first_reason"] = str(exc)
                messages = messages + [
                    {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
                    {"role": "user", "content": f"That answer can't be used: {exc}. Answer again with that fixed: "
                                                f"{FEEDBACK[task['kind']]}"}]
        if is_bug and check_again:
            try:
                record["check"] = verify.blind_check(llm, record, file_lines, c.start, c.end, calls)
            except verify.Failed as exc:
                raise Reject(str(exc)) from exc
        record["accepted"] = True
    except Reject as exc:
        record["accepted"] = False
        record["reason"] = str(exc)
    except Exception as exc:  # a timeout or an Ollama error loses one function, not the run
        record["accepted"] = False
        record["reason"] = f"error: {type(exc).__name__}: {str(exc)[:200]}"
    record["seconds"] = round(time.monotonic() - began, 1)
    record["output_tokens"] = sum(x.output_tokens for x in calls)
    record["prompt_tokens"] = sum(x.prompt_tokens for x in calls)
    record["made"] = datetime.now().isoformat(timespec="seconds")
    return record


def on_ac_power() -> bool:
    """True when the laptop runs on its charger (or it can't tell, e.g. a desktop)."""
    if sys.platform != "win32":
        return True
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ac_line", ctypes.c_ubyte), ("battery_flag", ctypes.c_ubyte), ("battery_percent", ctypes.c_ubyte),
                    ("system_status", ctypes.c_ubyte), ("life_time", ctypes.c_ulong), ("full_life_time", ctypes.c_ulong)]

    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return True
    return status.ac_line != 0  # 0 on battery, 1 on the charger, 255 unknown


def wait_for_power(allow_battery: bool = False) -> float:
    """A run takes hours of GPU time: on battery it would empty the battery, so it pauses (and lets
    Windows sleep) until the charger is back. Returns the seconds waited."""
    from prbot.watcher import keep_awake

    if allow_battery or on_ac_power():
        return 0.0
    start = time.monotonic()
    keep_awake(False)
    print(f"{datetime.now():%H:%M} on battery: paused until the charger is connected (checked every minute)", flush=True)
    while not on_ac_power():
        time.sleep(60)
    print(f"{datetime.now():%H:%M} charger connected: carrying on", flush=True)
    keep_awake(True)
    return time.monotonic() - start


def read_jsonl(path: Path) -> list[dict]:
    """The records in a .jsonl file, skipping a line that doesn't parse (one cut off by a power loss).

    Split on "\\n" only: str.splitlines() also breaks at characters such as \\x85 and \\u2028, which
    json.dumps(ensure_ascii=False) leaves unescaped inside strings (a check's verdict quoted \\x85)."""
    rows = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _done_ids(out: Path) -> set[str]:
    ids = set()
    for name in ("raw.jsonl", "rejected.jsonl"):
        path = out / name
        if path.exists():
            ids |= {row["id"] for row in read_jsonl(path)}
            text = path.read_bytes()
            if text and not text.endswith(b"\n"):  # end a cut-off line, so the next record starts on its own line
                with open(path, "ab") as f:
                    f.write(b"\n")
    return ids


def main(argv: list[str] | None = None) -> None:
    from prbot.config import load_settings
    from prbot.llm import Ollama
    from prbot.watcher import keep_awake

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--jobs", type=int, default=30, help="functions to try (the same first ones every run)")
    ap.add_argument("--out", default="data/distill/pilot", help="folder for raw.jsonl and rejected.jsonl")
    ap.add_argument("--model", default=TEACHER)
    ap.add_argument("--no-think", dest="think", action="store_false",
                    help="answer without thinking: 5x faster, but the comments were mostly wrong (pilots 1-2)")
    ap.add_argument("--num-ctx", type=int, default=8192,
                    help="prompts are 1-2.5k tokens (more on a retry), plus up to THINK_BUDGET generated")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--allow-battery", action="store_true",
                    help="keep going on battery (by default the run pauses until the charger is back)")
    ap.add_argument("--no-check", dest="check_again", action="store_false",
                    help="skip the teacher's blind second look at each bug (distill.verify): keeps harmless edits")
    ap.add_argument("--salvage", action="store_true",
                    help="finish answers cut off by the thinking budget from their notes (pilot 4: mostly wrong)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")  # a reason may quote characters the console can't show

    out = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    done = _done_ids(out)
    candidates, stats = find_candidates()
    jobs = pick(candidates, args.jobs, args.seed)
    todo = [c for c in jobs if c.id not in done]
    print(f"{len(candidates)} usable functions ({stats.skipped['looks like requests code']} dropped as requests "
          f"look-alikes); {len(jobs)} picked, {len(jobs) - len(todo)} already done, {len(todo)} to go", flush=True)

    llm = Ollama(load_settings(require_github=False).ollama_url, args.model, num_ctx=args.num_ctx)
    tally: Counter = Counter()
    began = time.monotonic()
    waited = 0.0
    keep_awake(True)
    try:
        for i, c in enumerate(todo, 1):
            waited += wait_for_power(args.allow_battery)
            rec = run_job(llm, c, args.think, check_again=args.check_again, salvage=args.salvage)
            with open(out / ("raw.jsonl" if rec["accepted"] else "rejected.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            tally[(rec["kind"], rec["accepted"])] += 1
            verdict = "ok" if rec["accepted"] else f"rejected: {rec['reason']}"
            if rec.get("salvaged"):
                verdict += " (answered from its notes)"
            print(f"[{i}/{len(todo)}] {rec['kind']:8} {c.id[:70]:70} {rec['seconds']:5.1f} s  {verdict}", flush=True)
    finally:
        keep_awake(False)
    elapsed = time.monotonic() - began - waited
    accepted = sum(n for (kind, ok), n in tally.items() if ok)
    print(f"\n{accepted}/{len(todo)} accepted in {elapsed / 60:.1f} min "
          f"({elapsed / max(1, len(todo)):.1f} s per function, {elapsed / max(1, accepted):.1f} s per accepted one)")
    for (kind, ok), n in sorted(tally.items()):
        print(f"  {kind:8} {'accepted' if ok else 'rejected':8} {n}")


if __name__ == "__main__":
    main()
