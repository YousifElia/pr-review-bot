"""Phase 4: score reviewer settings on the eval set (planted bugs + clean PRs). Nothing is posted.

For each setting, every eval PR in eval/answer_key.json is reviewed, then:
  recall      planted bugs with a comment within ±3 lines of the bug / planted bugs
  explained   of all planted bugs, how many got a comment a judge model rates "correct"
              against the answer key's explanation (a separate model from the ones scored)
  precision   comments on a planted bug / all comments (comments on clean PRs or elsewhere count against)
  flagged     clean PRs that got any comment (false alarms)
Also records whether requests' own CI tests failed on each PR, to compare with the bot.

    .venv\\Scripts\\python bakeoff\\eval_run.py            all settings (about 10 minutes)
    .venv\\Scripts\\python bakeoff\\eval_run.py --quick    the default setting only

Writes bakeoff/results/eval-<date_time>.md and .jsonl.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from prbot.config import INDEX_PATH, load_settings  # noqa: E402
from prbot.github import GitHub  # noqa: E402
from prbot.llm import Ollama  # noqa: E402
from prbot.rag import CodeIndex, OllamaEmbedder, Retriever  # noqa: E402
from prbot.review import review_pull  # noqa: E402

LINE_WINDOW = 3
SETTINGS = [
    # label, model, retrieval mode (None = off), thinking, hide the PR title and description
    ("qwen3.5:4b, focused RAG (default)", "qwen3.5:4b", "focused", False, False),
    ("qwen3.5:4b, no RAG", "qwen3.5:4b", None, False, False),
    ("qwen3.5:4b, focused RAG + thinking", "qwen3.5:4b", "focused", True, False),
    ("qwen3.5:4b, PR title + description hidden", "qwen3.5:4b", "focused", False, True),
    ("qwen3:8b, focused RAG", "qwen3:8b", "focused", False, False),
    ("bonsai-2:9b, focused RAG", "bonsai-2:9b", "focused", False, False),
]
JUDGE_MODEL = "mimo-v2.6:9b-q4_K_M"  # explained bugs best in the bake-off, and isn't one of the models scored
# The judge answers two yes/no questions; the code turns them into a verdict. Asked for a verdict
# directly, the judge gave "correct" to a comment saying the opposite of what happens, and to one
# its own reason called "a different concern" (OBSERVATIONS.md).
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "comment_says": {"type": "string"},
        "same_problem": {"type": "boolean"},
        "same_consequence": {"type": "boolean"},
    },
    "required": ["comment_says", "same_problem", "same_consequence"],
}
JUDGE_PROMPT = """You check one code review comment against the answer key for a planted bug.

1. comment_says: in one sentence, what does the comment claim the change does wrong?
2. same_problem: true only if the comment describes the same faulty behavior as the answer key, in the same direction. A comment that says the opposite (for example "strips the header" when the answer key says the header is kept) or describes a different issue is false.
3. same_consequence: true only if the comment also states the answer key's consequence or an equivalent harm (for example "credentials reach another host", "requests hang forever").

Answer with JSON only."""


def ci_failed(repo: str, sha: str) -> bool | None:
    """Did requests' own CI fail on this commit? Public data, read without the token. None = unknown/still running."""
    try:
        r = httpx.get(f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs",
                      params={"per_page": 100}, headers={"Accept": "application/vnd.github+json"}, timeout=20)
        runs = r.json().get("check_runs", []) if r.status_code == 200 else []
    except httpx.HTTPError:
        return None
    if not runs or any(run["status"] != "completed" for run in runs):
        return None
    return any(run["conclusion"] == "failure" for run in runs)


def judge(llm: Ollama, why: str, comment: dict) -> dict:
    messages = [
        {"role": "system", "content": JUDGE_PROMPT},
        {"role": "user", "content": f"Answer key (the real problem): {why}\n\n"
                                    f"Reviewer's comment on line {comment['line']} "
                                    f"({comment['severity']}, {comment['category']}): {comment['comment']}"},
    ]
    answer = None
    for think in (True, False):  # with thinking on, the judge once returned an empty answer: retry without
        try:
            answer = json.loads(llm.chat(messages, schema=JUDGE_SCHEMA, think=think).content)
            break
        except (json.JSONDecodeError, RuntimeError):
            continue
    if answer is None:
        return {"comment_says": "(the judge gave no answer)", "verdict": "unjudged"}
    if answer["same_problem"] and answer["same_consequence"]:
        answer["verdict"] = "correct"
    elif answer["same_problem"]:
        answer["verdict"] = "partial"
    else:
        answer["verdict"] = "wrong"
    return answer


