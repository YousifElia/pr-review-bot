"""Command line.

    python -m prbot show-prompt 3     what the model would see for PR #3 (no model call)
    python -m prbot review 3          review PR #3 and print it; nothing is posted
    python -m prbot review 3 --post   ...post it on GitHub as one review, and log it
    python -m prbot watch             away mode: review every new PR or commit (dry run)
    python -m prbot watch --post      ...and post those reviews on GitHub
    python -m prbot chat              the chat page at http://127.0.0.1:7860
    python -m prbot ask "question"    one question to the chatbot, from the terminal
    python -m prbot activity          the activity log for the last 24 hours
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from .agent import Agent, ToolStep, Tools
from .config import DB_PATH, load_settings
from .diff import parse_diff
from .github import GitHub
from .jobs import describe_counts, run_review_job
from .llm import Ollama
from .review import PullReview, build_messages, estimated_tokens, review_pull, review_schema
from .store import Store, local_time
from .watcher import watch


def print_review(review: PullReview, model: str) -> None:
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
    if not args.post:
        print_review(review_pull(gh, llm, args.number, keep_nits=args.keep_nits), model)
        print("\nNothing posted. Add --post to post this review on GitHub.")
        return
    if not s.github_token:
        sys.exit("Posting needs GITHUB_TOKEN in .env.")
    result = run_review_job(gh, llm, Store(DB_PATH), args.number, post=True, source="cli", keep_nits=args.keep_nits)
    print_review(result.review, model)
    print(f"\nPosted: {result.url}")


def cmd_watch(args: argparse.Namespace) -> None:
    s = load_settings()
    model = args.model or s.model
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    store = Store(DB_PATH)
    llm.capabilities()  # stops right away if the model isn't downloaded
    mode = "posting reviews" if args.post else "dry run, nothing is posted"

    def review(pr: dict) -> None:
        try:
            result = run_review_job(gh, llm, store, pr["number"], post=args.post, source="watcher", pr=pr)
        except Exception as exc:
            print(f"{datetime.now():%H:%M} PR #{pr['number']}: review failed: {exc}", flush=True)
            raise
        where = f" -> {result.url}" if result.url else ""
        print(f"{datetime.now():%H:%M} PR #{pr['number']}: {describe_counts(result.comments)}{where}", flush=True)

    print(f"Watching {s.github_repo} every {args.interval} s with {model} ({mode}). Press Ctrl+C to stop.", flush=True)
    try:
        watch(gh, store, review, interval=args.interval, once=args.once, describe=f" with {model} ({mode})",
              log=lambda msg: print(f"{datetime.now():%H:%M} {msg}", flush=True), posting=args.post)
    except KeyboardInterrupt:
        print("Stopped.")


def cmd_chat(args: argparse.Namespace) -> None:
    from .chat_app import run_chat  # Gradio is slow to import, so only load it for this command

    run_chat(port=args.port, model=args.model)


def cmd_ask(args: argparse.Namespace) -> None:
    """One question to the chatbot from the terminal; prints each tool call, then the answer.
    Unlike the chat page, it doesn't count as a visit."""
    s = load_settings()
    model = args.model or s.model
    store = Store(DB_PATH)
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    day_ago = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    previous = store.get_state("last_chat_visit", day_ago)
    tools = Tools(store, gh, lambda n, post: run_review_job(gh, llm, store, n, post=post, source="chat"), previous)
    for step in Agent(llm, tools, s.github_repo, previous).run([], args.question):
        if isinstance(step, ToolStep):
            arguments = ", ".join(f"{k}={v!r}" for k, v in step.arguments.items())
            print(f"[tool] {step.name}({arguments}) -> {json.dumps(step.result, default=str)[:400]}")
        else:
            print(step.text)


def cmd_activity(args: argparse.Namespace) -> None:
    since = (datetime.now(timezone.utc) - timedelta(hours=args.hours)).isoformat(timespec="seconds")
    events = Store(DB_PATH).events_since(since, limit=500)
    for e in events:
        print(f"{local_time(e['at'])}  {e['summary']}")
    if not events:
        print(f"No activity in the last {args.hours} hours.")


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

    watcher = sub.add_parser("watch", help="away mode: review every new PR or commit")
    watcher.add_argument("--post", action="store_true", help="post the reviews on GitHub (default: dry run)")
    watcher.add_argument("--interval", type=int, default=60, help="seconds between checks (default 60)")
    watcher.add_argument("--once", action="store_true", help="check once and exit")
    watcher.add_argument("--model", help="Ollama model (default: REVIEW_MODEL in .env, else qwen3:8b)")
    watcher.set_defaults(run=cmd_watch)

    chat = sub.add_parser("chat", help="open the chat page")
    chat.add_argument("--port", type=int, default=7860)
    chat.add_argument("--model", help="Ollama model (default: REVIEW_MODEL in .env, else qwen3:8b)")
    chat.set_defaults(run=cmd_chat)

    ask = sub.add_parser("ask", help="ask the chatbot one question from the terminal")
    ask.add_argument("question")
    ask.add_argument("--model", help="Ollama model (default: REVIEW_MODEL in .env, else qwen3:8b)")
    ask.set_defaults(run=cmd_ask)

    activity = sub.add_parser("activity", help="print the activity log")
    activity.add_argument("--hours", type=int, default=24)
    activity.set_defaults(run=cmd_activity)

    args = parser.parse_args(argv)
    args.run(args)
