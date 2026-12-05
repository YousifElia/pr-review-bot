"""Compare requests' own CI tests with the bot, PR by PR, on the eval set.

    .venv\\Scripts\\python bakeoff\\ci_vs_bot.py bakeoff\\results\\eval-<stamp>.jsonl
    .venv\\Scripts\\python bakeoff\\ci_vs_bot.py bakeoff\\results\\eval-<stamp>.jsonl --setting "qwen3.5:4b, thinking"

For each planted bug: did a test job that passes on main fail (D42), did the bot comment on the bug
line, and did the judge rate the explanation correct. For clean PRs: did the tests fail, did the
bot comment. CI comes from GitHub's public API and is cached once finished (data/ci_cache.json).
Writes <eval file>-ci.md next to the eval report.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bakeoff"))

from eval_run import SETTINGS, ci_failed, failed_checks  # noqa: E402
from prbot.config import load_settings  # noqa: E402
from prbot.github import GitHub  # noqa: E402


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Compare requests' CI tests with the bot on the eval set.")
    parser.add_argument("jsonl", help="reviews saved by eval_run.py")
    parser.add_argument("--setting", default=SETTINGS[0][0], help="which reviewer setting to compare (default: the default)")
    args = parser.parse_args()

    s = load_settings(require_github=False)
    gh = GitHub(s.github_repo, s.github_token)
    key = [k for k in json.loads((ROOT / "eval" / "answer_key.json").read_text(encoding="utf-8")) if k.get("eval", True)]
    rows = [json.loads(line) for line in Path(args.jsonl).read_text(encoding="utf-8").splitlines() if line]
    mine = {r["pr"]: r for r in rows if r["setting"] == args.setting}
    if not mine:
        sys.exit(f"No reviews for setting {args.setting!r} in {args.jsonl}")
    on_main = failed_checks(s.github_repo, gh.branch_sha("main"))
    if on_main is None:
        sys.exit("Can't read main's CI result right now (rate limit, or its test jobs are still running). "
                 "Without it, failures that also happen on main would count against every PR. Try again later.")

    table, tally = [], {"tests": 0, "found": 0, "explained": 0, "either": 0, "neither": 0, "running": 0}
    clean_tests, clean_bot, clean_total = 0, 0, 0
    for k in key:
        tests = ci_failed(s.github_repo, gh.pull(k["pr"])["head"]["sha"], on_main)
        r = mine.get(k["pr"])
        tests_cell = "still running" if tests is None else ("failed" if tests else "passed")
        if k["line"] is None:  # clean PR
            clean_total += 1
            clean_tests += bool(tests)
            clean_bot += bool(r and r["comments"])
            table.append(f"| #{k['pr']} | {k['id']} | clean | {tests_cell} | "
                         f"{len(r['comments']) if r else '?'} comment(s) | - |")
            continue
        found = bool(r and r["hit"])
        explained = found and r.get("judge", {}).get("verdict") == "correct"
        tally["running"] += tests is None
        tally["tests"] += bool(tests)
        tally["found"] += found
        tally["explained"] += explained
        tally["either"] += bool(tests) or explained
        tally["neither"] += tests is False and not explained
        table.append(f"| #{k['pr']} | {k['id']} | {k['category']} | {tests_cell} | {'yes' if found else 'no'} | "
                     f"{'yes' if explained else ('partly/wrong' if found else '-')} |")

    bugs = sum(1 for k in key if k["line"] is not None)
    summary = (f"Planted bugs: {bugs}. requests' own tests caught {tally['tests']}"
               + (f" ({tally['running']} still running)" if tally["running"] else "")
               + f"; the bot ({args.setting}) found the line on {tally['found']} and explained {tally['explained']} correctly. "
               f"Caught by the tests or explained by the bot: {tally['either']}; neither: {tally['neither']}. "
               f"Clean PRs: tests failed on {clean_tests} of {clean_total}, the bot commented on {clean_bot}.")
    out = Path(args.jsonl).with_name(Path(args.jsonl).stem + "-ci.md")
    out.write_text("\n".join([
        f"# requests' CI tests vs the bot ({Path(args.jsonl).name})",
        "",
        "A PR counts as caught by the tests only if a test job failed that passes on main (D42), in every run",
        "of it on that commit (D49: each commit runs CI twice, and one failed run is a flaky test); a job",
        "that hit CI's 10-minute limit counts as failed (a hanging test).",
        "",
        summary,
        "",
        "| PR | Change | Category | requests' tests | Bot: bug line | Bot: explained (judge) |",
        "|---|---|---|---|---|---|",
        *table,
        "",
    ]), encoding="utf-8")
    print(summary + f"\n\nWritten to {out}")


if __name__ == "__main__":
    main()
