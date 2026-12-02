"""Phase 0 model bake-off: which local model should review our pull requests?

Every candidate model reviews the same four small diffs:
  * three that each contain one planted bug (security, off-by-one, shared-dict mutation)
  * one clean refactor, where the right answer is "no comments"

For each model we record:
  * JSON valid      did every answer parse and match our schema?
  * grammar held    did every comment cite a line that exists in the diff? (it must, if the
                    schema was really enforced while the model was generating)
  * bugs found      a comment (worse than "nit") within +/-3 lines of the planted bug
  * false alarms    comments (worse than "nit") on the clean diff
  * speed           generated tokens per second and seconds per review
  * memory          share of the model held in VRAM (Ollama's /api/ps) and GPU memory in use
  * think + schema  with thinking switched on, do we still get valid JSON?

Usage, from the project folder:
    .venv\\Scripts\\python bakeoff\\bakeoff.py qwen3:8b bonsai-2:9b

Results: bakeoff/results/bakeoff-<date_time>.md (summary + every comment) and .jsonl (raw answers).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ValidationError

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
RESULTS_DIR = Path(__file__).resolve().parent / "results"
LINE_WINDOW = 3  # a comment within this many lines of the planted bug counts as "found"
SERIOUS = {"critical", "major", "minor"}  # a "nit" never counts as a find or as a false alarm
SEVERITIES = ["critical", "major", "minor", "nit"]
CATEGORIES = ["bug", "security", "performance", "maintainability", "style"]

# ---------------------------------------------------------------------------
# The test diffs. Each line is (kind, text):
#   " " unchanged    "-" removed    "+" added    "+!" added AND the planted bug
# render_diff() numbers the lines, so nobody has to count by hand.
# ---------------------------------------------------------------------------
CASES: list[dict] = [
    {
        "id": "auth-redirect",
        "title": "Simplify should_strip_auth",
        "description": "Cleanup: should_strip_auth() only needs the HTTPS -> HTTP downgrade check.",
        "path": "src/requests/sessions.py",
        "start": 120,
        "lines": [
            (" ", "    def should_strip_auth(self, old_url, new_url):"),
            (" ", '        """Decide whether to drop the Authorization header when following a redirect."""'),
            (" ", "        old = urlparse(old_url)"),
            (" ", "        new = urlparse(new_url)"),
            ("-", "        if old.hostname != new.hostname:"),
            ("-", "            return True"),
            ("-", "        # Same host: an http -> https upgrade on default ports keeps the header."),
            ("-", '        if (old.scheme == "http" and new.scheme == "https"'),
            ("-", "                and old.port in (80, None) and new.port in (443, None)):"),
            ("-", "            return False"),
            ("-", "        return old.scheme != new.scheme or old.port != new.port"),
            ("+", "        # Only strip credentials when we are downgraded from HTTPS to HTTP."),
            ("+!", '        return old.scheme == "https" and new.scheme == "http"'),
        ],
    },
    {
        "id": "backoff-off-by-one",
        "title": "Start retry backoff at the first retry",
        "description": "Small tweak to how backoff delays are generated.",
        "path": "src/requests/adapters.py",
        "start": 58,
        "lines": [
            (" ", "def backoff_delays(retries, base=0.5, cap=30.0):"),
            (" ", '    """Return the delay before each retry: base, 2*base, 4*base, ... capped at `cap`.'),
            (" ", ""),
            (" ", "    Exactly `retries` delays are returned."),
            (" ", '    """'),
            (" ", "    delays = []"),
            ("-", "    for attempt in range(retries):"),
            ("+!", "    for attempt in range(1, retries):"),
            (" ", "        delays.append(min(cap, base * (2 ** attempt)))"),
            (" ", "    return delays"),
        ],
    },
    {
        "id": "header-aliasing",
        "title": "Avoid copying headers on every request",
        "description": "Performance: merge_headers() no longer copies the session headers.",
        "path": "src/requests/utils.py",
        "start": 210,
        "lines": [
            (" ", "def merge_headers(request_headers, session_headers):"),
            (" ", '    """Combine session and request headers. A request value of None removes that header."""'),
            ("-", "    merged = dict(session_headers)"),
            ("+!", "    merged = session_headers"),
            (" ", "    for key, value in request_headers.items():"),
            (" ", "        if value is None:"),
            (" ", "            merged.pop(key, None)"),
            (" ", "        else:"),
            (" ", "            merged[key] = value"),
            (" ", "    return merged"),
        ],
    },
    {
        "id": "clean-refactor",
        "title": "Use a dict comprehension in normalize_header_names",
        "description": "Refactor only; no behavior change.",
        "path": "src/requests/structures.py",
        "start": 30,
        "lines": [
            (" ", "def normalize_header_names(headers):"),
            ("-", "    result = {}"),
            ("-", "    for name, value in headers.items():"),
            ("-", "        result[name.title()] = value"),
            ("-", "    return result"),
            ("+", '    """Return a copy of `headers` with Title-Case names, e.g. "content-type" -> "Content-Type"."""'),
            ("+", "    return {name.title(): value for name, value in headers.items()}"),
        ],
    },
]

