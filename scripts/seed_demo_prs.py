"""Plant known bugs in the demo repo: one branch, one commit and one pull request per bug.

The bugs are listed in eval/planted_bugs.json. For each one, the script replaces an exact
snippet of real requests code, opens a PR, and records where the bug is in eval/answer_key.json.
That file is the answer key for scoring reviews (precision and recall) in Phase 4.

    .venv\\Scripts\\python scripts\\seed_demo_prs.py                 # plant every bug not planted yet
    .venv\\Scripts\\python scripts\\seed_demo_prs.py --only <bug id>  # just one

It refuses to run unless the repo name contains "demo", so it can't plant bugs in a real project.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from prbot.config import load_settings  # noqa: E402
from prbot.github import GitHub  # noqa: E402

SPEC = ROOT / "eval" / "planted_bugs.json"
KEY = ROOT / "eval" / "answer_key.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Plant known bugs in the demo repo as pull requests.")
    parser.add_argument("--only", help="plant just this bug id")
    args = parser.parse_args()

    settings = load_settings()
    if "demo" not in settings.github_repo.split("/")[-1]:
        sys.exit(f"Refusing to plant bugs in {settings.github_repo}: the repo name must contain 'demo'.")
    gh = GitHub(settings.github_repo, settings.github_token)
    base = gh.repo_info()["default_branch"]
    base_sha = gh.branch_sha(base)

    bugs = json.loads(SPEC.read_text(encoding="utf-8"))
    key = json.loads(KEY.read_text(encoding="utf-8")) if KEY.exists() else []
    planted = {entry["id"]: entry for entry in key}

    for bug in bugs:
        if args.only and bug["id"] != args.only:
            continue
        if bug["id"] in planted:
            print(f"{bug['id']}: already planted as PR #{planted[bug['id']]['pr']}")
            continue

        text, blob_sha = gh.get_file(bug["path"], base)
        hits = text.count(bug["find"])
        if hits != 1:
            print(f"{bug['id']}: the snippet appears {hits} times in {bug['path']} (expected exactly once); skipped")
            continue
        line = text[: text.index(bug["find"])].count("\n") + 1 + bug.get("bug_line_offset", 0)

        if not gh.branch_exists(bug["branch"]):
            gh.create_branch(bug["branch"], base_sha)
        gh.put_file(bug["path"], bug["branch"], text.replace(bug["find"], bug["replace"], 1), blob_sha, bug["commit_message"])
        pr = gh.create_pull(bug["title"], bug["body"], head=bug["branch"], base=base)

        key.append({"id": bug["id"], "pr": pr["number"], "path": bug["path"], "line": line,
                    "category": bug["category"], "branch": bug["branch"]})
        KEY.write_text(json.dumps(key, indent=2) + "\n", encoding="utf-8")
        print(f"{bug['id']}: PR #{pr['number']} {pr['html_url']}  (bug at {bug['path']}:{line})")


if __name__ == "__main__":
    main()
