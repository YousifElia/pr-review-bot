"""Phase 4: score reviewer settings on the eval set (planted bugs + clean PRs). Nothing is posted.

For each setting, every eval PR in eval/answer_key.json is reviewed, then:
  recall      planted bugs with a comment within ±3 lines of the bug / planted bugs
  explained   of all planted bugs, how many got a comment a judge model rates "correct"
              against the answer key's explanation (a separate model from the ones scored)
  precision   comments on a planted bug / all comments (comments on clean PRs or elsewhere count against)
  flagged     clean PRs that got any comment (false alarms)
Also records whether requests' own CI tests failed on each PR, to compare with the bot.

    .venv\\Scripts\\python bakeoff\\eval_run.py              every setting whose model is installed (hours: thinking is slow)
    .venv\\Scripts\\python bakeoff\\eval_run.py --quick      the default setting only
    .venv\\Scripts\\python bakeoff\\eval_run.py --only 0,8   the default and the fine-tuned model, side by side
    .venv\\Scripts\\python bakeoff\\eval_run.py --resume bakeoff\\results\\eval-<date_time>.jsonl   finish a stopped run

Writes bakeoff/results/eval-<date_time>.jsonl as it goes (one line per review), then the judged .jsonl and .md.
"""

from __future__ import annotations

import argparse
import contextlib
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
from prbot.watcher import keep_awake  # noqa: E402

LINE_WINDOW = 3
FINE_TUNED = "pr-reviewer-4b"  # qwen3.5:4b after distillation (distill/train_reviewer.ipynb), imported into Ollama
SETTINGS = [
    # label, model, retrieval mode (None = off), thinking, hide the PR title and description,
    # security pass (quick review, then thinking only on security-sensitive files; D48).
    # Reviews skip related code by default since the 12-PR eval (D14 in DECISIONS.md), so every
    # variant below changes one thing from the default (focused RAG + thinking is kept to compare
    # with the 12-PR run, where thinking was measured with RAG on).
    ("qwen3.5:4b, no RAG (default)", "qwen3.5:4b", None, False, False, False),
    ("qwen3.5:4b, focused RAG", "qwen3.5:4b", "focused", False, False, False),
    ("qwen3.5:4b, thinking", "qwen3.5:4b", None, True, False, False),
    ("qwen3.5:4b, focused RAG + thinking", "qwen3.5:4b", "focused", True, False, False),
    ("qwen3.5:4b, PR title + description hidden", "qwen3.5:4b", None, False, True, False),
    ("qwen3:8b", "qwen3:8b", None, False, False, False),
    ("bonsai-2:9b", "bonsai-2:9b", None, False, False, False),
    # Phase 6 (added Dec 3): compare with the default (no thinking) and "thinking" (thinking everywhere).
    ("qwen3.5:4b, security pass", "qwen3.5:4b", None, False, False, True),
    # Phase 6 item 3 (added Dec 6): the default setting with the fine-tuned model. Added last, so the
    # numbers of the settings above stay the same for --only.
    (f"{FINE_TUNED} (fine-tuned qwen3.5:4b)", FINE_TUNED, None, False, False, False),
]
CI_CACHE = ROOT / "data" / "ci_cache.json"  # finished CI results per commit: they never change
LABELS = ROOT / "eval" / "judge_labels.json"  # reference labels for checking the judge, each with its writer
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


def is_test_job(name: str) -> bool:
    """requests' test jobs: the `build (python, os)` matrix plus two variants. Lint, type checks
    and the workflow scanner (zizmor) don't run the tests."""
    return name.startswith("build") or name in ("No Character Detection", "urllib3 1.x")