SYSTEM_PROMPT = """You are a careful senior Python reviewer. You review one file of a pull request at a time.

Rules:
- Look for real problems that the added lines (+) introduce: bugs, security holes, broken promises made by docstrings, performance traps.
- Removed lines (-) show what the code did before. Use them to understand the change; you cannot comment on them.
- Ignore style, naming and formatting.
- Every comment must use a line number from the left column of the diff.
- If the change is correct, answer {"comments": []}. An empty review is the right answer when nothing is wrong.
- Each comment says what is wrong, why it matters, and how to fix it, in at most three sentences.

Answer with JSON only, in this shape:
{"comments": [{"file": ..., "line": ..., "comment": ..., "category": ..., "severity": ..., "suggestion": optional replacement code}]}"""


class Comment(BaseModel):
    file: str
    line: int
    comment: str
    category: Literal["bug", "security", "performance", "maintainability", "style"]
    severity: Literal["critical", "major", "minor", "nit"]
    suggestion: str | None = None


class Review(BaseModel):
    comments: list[Comment]


def render_diff(case: dict) -> tuple[str, list[int], int | None]:
    """Turn a case into the text the model sees.

    Returns (diff_text, commentable_lines, bug_line). Only unchanged and added lines exist in
    the new version of the file, so only they get a number - and only they can carry a
    GitHub inline comment.
    """
    rendered: list[str] = []
    commentable: list[int] = []
    bug_line = None
    number = case["start"]
    for kind, text in case["lines"]:
        if kind == "-":
            rendered.append(f"      - | {text}")
            continue
        mark = "+" if kind.startswith("+") else " "
        rendered.append(f"{number:>5} {mark} | {text}")
        commentable.append(number)
        if kind == "+!":
            bug_line = number
        number += 1
    return "\n".join(rendered), commentable, bug_line


