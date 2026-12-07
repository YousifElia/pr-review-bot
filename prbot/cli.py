"""Command line.

    python -m prbot index             build or update the code index used for RAG
    python -m prbot search "query"    search the code index (by meaning, keywords and names)
    python -m prbot show-prompt 3     what the model would see for PR #3 (no model call)
    python -m prbot review 3          review PR #3 and print it; nothing is posted
    python -m prbot review 3 --post   ...post it on GitHub as one review, and log it
    python -m prbot watch             away mode: review every new PR or commit (dry run)
    python -m prbot watch --post      ...and post those reviews on GitHub
    python -m prbot watch --new-only  leave the PRs already open alone; only new PRs and commits
    python -m prbot chat             the chat page at http://127.0.0.1:7860
    python -m prbot ask "question"    one question to the chatbot, from the terminal
    python -m prbot fix 4             propose a fix for the bot's findings on PR #4 (changes nothing)
    python -m prbot fix 4 --apply     commit that proposed fix to the PR's branch
    python -m prbot activity          the activity log for the last 24 hours

Reviews leave out related code by default: on the 12-PR eval set, related code halved the number
of correct explanations (bakeoff/results/eval-2026-12-02_0948.md). Add --rag to include it.
The chat's search_code tool uses the code index whenever it exists.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from . import fixer
from .agent import Agent, ToolStep, Tools
from .config import DB_PATH, INDEX_PATH, REPO_DIR, Settings, load_settings
from .diff import parse_diff
from .github import GitHub
from .jobs import describe_counts, run_review_job
from .llm import Ollama
from .rag import CodeIndex, OllamaEmbedder, Retriever
from .review import (PullReview, build_messages, earlier_findings, earlier_section, estimated_tokens, review_pull,
                     review_schema)
from .store import Store, local_time
from .watcher import watch


def open_index(s: Settings) -> CodeIndex:
    return CodeIndex(INDEX_PATH, OllamaEmbedder(s.ollama_url, s.embed_model))


def make_retriever(s: Settings, use_rag: bool) -> Retriever | None:
    if not use_rag:
        return None
    if not INDEX_PATH.exists() or open_index(s).count() == 0:
        print("No code index yet, so reviews won't include related code. Build it with: python -m prbot index",
              file=sys.stderr)
        return None
    return Retriever(open_index(s))


def stored_findings(number: int, head_sha: str) -> list[dict]:
    """What the bot's reviews of this PR's older commits found (D57), so `review N` and `show-prompt N`
    use the prompt the watcher would. Nothing when this laptop has no database yet."""
    return Store(DB_PATH).earlier_findings(number, head_sha) if DB_PATH.exists() else []


def print_review(review: PullReview, model: str) -> None:
    print(f"PR #{review.number}: {review.title}  (commit {review.head_sha[:7]}, model {model})")
    for f in review.files:
        speed = f"{f.tokens_per_second:.1f} tok/s" if f.tokens_per_second else "? tok/s"
        print(f"\n{f.path}: {len(f.comments)} comment(s), {f.dropped} nit/style comment(s) dropped, "
              f"{f.seconds:.1f} s, {f.prompt_tokens} prompt tokens, {speed}")
        print(f"  related code shown: {', '.join(f.context) or 'none'}")
        if f.earlier:
            print(f"  told what earlier reviews of this PR flagged: {', '.join(f.earlier)}")
        for c in f.comments:
            print(f"  line {c.line} [{c.severity} / {c.category}] {c.comment}")
            if c.suggestion:
                print("    fix: " + c.suggestion.strip().replace("\n", "\n         "))
        for w in f.warnings:
            print(f"  warning: {w}")
    if review.skipped_files:
        print("\nNot reviewed (not Python): " + ", ".join(review.skipped_files))


def cmd_index(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    if (REPO_DIR / ".git").exists():
        subprocess.run(["git", "-C", str(REPO_DIR), "pull", "--ff-only", "--quiet"], check=True)
    else:
        url = f"https://github.com/{s.github_repo}.git"
        subprocess.run(["git", "clone", "--depth", "1", "--quiet", url, str(REPO_DIR)], check=True)
    commit = subprocess.run(["git", "-C", str(REPO_DIR), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    index = open_index(s)
    if index.indexed_commit() == commit and not args.force:
        print(f"The index is up to date: {index.count()} chunks at commit {commit[:7]}.")
        return
    start = time.time()
    files, chunks = index.build(REPO_DIR, commit)
    print(f"Indexed {chunks} chunks from {files} files at commit {commit[:7]} in {time.time() - start:.0f} s.")


def cmd_search(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    if not INDEX_PATH.exists():
        sys.exit("No code index yet. Run: python -m prbot index")
    for c in open_index(s).search(args.query, k=args.k):
        print(f"{c.path}:{c.start}-{c.end}  {c.qualname}")


def cmd_show_prompt(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    gh = GitHub(s.github_repo, s.github_token)
    retriever = make_retriever(s, args.rag)
    pr = gh.pull(args.number)
    earlier = stored_findings(args.number, pr["head"]["sha"])
    for fd in parse_diff(gh.pull_diff(args.number)):
        context, names = retriever.context_for(fd) if retriever else ("", [])
        messages = build_messages(pr, fd, context, earlier_section(earlier_findings(fd.path, earlier)))
        allowed = review_schema(fd)["properties"]["comments"]["items"]["properties"]["line"]["enum"]
        print(f"===== {fd.path}: about {estimated_tokens(messages)} prompt tokens; "
              f"related code: {', '.join(names) or 'none'}")
        print(messages[1]["content"])
        print(f"Lines the schema allows: {allowed}\n")


def cmd_review(args: argparse.Namespace) -> None:
    s = load_settings(require_github=False)
    model = args.model or s.model
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    retriever = make_retriever(s, args.rag)
    if not args.post:
        pr = gh.pull(args.number)
        print_review(review_pull(gh, llm, args.number, keep_nits=args.keep_nits, pr=pr, retriever=retriever,
                                 think=args.think, security=args.security_pass,
                                 earlier=stored_findings(args.number, pr["head"]["sha"])), model)
        print("\nNothing posted. Add --post to post this review on GitHub.")
        return
    if not s.github_token:
        sys.exit("Posting needs GITHUB_TOKEN in .env.")
    result = run_review_job(gh, llm, Store(DB_PATH), args.number, post=True, source="cli",
                            keep_nits=args.keep_nits, retriever=retriever, think=args.think,
                            security=args.security_pass)
    print_review(result.review, model)
    print(f"\nPosted: {result.url}")


def cmd_watch(args: argparse.Namespace) -> None:
    s = load_settings()
    model = args.model or s.model
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    store = Store(DB_PATH)
    retriever = make_retriever(s, args.rag)
    llm.capabilities()  # stops right away if the model isn't downloaded
    mode = "posting reviews" if args.post else "dry run, nothing is posted"
    if args.new_only:
        mode += "; only new PRs and commits"

    def review(pr: dict) -> None:
        try:
            result = run_review_job(gh, llm, store, pr["number"], post=args.post, source="watcher", pr=pr,
                                    retriever=retriever, think=args.think, security=args.security_pass)
        except Exception as exc:
            print(f"{datetime.now():%H:%M} PR #{pr['number']}: review failed: {exc}", flush=True)
            raise
        where = f" -> {result.url}" if result.url else ""
        print(f"{datetime.now():%H:%M} PR #{pr['number']}: {describe_counts(result.comments)}{where}", flush=True)

    rag = "with related code" if retriever else "without related code"
    print(f"Watching {s.github_repo} every {args.interval} s with {model}, {rag} ({mode}). Press Ctrl+C to stop.",
          flush=True)
    try:
        watch(gh, store, review, interval=args.interval, once=args.once, describe=f" with {model} ({mode})",
              log=lambda msg: print(f"{datetime.now():%H:%M} {msg}", flush=True), posting=args.post,
              new_only=args.new_only)
    except KeyboardInterrupt:
        print("Stopped.")


def cmd_chat(args: argparse.Namespace) -> None:
    from .chat_app import run_chat  # Gradio is slow to import, so only load it for this command

    run_chat(port=args.port, model=args.model, use_rag=not args.no_rag)


def cmd_ask(args: argparse.Namespace) -> None:
    """One question to the chatbot from the terminal; prints each tool call, then the answer.
    Unlike the chat page, it doesn't count as a visit."""
    s = load_settings()
    model = args.model or s.model
    store = Store(DB_PATH)
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    index = make_retriever(s, not args.no_rag)  # for search_code only; reviews don't use related code (D14)
    day_ago = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    previous = store.get_state("last_chat_visit", day_ago)
    tools = Tools(store, gh,
                  lambda n, post: run_review_job(gh, llm, store, n, post=post, source="chat"),
                  previous, search=index.index.search if index else None,
                  propose=lambda n: fixer.propose(gh, llm, store, n))
    for step in Agent(llm, tools, s.github_repo, previous).run([], args.question):
        if isinstance(step, ToolStep):
            arguments = ", ".join(f"{k}={v!r}" for k, v in step.arguments.items())
            print(f"[tool] {step.name}({arguments}) -> {json.dumps(step.result, default=str)[:400]}")
        else:
            print(step.text)