def test_job_results(repo: str, sha: str) -> dict[str, list[str]] | None:
    """How each run of each test job on this commit ended. A PR's commit runs CI twice (once for the
    push, once for the pull request), so a job name has two results. Public data, read without the
    token (60 requests an hour), so finished results are cached in data/ci_cache.json.
    None = unknown (rate limit, network) or a test job still running. Only test jobs have to be
    finished: scheduled jobs on main can sit in the queue for hours behind the PRs' CI."""
    cache = json.loads(CI_CACHE.read_text(encoding="utf-8")) if CI_CACHE.exists() else {}
    cache = {k: v for k, v in cache.items() if isinstance(v, dict)}  # older entries kept only failed names
    if sha in cache:
        return cache[sha]
    try:
        r = httpx.get(f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs",
                      params={"per_page": 100}, headers={"Accept": "application/vnd.github+json"}, timeout=20)
        runs = r.json().get("check_runs", []) if r.status_code == 200 else []
    except httpx.HTTPError:
        return None
    runs = [run for run in runs if is_test_job(run["name"])]
    if not runs or any(run["status"] != "completed" for run in runs):
        return None
    results: dict[str, list[str]] = {}
    for run in runs:
        results.setdefault(run["name"], []).append(run["conclusion"])
    cache[sha] = results
    CI_CACHE.parent.mkdir(exist_ok=True)
    CI_CACHE.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return results


def failed_checks(repo: str, sha: str) -> set[str] | None:
    """Names of the test jobs that failed in every run on this commit (None = unknown). A job that
    hits requests' 10-minute limit (a test that hangs, as on the super_len PR) ends as timed_out or
    cancelled, not failure. One failed run out of two is a flaky test, not a catch: on PR #34 one
    Windows run hit the limit while the same job passed in 4 minutes in the other run (D49)."""
    results = test_job_results(repo, sha)
    if results is None:
        return None
    return {name for name, ends in results.items()
            if all(end in ("failure", "timed_out", "cancelled") for end in ends)}


def ci_failed(repo: str, sha: str, on_main: set[str]) -> bool | None:
    """Did requests' own tests fail on this commit? Only test jobs that pass on main count: the
    `urllib3 1.x` job fails on main and on every PR, so it says nothing about a PR."""
    failed = failed_checks(repo, sha)
    if failed is None:
        return None
    return any(is_test_job(name) for name in failed - on_main)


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
        except httpx.TimeoutException:
            # Thinking that runs past the 15-minute timeout is a loop (Dec 4, on a GPU slowed by battery
            # power): answer without thinking. Without thinking it should take seconds; if it times out
            # too, Ollama is stuck, so stop: --resume carries on from the last saved verdict.
            if not think:
                raise
    if answer is None:
        return {"comment_says": "(the judge gave no answer)", "verdict": "unjudged"}
    if answer["same_problem"] and answer["same_consequence"]:
        answer["verdict"] = "correct"
    elif answer["same_problem"]:
        answer["verdict"] = "partial"
    else:
        answer["verdict"] = "wrong"
    return answer


def judge_rows(llm, rows: list[dict], why: dict[str, str], verdicts_path: Path, again: bool = False) -> None:
    """Add the judge's verdict to every review with a comment near the bug. Each verdict is saved as it
    comes (the first judging of the 43-PR run lost 38 verdicts when a call timed out), and verdicts
    already in verdicts_path are reused, so --resume carries on; again=True (--rejudge) judges all."""
    verdicts = {}
    if verdicts_path.exists() and not again:
        for line in verdicts_path.read_text(encoding="utf-8").splitlines():
            if line:
                v = json.loads(line)
                verdicts[(v["setting"], v["pr"])] = v["judge"]
    to_judge = [r for r in rows if r["hit"] and (again or "judge" not in r)]
    reused = sum(1 for r in to_judge if (r["setting"], r["pr"]) in verdicts)
    print(f"\nJudging {len(to_judge)} explanations with {JUDGE_MODEL} ({reused} judged before)", flush=True)
    with verdicts_path.open("a", encoding="utf-8") as saved:
        for n, row in enumerate(to_judge, 1):
            done = verdicts.get((row["setting"], row["pr"]))
            row["judge"] = done or judge(llm, why[row["id"]], row["hit"])
            if not done:
                saved.write(json.dumps({"setting": row["setting"], "pr": row["pr"], "judge": row["judge"]}) + "\n")
                saved.flush()
            if n % 20 == 0:
                print(f"  judged {n} of {len(to_judge)}", flush=True)