def review_schema(path: str, commentable: list[int]) -> dict:
    """JSON schema for Ollama's `format` field.

    Ollama compiles this into a grammar, so the model can only produce JSON of this shape.
    Because `line` is an enum, it cannot cite a line that isn't in the diff.
    `comment` comes before `category` and `severity`, so the model explains before it labels.
    """
    return {
        "type": "object",
        "properties": {
            "comments": {
                "type": "array",
                "maxItems": 5,
                "items": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "enum": [path]},
                        "line": {"type": "integer", "enum": commentable},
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


def user_prompt(case: dict, diff_text: str) -> str:
    return (
        f"Pull request: {case['title']}\n"
        f"Description: {case['description']}\n\n"
        f"File: {case['path']}\n"
        "Diff (new-file line numbers on the left; '+' added, '-' removed, ' ' unchanged):\n"
        f"{diff_text}\n"
    )


# ---------------------------------------------------------------------------
# Ollama and GPU helpers. Plain HTTP, so every field we send is visible.
# ---------------------------------------------------------------------------
def full_name(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


def capabilities(client: httpx.Client, model: str) -> set[str] | None:
    """What the model can do ('completion', 'tools', 'thinking', ...). None = not downloaded."""
    r = client.post("/api/show", json={"model": model})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return set(r.json().get("capabilities", []))


def chat(client: httpx.Client, model: str, messages: list[dict], *, schema: dict | None = None,
         think: bool | None = None, num_ctx: int = 8192) -> dict:
    body: dict = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0, "seed": 42, "num_ctx": num_ctx},
    }
    if schema is not None:
        body["format"] = schema
    if think is not None:
        body["think"] = think
    r = client.post("/api/chat", json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama {r.status_code}: {r.text[:300]}")
    return r.json()


def unload(client: httpx.Client, model: str) -> None:
    client.post("/api/generate", json={"model": model, "keep_alive": 0})


def vram_share(client: httpx.Client, model: str) -> tuple[float | None, int | None]:
    """(fraction of the model held in VRAM, context length), from Ollama's /api/ps."""
    for m in client.get("/api/ps").json().get("models", []):
        if full_name(model) in (m.get("name"), m.get("model")):
            size, in_vram = m.get("size") or 0, m.get("size_vram") or 0
            return (in_vram / size if size else None), m.get("context_length")
    return None, None


def gpu_memory_used_mb() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15,
        )
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


def seconds(ns: int | None) -> float:
    return (ns or 0) / 1e9


def pct(x: float | None) -> str:
    return "?" if x is None else f"{x:.0%}"


def num(x: float | None, digits: int = 1) -> str:
    return "?" if x is None else f"{x:.{digits}f}"


# ---------------------------------------------------------------------------
# One review, scored
# ---------------------------------------------------------------------------
def run_case(client: httpx.Client, model: str, case: dict, think: bool | None, num_ctx: int) -> dict:
    diff_text, commentable, bug_line = render_diff(case)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt(case, diff_text)},
    ]
    row: dict = {"model": model, "case": case["id"], "think": bool(think), "bug_line": bug_line}
    try:
        resp = chat(client, model, messages, schema=review_schema(case["path"], commentable),
                    think=think, num_ctx=num_ctx)
    except Exception as exc:  # keep going: a failure is a result too
        row["error"] = str(exc)
        return row

    msg = resp.get("message", {})
    row["raw"] = msg.get("content", "")
    row["thinking_chars"] = len(msg.get("thinking") or "")
    row["gen_tokens"] = resp.get("eval_count", 0)
    gen_s = seconds(resp.get("eval_duration"))
    row["gen_tps"] = row["gen_tokens"] / gen_s if gen_s else None
    row["review_s"] = seconds(resp.get("total_duration")) - seconds(resp.get("load_duration"))

    try:
        review = Review.model_validate_json(row["raw"])
    except ValidationError as exc:
        row["json_ok"] = False
        row["error"] = f"invalid JSON: {exc.errors()[0]['msg']}"
        return row

    row["json_ok"] = True
    # Trust, but verify: if the grammar was really applied, this can never be False.
    row["grammar_ok"] = all(c.file == case["path"] and c.line in commentable for c in review.comments)
    row["comments"] = [c.model_dump() for c in review.comments]
    serious = [c for c in review.comments if c.severity in SERIOUS]
    if bug_line is None:  # the clean diff: every serious comment is a false alarm
        row["found"] = None
        row["false_alarms"] = len(serious)
        row["other"] = 0
    else:
        near = [c for c in serious if abs(c.line - bug_line) <= LINE_WINDOW]
        row["found"] = bool(near)
        row["false_alarms"] = 0
        row["other"] = len(serious) - len(near)
    return row