def judge_agreement(rows: list[dict]) -> str:
    """How often the judge matches the human labels in eval/judge_labels.json, for the comments both graded."""
    labels = json.loads((ROOT / "eval" / "judge_labels.json").read_text(encoding="utf-8"))
    pairs = [(label["human"], r["judge"]["verdict"]) for label in labels for r in rows
             if r.get("judge") and r["id"] == label["id"] and r["hit"]["comment"].startswith(label["comment_starts"])]
    if not pairs:
        return "No human-labelled comments came up in this run, so the judge's agreement couldn't be checked."
    agree = sum(1 for human, verdict in pairs if human == verdict)
    return f"The judge agreed with the human labels on {agree} of {len(pairs)} comments (eval/judge_labels.json)."


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Score reviewer settings on the eval set.")
    parser.add_argument("--quick", action="store_true", help="only the default setting")
    parser.add_argument("--rejudge", help="re-run only the judge on the reviews saved in this .jsonl file")
    parser.add_argument("--only", help="comma-separated setting numbers to run, counting from 0 (e.g. 0,1)")
    args = parser.parse_args()

    s = load_settings(require_github=False)
    gh = GitHub(s.github_repo, s.github_token)
    index = CodeIndex(INDEX_PATH, OllamaEmbedder(s.ollama_url, s.embed_model))
    key = [k for k in json.loads((ROOT / "eval" / "answer_key.json").read_text(encoding="utf-8")) if k.get("eval", True)]
    why = {b["id"]: b.get("why_it_is_a_bug", "") for b in json.loads((ROOT / "eval" / "planted_bugs.json").read_text(encoding="utf-8"))}
    pulls = {k["pr"]: gh.pull(k["pr"]) for k in key}
    ci = {k["pr"]: ci_failed(s.github_repo, pulls[k["pr"]]["head"]["sha"]) for k in key}

    rows: list[dict] = []
    if args.rejudge:
        rows = [json.loads(line) for line in Path(args.rejudge).read_text(encoding="utf-8").splitlines() if line]
        labels_in_run = list(dict.fromkeys(r["setting"] for r in rows))
        settings = [setting for setting in SETTINGS if setting[0] in labels_in_run]
    elif args.only:
        settings = [SETTINGS[int(i)] for i in args.only.split(",")]
    else:
        settings = SETTINGS[:1] if args.quick else SETTINGS
    for label, model, mode, think, hide in ([] if args.rejudge else settings):
        llm = Ollama(s.ollama_url, model, s.num_ctx)
        retriever = Retriever(index, mode=mode) if mode else None
        for k in key:
            pr = dict(pulls[k["pr"]])
            if hide:
                pr.update(title="(hidden for this experiment)", body="")
            review = review_pull(gh, llm, k["pr"], retriever=retriever, think=think, pr=pr)
            comments = [c.model_dump() for c in review.comments]
            hit = None
            if k["line"] is not None:
                near = [c for c in comments if c["file"] == k["path"] and abs(c["line"] - k["line"]) <= LINE_WINDOW]
                hit = min(near, key=lambda c: abs(c["line"] - k["line"])) if near else None
            rows.append({"setting": label, "pr": k["pr"], "id": k["id"], "clean": k["line"] is None,
                         "comments": comments, "hit": hit, "seconds": review.seconds,
                         "prompt_tokens": sum(f.prompt_tokens for f in review.files)})
            shown = (f"line {hit['line']} {hit['severity']}" if hit else
                     ("clean, " + (f"{len(comments)} false alarm(s)" if comments else "no comments")) if k["line"] is None
                     else "missed")
            print(f"{label:44} PR #{k['pr']:<3} {shown}", flush=True)

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    out = ROOT / "bakeoff" / "results" / f"eval-{stamp}"
    if not args.rejudge:  # save the reviews first, so a judge failure can't lose them (--rejudge resumes)
        out.with_suffix(".jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")
        print(f"\nReviews saved to {out.with_suffix('.jsonl')}", flush=True)

    print("\nJudging explanations with", JUDGE_MODEL, flush=True)
    judge_llm = Ollama(s.ollama_url, JUDGE_MODEL, s.num_ctx)
    for row in rows:
        if row["hit"]:
            row["judge"] = judge(judge_llm, why[row["id"]], row["hit"])

    summary = []
    for label, *_ in settings:
        mine = [r for r in rows if r["setting"] == label]
        bugs = [r for r in mine if not r["clean"]]
        clean = [r for r in mine if r["clean"]]
        hits = [r for r in bugs if r["hit"]]
        correct = sum(1 for r in hits if r.get("judge", {}).get("verdict") == "correct")
        partial = sum(1 for r in hits if r.get("judge", {}).get("verdict") == "partial")
        strong = sum(1 for r in hits if r["hit"]["severity"] in ("critical", "major"))
        total_comments = sum(len(r["comments"]) for r in mine)
        precision = f"{len(hits)}/{total_comments}" if total_comments else "-"
        flagged = sum(1 for r in clean if r["comments"])
        secs = sum(r["seconds"] for r in mine) / len(mine)
        tokens = sum(r["prompt_tokens"] for r in mine) / len(mine)
        summary.append(f"| {label} | {len(hits)}/{len(bugs)} | {correct}/{len(bugs)} (+{partial} partial) | "
                       f"{strong}/{len(bugs)} | {precision} | {flagged}/{len(clean)} | {secs:.1f} | {tokens:.0f} |")

    bug_keys = [k for k in key if k["line"] is not None]
    ci_known = [k for k in bug_keys if ci[k["pr"]] is not None]
    ci_line = (f"requests' own CI tests failed on {sum(1 for k in ci_known if ci[k['pr']])} of {len(ci_known)} "
               f"planted-bug PRs with finished CI (" + ", ".join(
                   f"#{k['pr']} {'failed' if ci[k['pr']] else 'passed'}" for k in ci_known) + ").")

    details = []
    for r in rows:
        if r["clean"]:
            what = "; ".join(f"line {c['line']} {c['severity']}/{c['category']}: {c['comment']}" for c in r["comments"]) or "no comments"
            details.append(f"- **{r['setting']}**, clean PR #{r['pr']} ({r['id']}): {what}")
        elif r["hit"]:
            j = r.get("judge", {})
            details.append(f"- **{r['setting']}**, PR #{r['pr']} ({r['id']}): line {r['hit']['line']} "
                           f"{r['hit']['severity']}/{r['hit']['category']}: {r['hit']['comment']} "
                           f"→ judge: **{j.get('verdict', '?')}** (reads it as: {j.get('comment_says', '')})")
        else:
            details.append(f"- **{r['setting']}**, PR #{r['pr']} ({r['id']}): missed")

    unjudged = sum(1 for r in rows if r.get("judge", {}).get("verdict") == "unjudged")
    out.with_suffix(".md").write_text("\n".join([
        f"# Eval run, {stamp}",
        "",
        f"{len(bug_keys)} planted-bug PRs and {len(key) - len(bug_keys)} clean PRs from `eval/answer_key.json`. "
        f"Temperature 0, context window {s.num_ctx}. Explanations judged by `{JUDGE_MODEL}` against the answer key.",
        "",
        "| Setting | Recall (bug line hit) | Explained correctly (judge) | Rated critical/major | Precision (hits/comments) | Clean PRs flagged | Seconds per PR | Prompt tokens per PR |",
        "|---|---|---|---|---|---|---|---|",
        *summary,
        "",
        ci_line,
        "",
        judge_agreement(rows) + (f" {unjudged} comment(s) got no answer from the judge and count as not correct."
                                 if unjudged else ""),
        "",
        "## Every result",
        "",
        *details,
        "",
    ]), encoding="utf-8")
    out.with_suffix(".jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")
    print("\n" + "\n".join(summary) + "\n" + ci_line + "\n" + judge_agreement(rows) + f"\n\nReport: {out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
