"""Command line.

    python -m prbot show-prompt 3     what the model would see for PR #3 (no model call)
    python -m prbot review 3          review PR #3 and print the result; nothing is posted
    python -m prbot review 3 --post   ...and post it on GitHub as one review
"""

from __future__ import annotations

import argparse
import sys

from .config import load_settings
from .diff import parse_diff
from .github import GitHub
from .llm import Ollama
from .post import review_payload
from .review import build_messages, estimated_tokens, review_pull, review_schema


def cmd_show_prompt(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    gh = GitHub(s.github_repo, s.github_token)
    pr = gh.pull(args.number)
    for fd in parse_diff(gh.pull_diff(args.number)):
        messages = build_messages(pr, fd)
        allowed = review_schema(fd)["properties"]["comments"]["items"]["properties"]["line"]["enum"]
        print(f"===== {fd.path}: about {estimated_tokens(messages)} prompt tokens")
        print(messages[1]["content"])
        print(f"Lines the schema allows: {allowed}\n")


def cmd_review(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    model = args.model or s.model
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    review = review_pull(gh, llm, args.number, keep_nits=args.keep_nits)

    print(f"PR #{review.number}: {review.title}  (commit {review.head_sha[:7]}, model {model})")
    for f in review.files:
        speed = f"{f.tokens_per_second:.1f} tok/s" if f.tokens_per_second else "? tok/s"
        print(f"\n{f.path}: {len(f.comments)} comment(s), {f.dropped} nit/style comment(s) dropped, "
              f"{f.seconds:.1f} s, {f.prompt_tokens} prompt tokens, {speed}")
        for c in f.comments:
            print(f"  line {c.line} [{c.severity} / {c.category}] {c.comment}")
            if c.suggestion:
                print("    fix: " + c.suggestion.strip().replace("\n", "\n         "))
        for w in f.warnings:
            print(f"  warning: {w}")
    if review.skipped_files:
        print("\nNot reviewed (not Python): " + ", ".join(review.skipped_files))

    if not args.post:
        print("\nNothing posted. Add --post to post this review on GitHub.")
        return
    if not s.github_token:
        sys.exit("Posting needs GITHUB_TOKEN in .env.")
    body, comments = review_payload(review, model)
    posted = gh.create_review(review.number, review.head_sha, body, comments)
    print(f"\nPosted: {posted.get('html_url')}")


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    parser = argparse.ArgumentParser(prog="python -m prbot", description="Local AI code reviewer for GitHub pull requests.")
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show-prompt", help="print what the model would see for a PR (no model call)")
    show.add_argument("number", type=int)
    show.set_defaults(run=cmd_show_prompt)

    review = sub.add_parser("review", help="review a PR with the local model")
    review.add_argument("number", type=int)
    review.add_argument("--post", action="store_true", help="post the review on GitHub")
    review.add_argument("--model", help="Ollama model (default: REVIEW_MODEL in .env, else qwen3:8b)")
    review.add_argument("--keep-nits", action="store_true", help="keep 'nit' and 'style' comments")
    review.set_defaults(run=cmd_review)

    args = parser.parse_args(argv)
    args.run(args)