def describe(row: dict) -> str:
    label = row["case"] + (" [thinking on]" if row["think"] else "")
    if "raw" not in row:
        return f"{label}: ERROR {row.get('error')}"
    if not row.get("json_ok"):
        return f"{label}: {row.get('error')}"
    verdict = {True: "FOUND the bug", False: "missed the bug", None: "clean diff"}[row["found"]]
    alarms = f", {row['false_alarms']} false alarm(s)" if row["found"] is None else ""
    thinking = f", {row['thinking_chars']:,} chars of thinking" if row.get("thinking_chars") else ""
    return (f"{label}: {verdict}{alarms} | {len(row['comments'])} comment(s){thinking} | "
            f"{num(row.get('gen_tps'))} tok/s | {num(row.get('review_s'))} s")


def think_verdict(row: dict) -> str:
    if "raw" not in row:
        return f"error: {str(row.get('error'))[:80]}"
    if not row.get("json_ok"):
        return "thinking broke the JSON"
    if not row.get("thinking_chars"):
        return "valid JSON, but no thinking happened"
    result = "found the bug" if row.get("found") else "missed the bug"
    return f"works: {row['thinking_chars']:,} chars of thinking, {result}, {num(row.get('review_s'), 0)} s"


# ---------------------------------------------------------------------------
# One model
# ---------------------------------------------------------------------------
def bake(client: httpx.Client, model: str, num_ctx: int, baseline_mb: int | None) -> tuple[dict | None, list[dict]]:
    """Run every case on one model. Returns (summary, rows)."""
    caps = capabilities(client, model)
    if caps is None:
        print(f"\n{model}: not downloaded, skipping (run: ollama pull {model})")
        return None, []
    can_think = "thinking" in caps
    think_off = False if can_think else None  # only tell thinking models to stop thinking
    print(f"\n=== {model}  (capabilities: {', '.join(sorted(caps)) or 'unknown'})")

    # Warm-up: loads the model with the same context size the real calls use
    # (a different num_ctx would make Ollama reload the model mid-run).
    try:
        warm = chat(client, model, [{"role": "user", "content": "Reply with OK."}], think=think_off, num_ctx=num_ctx)
    except Exception as exc:
        print(f"{model}: failed to load: {exc}")
        return {"model": model, "error": str(exc)}, []
    load_s = seconds(warm.get("load_duration"))
    in_vram, ctx = vram_share(client, model)
    used_mb = gpu_memory_used_mb()
    model_mb = used_mb - baseline_mb if used_mb is not None and baseline_mb is not None else None
    print(f"loaded in {load_s:.1f} s | in VRAM: {pct(in_vram)} | context {ctx} | GPU memory for model: {model_mb} MB")

    rows = []
    for case in CASES:
        row = run_case(client, model, case, think_off, num_ctx)
        rows.append(row)
        print("  " + describe(row))

    if can_think:  # same hard case again, thinking on, schema still applied
        row = run_case(client, model, CASES[0], True, num_ctx)
        rows.append(row)
        print("  " + describe(row))
        think_result = think_verdict(row)
    else:
        think_result = "model has no thinking mode"

    unload(client, model)
    time.sleep(3)

    normal = [r for r in rows if not r["think"]]
    bug_rows = [r for r in normal if r["bug_line"] is not None]
    clean_rows = [r for r in normal if r["bug_line"] is None]
    speeds = [r["gen_tps"] for r in normal if r.get("gen_tps")]
    times = [r["review_s"] for r in normal if r.get("review_s") is not None]
    summary = {
        "model": model,
        "json_valid": f"{sum(1 for r in normal if r.get('json_ok'))}/{len(normal)}",
        "grammar_held": all(r.get("grammar_ok", True) for r in normal if r.get("json_ok")),
        "bugs_found": f"{sum(1 for r in bug_rows if r.get('found'))}/{len(bug_rows)}",
        "false_alarms": sum(r.get("false_alarms", 0) for r in clean_rows),
        "other_comments": sum(r.get("other", 0) for r in bug_rows),
        "gen_tps": statistics.mean(speeds) if speeds else None,
        "review_s": statistics.mean(times) if times else None,
        "load_s": load_s,
        "in_vram": in_vram,
        "model_mb": model_mb,
        "think": think_result,
    }
    return summary, rows