def label_matches(label: dict, bug_id: str, comment: str) -> bool:
    """A reference label belongs to one review comment: its whole text ("comment"), or, in labels that
    only kept the opening words, any comment starting with them ("comment_starts"). Opening words
    alone can match a comment that goes on to say the opposite (PR #10: "...causing slices to skip
    over one byte" and "...causing slices to overlap by one byte")."""
    if label["id"] != bug_id:
        return False
    return comment == label["comment"] if "comment" in label else comment.startswith(label["comment_starts"])


def judge_agreement(rows: list[dict], labels: list[dict] | None = None) -> str:
    """How often the judge matches the reference labels in eval/judge_labels.json, for the comments both
    graded, per label writer ("by": the first labels were written by the builder, Claude Code, not a
    person; bakeoff/labels_to_check.py adds people's). A comment that several settings repeat word for
    word and the judge grades the same way counts once."""
    if labels is None:
        labels = json.loads(LABELS.read_text(encoding="utf-8"))
    graded: dict[str, set] = {}
    for i, label in enumerate(labels):
        for r in rows:
            if r.get("judge") and label_matches(label, r["id"], r["hit"]["comment"]):
                graded.setdefault(label["by"], set()).add((i, r["hit"]["comment"], r["judge"]["verdict"] == label["label"]))
    if not graded:
        return "No labelled comments came up in this run, so the judge's agreement couldn't be checked."
    return ("The judge agreed with the reference labels (eval/judge_labels.json) on " + "; ".join(
        f"{sum(1 for *_, same in pairs if same)} of {len(pairs)} comments labelled by {by}"
        for by, pairs in graded.items()) + ".")


def full_name(model: str) -> str:
    """Ollama's name for a model: a name without a tag means ":latest" (`ollama create pr-reviewer-4b`
    is listed as pr-reviewer-4b:latest)."""
    return model if ":" in model else f"{model}:latest"


def installed_models(ollama_url: str) -> set[str]:
    """The full names of the models Ollama has."""
    try:
        r = httpx.get(f"{ollama_url.rstrip('/')}/api/tags", timeout=10)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise SystemExit(f"Can't reach Ollama at {ollama_url}: start the Ollama app and try again ({exc})") from None
    return {full_name(m["name"]) for m in r.json().get("models", [])}


def how_to_get(model: str) -> str:
    if model == FINE_TUNED:
        return 'train it in Colab, then import it into Ollama (README.md, "Use the trained model")'
    return f"ollama pull {model}"


def keep_installed(settings: list[tuple], installed: set[str], chosen: bool) -> list[tuple]:
    """The settings whose model Ollama has (installed: full names). chosen = picked by hand with --only
    or --quick: then a missing model stops the run before any review, not when its setting comes up
    an hour in. The full run skips those settings and says which, as some models are optional
    (qwen3:8b, bonsai-2:9b, the fine-tuned one); it stops only if none are left."""
    missing = [st for st in settings if full_name(st[1]) not in installed]
    if not missing:
        return settings
    listed = "\n".join(f"  setting {SETTINGS.index(st)}, {st[0]}: {how_to_get(st[1])}" for st in missing)
    kept = [st for st in settings if st not in missing]
    if chosen or not kept:
        raise SystemExit(f"Ollama doesn't have the model for these settings, so nothing was run:\n{listed}")
    print(f"Skipping these settings, as Ollama doesn't have their model:\n{listed}\n", flush=True)
    return kept