def cmd_fix(args: argparse.Namespace) -> None:
    s = load_settings()
    gh = GitHub(s.github_repo, s.github_token)
    store = Store(DB_PATH)
    if args.apply:
        result = fixer.apply(gh, store, args.number)
        if "error" in result:
            sys.exit(f"Nothing was committed: {result['error']}.")
        print("Committed:\n" + "\n".join(result["commits"]))
        return
    llm = Ollama(s.ollama_url, args.model or s.model, s.num_ctx)
    result = fixer.propose(gh, llm, store, args.number, think=not args.no_think)
    if "error" in result:
        sys.exit(result["error"])
    for f in result["fixes"]:
        status = "ok" if f["ok"] else f["reason"]
        print(f"{f['path']} line {f['line']}: {f['explanation']}  [{status}]")
    print("\n" + (result["diff"] or "(no usable fix)"))
    if result["diff"]:
        print(f"Nothing has changed on GitHub. To commit this to the PR branch: python -m prbot fix {args.number} --apply")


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
    model_help = "Ollama model (default: REVIEW_MODEL in .env, else qwen3.5:4b)"

    index = sub.add_parser("index", help="build or update the code index used for RAG")
    index.add_argument("--force", action="store_true", help="rebuild even if the index is up to date")
    index.set_defaults(run=cmd_index)

    search = sub.add_parser("search", help="search the code index")
    search.add_argument("query")
    search.add_argument("-k", type=int, default=5, help="number of results (default 5)")
    search.set_defaults(run=cmd_search)

    show = sub.add_parser("show-prompt", help="print what the model would see for a PR (no model call)")
    show.add_argument("number", type=int)
    show.add_argument("--rag", action="store_true", help="include related code from the index")
    show.set_defaults(run=cmd_show_prompt)

    review = sub.add_parser("review", help="review a PR with the local model")
    review.add_argument("number", type=int)
    review.add_argument("--post", action="store_true", help="post the review on GitHub")
    review.add_argument("--model", help=model_help)
    review.add_argument("--keep-nits", action="store_true", help="keep 'nit' and 'style' comments")
    review.add_argument("--rag", action="store_true", help="include related code from the index (worse on our eval set)")
    review.add_argument("--think", action="store_true", help="let the model reason first (fewer false alarms, ~6x slower)")
    review.add_argument("--security-pass", action="store_true",
                        help="quick review first, then think again on files that touch auth, cookies, proxies, redirects or TLS")
    review.set_defaults(run=cmd_review)

    watcher = sub.add_parser("watch", help="away mode: review every new PR or commit")
    watcher.add_argument("--post", action="store_true", help="post the reviews on GitHub (default: dry run)")
    watcher.add_argument("--interval", type=int, default=60, help="seconds between checks (default 60)")
    watcher.add_argument("--once", action="store_true", help="check once and exit")
    watcher.add_argument("--new-only", action="store_true",
                         help="leave the PRs already open alone; review only new PRs and new commits")
    watcher.add_argument("--model", help=model_help)
    watcher.add_argument("--rag", action="store_true", help="include related code from the index (worse on our eval set)")
    watcher.add_argument("--think", action="store_true", help="let the model reason first (fewer false alarms, ~6x slower)")
    watcher.add_argument("--security-pass", action="store_true",
                        help="quick review first, then think again on files that touch auth, cookies, proxies, redirects or TLS")
    watcher.set_defaults(run=cmd_watch)

    chat = sub.add_parser("chat", help="open the chat page")
    chat.add_argument("--port", type=int, default=7860)
    chat.add_argument("--model", help=model_help)
    chat.add_argument("--no-rag", action="store_true", help="don't use the code index (no search_code)")
    chat.set_defaults(run=cmd_chat)

    ask = sub.add_parser("ask", help="ask the chatbot one question from the terminal")
    ask.add_argument("question")
    ask.add_argument("--model", help=model_help)
    ask.add_argument("--no-rag", action="store_true", help="don't use the code index (no search_code)")
    ask.set_defaults(run=cmd_ask)

    fix = sub.add_parser("fix", help="propose a fix for a PR's findings, or commit the proposed fix")
    fix.add_argument("number", type=int)
    fix.add_argument("--apply", action="store_true", help="commit the proposed fix to the PR's branch")
    fix.add_argument("--model", help=model_help)
    fix.add_argument("--no-think", action="store_true", help="skip the reasoning step (faster, worse fixes)")
    fix.set_defaults(run=cmd_fix)

    activity = sub.add_parser("activity", help="print the activity log")
    activity.add_argument("--hours", type=int, default=24)
    activity.set_defaults(run=cmd_activity)

    args = parser.parse_args(argv)
    args.run(args)