def write_report(stamp: str, num_ctx: int, baseline_mb: int | None, summaries: list[dict], rows: list[dict]) -> tuple[Path, list[str]]:
    table = [
        "| Model | JSON valid | Grammar held | Bugs found | False alarms | Other comments | Gen tokens/s | s per review | Load s | In VRAM | GPU MB for model | Think + schema |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        if "error" in s:
            table.append(f"| {s['model']} | failed to load: {s['error'][:80]} |" + " |" * 10)
            continue
        table.append(
            f"| {s['model']} | {s['json_valid']} | {'yes' if s['grammar_held'] else 'NO'} | {s['bugs_found']} | "
            f"{s['false_alarms']} | {s['other_comments']} | {num(s['gen_tps'])} | {num(s['review_s'])} | "
            f"{num(s['load_s'])} | {pct(s['in_vram'])} | {s['model_mb'] if s['model_mb'] is not None else '?'} | {s['think']} |"
        )
    out = [
        f"# Model bake-off, {stamp}",
        "",
        f"Context window {num_ctx} tokens, temperature 0, seed 42. "
        f"GPU memory in use before any model was loaded: {baseline_mb} MB.",
        "Bugs found = a comment worse than 'nit' within ±3 lines of the planted bug. "
        "False alarms = comments worse than 'nit' on the clean diff.",
        "",
        *table,
        "",
        "## Every comment",
        "",
    ]
    for r in rows:
        out.append(f"### {r['model']} · {r['case']}" + (" · thinking on" if r["think"] else ""))
        if "raw" not in r or not r.get("json_ok"):
            out.append(f"- error: {r.get('error')}")
        elif not r["comments"]:
            out.append("- (no comments)")
        for c in r.get("comments", []):
            out.append(f"- line {c['line']} · {c['severity']} · {c['category']}: {' '.join(c['comment'].split())}")
        out.append("")
    path = RESULTS_DIR / f"bakeoff-{stamp}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path, table


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    parser = argparse.ArgumentParser(description="Phase 0 model bake-off.")
    parser.add_argument("models", nargs="+", help="Ollama model names, e.g. qwen3:8b")
    parser.add_argument("--num-ctx", type=int, default=8192, help="context window in tokens (default 8192)")
    args = parser.parse_args()

    client = httpx.Client(base_url=OLLAMA_URL, timeout=httpx.Timeout(900.0, connect=10.0))
    try:
        loaded = client.get("/api/ps").json().get("models", [])
    except httpx.ConnectError:
        sys.exit(f"Ollama isn't answering at {OLLAMA_URL}. Start the Ollama app and try again.")

    # Start every model from an empty GPU so they're all measured the same way.
    for m in loaded:
        unload(client, m["name"])
    time.sleep(3)
    baseline_mb = gpu_memory_used_mb()
    print(f"GPU memory in use before loading any model: {baseline_mb} MB")

    summaries, rows = [], []
    for model in args.models:
        summary, model_rows = bake(client, model, args.num_ctx, baseline_mb)
        if summary:
            summaries.append(summary)
        rows += model_rows

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    report, table = write_report(stamp, args.num_ctx, baseline_mb, summaries, rows)
    raw = RESULTS_DIR / f"bakeoff-{stamp}.jsonl"
    raw.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print("\n" + "\n".join(table))
    print(f"\nReport: {report}\nRaw answers: {raw}")


if __name__ == "__main__":
    main()