def run() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Score reviewer settings on the eval set.")
    parser.add_argument("--quick", action="store_true", help="only the default setting")
    parser.add_argument("--rejudge", help="re-run only the judge on the reviews saved in this .jsonl file")
    parser.add_argument("--resume", help="finish a run that stopped: keep the reviews already in this .jsonl, "
                                         "do the rest (same settings as the first time), then judge")
    parser.add_argument("--only", help="comma-separated setting numbers to run, counting from 0 (e.g. 0,1)")
    args = parser.parse_args()

    s = load_settings(require_github=False)
    rows: list[dict] = []
    if args.rejudge:
        rows = [json.loads(line) for line in Path(args.rejudge).read_text(encoding="utf-8").splitlines() if line]
        # Labels come from the file, so runs made with older SETTINGS can still be re-judged.
        settings = [(label,) for label in dict.fromkeys(r["setting"] for r in rows)]
    elif args.only:
        settings = [SETTINGS[int(i)] for i in args.only.split(",")]
    else:
        settings = SETTINGS[:1] if args.quick else SETTINGS
    if not args.rejudge:  # checked first, before the 43 pull requests are fetched
        settings = keep_installed(settings, installed_models(s.ollama_url), chosen=bool(args.only or args.quick))

    gh = GitHub(s.github_repo, s.github_token)
    index = CodeIndex(INDEX_PATH, OllamaEmbedder(s.ollama_url, s.embed_model))
    key = [k for k in json.loads((ROOT / "eval" / "answer_key.json").read_text(encoding="utf-8")) if k.get("eval", True)]
    why = {b["id"]: b.get("why_it_is_a_bug", "") for b in json.loads((ROOT / "eval" / "planted_bugs.json").read_text(encoding="utf-8"))}
    pulls = {k["pr"]: gh.pull(k["pr"]) for k in key}

    if args.resume:
        if args.rejudge:
            parser.error("use --resume or --rejudge, not both")
        out = Path(args.resume).with_suffix("")  # the report goes next to the run it finishes
        rows = [json.loads(line) for line in Path(args.resume).read_text(encoding="utf-8").splitlines() if line]
    else:
        out = ROOT / "bakeoff" / "results" / f"eval-{dt.datetime.now().strftime('%Y-%m-%d_%H%M')}"
    stamp = out.name.removeprefix("eval-")
    done = {(r["setting"], r["pr"]) for r in rows}
    # Every review is saved as soon as it's done: the first 43-PR run lost all its reviews (about 40
    # minutes of work) when the model returned an empty answer at PR #37, as it only saved at the end.
    with (contextlib.nullcontext() if args.rejudge else out.with_suffix(".jsonl").open("a", encoding="utf-8")) as saved:
        for label, model, mode, think, hide, security in ([] if args.rejudge else settings):
            llm = Ollama(s.ollama_url, model, s.num_ctx)
            retriever = Retriever(index, mode=mode) if mode else None
            for k in key:
                if (label, k["pr"]) in done:
                    continue
                pr = dict(pulls[k["pr"]])
                if hide:
                    pr.update(title="(hidden for this experiment)", body="")
                review = review_pull(gh, llm, k["pr"], retriever=retriever, think=think, security=security, pr=pr)
                comments = [c.model_dump() for c in review.comments]
                hit = None
                if k["line"] is not None:
                    near = [c for c in comments if c["file"] == k["path"] and abs(c["line"] - k["line"]) <= LINE_WINDOW]
                    hit = min(near, key=lambda c: abs(c["line"] - k["line"])) if near else None
                row = {"setting": label, "pr": k["pr"], "id": k["id"], "clean": k["line"] is None,
                       "comments": comments, "hit": hit, "seconds": review.seconds,
                       "prompt_tokens": sum(f.prompt_tokens for f in review.files),
                       "warnings": [w for f in review.files for w in f.warnings]}
                if security:  # which files were reviewed a second time, and why
                    row["escalated"] = {f.path: f.escalated for f in review.files if f.escalated}
                rows.append(row)
                saved.write(json.dumps(row, default=str) + "\n")
                saved.flush()
                shown = (f"line {hit['line']} {hit['severity']}" if hit else
                         ("clean, " + (f"{len(comments)} false alarm(s)" if comments else "no comments"))
                         if k["line"] is None else "missed")
                notes = (" (thought again)" if row.get("escalated") else "") + (" (warning)" if row["warnings"] else "")
                print(f"{label:44} PR #{k['pr']:<3} {shown}{notes}", flush=True)
    if not args.rejudge:
        print(f"\nReviews saved to {out.with_suffix('.jsonl')} (finish an interrupted run with --resume)", flush=True)

    judge_rows(Ollama(s.ollama_url, JUDGE_MODEL, s.num_ctx), rows, why, out.parent / f"{out.name}-judge.jsonl",
               again=bool(args.rejudge))

    # CI is read last: hours after the PRs were opened, their CI is more likely finished, and the
    # 60-an-hour quota has had time to refill. Without main's result there's no telling which failures
    # are new (urllib3 1.x fails everywhere), so CI counts as unknown for every PR rather than as failed.
    on_main = failed_checks(s.github_repo, gh.branch_sha("main"))
    ci = {k["pr"]: None if on_main is None else ci_failed(s.github_repo, pulls[k["pr"]]["head"]["sha"], on_main)
          for k in key}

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

    # Security bugs vs the rest: the thinking security pass (Phase 6) is judged on the first column pair.
    category = {k["id"]: k["category"] for k in key}
    by_category = []
    for label, *_ in settings:
        mine = [r for r in rows if r["setting"] == label and not r["clean"]]
        cells = []
        for cat in ("security", "bug"):
            group = [r for r in mine if category.get(r["id"]) == cat]
            found = sum(1 for r in group if r["hit"])
            correct = sum(1 for r in group if r["hit"] and r.get("judge", {}).get("verdict") == "correct")
            cells.append(f"{found}/{len(group)} | {correct}/{len(group)}")
        by_category.append(f"| {label} | " + " | ".join(cells) + " |")

    # How choosy the security pass was: PRs it reviewed a second time, by kind of PR.
    escalations = []
    for label, *_ in settings:
        mine = [r for r in rows if r["setting"] == label]
        if not any("escalated" in r for r in mine):  # only security-pass runs record it
            continue
        groups = {"security-bug PRs": [r for r in mine if not r["clean"] and category.get(r["id"]) == "security"],
                  "other bug PRs": [r for r in mine if not r["clean"] and category.get(r["id"]) != "security"],
                  "clean PRs": [r for r in mine if r["clean"]]}
        twice = sum(1 for r in mine if r["escalated"])
        escalations.append(f"{label}: reviewed again with thinking on {twice} of {len(mine)} PRs (" + ", ".join(
            f"{sum(1 for r in group if r['escalated'])} of {len(group)} {name}" for name, group in groups.items()) + ").")
    # Reviews that needed a second try (thinking used up the context window, so the answer came
    # without thinking): listed so a thinking setting's numbers aren't read as pure thinking.
    for label, *_ in settings:
        warned = [r for r in rows if r["setting"] == label and r.get("warnings")]
        if warned:
            escalations.append(f"{label}: {len(warned)} PR(s) with a warning (" + "; ".join(
                f"#{r['pr']}: {r['warnings'][0]}" for r in warned) + ").")

    bug_keys = [k for k in key if k["line"] is not None]

    def ci_summary(keys: list[dict]) -> str:
        known = [k for k in keys if ci[k["pr"]] is not None]
        return (f"{sum(1 for k in known if ci[k['pr']])} of {len(known)} (" +
                ", ".join(f"#{k['pr']} {'failed' if ci[k['pr']] else 'passed'}" for k in known) + ")")

    ci_line = ("requests' own tests (test jobs that pass on main) failed on "
               f"{ci_summary(bug_keys)} planted-bug PRs and on "
               f"{ci_summary([k for k in key if k['line'] is None])} clean PRs with finished CI.")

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
        "| Setting | Security bugs: line hit | Security bugs: explained | Other bugs: line hit | Other bugs: explained |",
        "|---|---|---|---|---|",
        *by_category,
        "",
        *[line + "\n" for line in escalations],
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
    print("\n" + "\n".join(summary) + "\n\n" + "\n".join(by_category) + "\n\n"
          + "".join(line + "\n\n" for line in escalations) + ci_line + "\n"
          + judge_agreement(rows) + f"\n\nReport: {out.with_suffix('.md')}")


def main() -> None:
    # A full run takes hours; the first 43-PR run stopped for 12 hours while the laptop slept.
    keep_awake(True)
    try:
        run()
    finally:
        keep_awake(False)


if __name__ == "__main__":
    main()
