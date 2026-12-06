"""Away mode: watch the repo and review every new PR or new commit, even when nobody is at the laptop.

Every `interval` seconds:
  1. ask GitHub for the open PRs, sending the ETag from last time; "304 Not Modified" is free
  2. log PRs that opened or closed since the last check
  3. review each PR whose latest commit has no review yet (the database key is PR + commit)

With new_only (`watch --new-only`), the PRs already open at the first check are left alone, so
starting the bot on a repo with a backlog doesn't review or post on all of it.

It never runs the PR's code: it only reads the diff through GitHub's API.
"""

from __future__ import annotations

import ctypes
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .store import Store

MAX_ATTEMPTS = 3  # a commit whose review keeps failing (e.g. Ollama is down) is retried this many times
BOT_MARK = "pr-review-bot"  # appears in every review we post (post.FOOTER)


def keep_awake(on: bool) -> None:
    """Stop Windows from sleeping while the watcher runs; the screen can still turn off.
    Closing the lid still sleeps the laptop: that's a power setting, not something we change."""
    if sys.platform == "win32":
        es_continuous, es_system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | (es_system_required if on else 0))


@dataclass
class WatchState:
    etag: str | None = None
    pulls: list[dict] = field(default_factory=list)  # last known open PRs, reused when GitHub says 304
    # With --new-only: the (PR, commit) pairs already open when the watcher started, which it leaves alone.
    baseline: set[tuple[int, str]] | None = None


def needs_review(gh, store: Store, pr: dict, posting: bool = False) -> bool:
    number, sha = pr["number"], pr["head"]["sha"]
    state = store.review_state(number, sha)
    if state:
        if state["status"] == "failed":
            return state["attempts"] < MAX_ATTEMPTS
        # Reviewed earlier in a dry run but never posted: review again now that we're posting.
        return state["status"] == "reviewed" and posting
    # Not in our database: ask GitHub as well, so a lost database can't cause a duplicate review.
    for posted in gh.reviews(number):
        if posted.get("commit_id") == sha and BOT_MARK in (posted.get("body") or ""):
            store.record_existing(number, sha, pr["title"], posted.get("html_url"), posted.get("submitted_at"))
            store.event("review_found", f"PR #{number} already has this bot's review of commit {sha[:7]} "
                                        "on GitHub, so it was skipped", pr=number)
            return False
    return True


def poll_once(gh, store: Store, ws: WatchState, review: Callable[[dict], object], posting: bool = False,
              new_only: bool = False) -> list[int]:
    """One check of the repo. Returns the PR numbers reviewed successfully.

    new_only: the PRs open at the first check are left as they are (logged once, never reviewed);
    only PRs that open later, and new commits on any PR, are reviewed."""
    pulls, ws.etag = gh.open_pulls_if_changed(ws.etag)
    if pulls is not None:  # the list changed: log PRs that opened or closed
        before = set(json.loads(store.get_state("open_prs", "[]")))
        now = {p["number"]: p for p in pulls}
        if new_only and ws.baseline is None:
            ws.baseline = {(p["number"], p["head"]["sha"]) for p in pulls}
            store.event("watcher_baseline", f"Left the {len(pulls)} PRs already open as they are (--new-only): "
                                            "only new PRs and new commits get reviewed")
        else:
            for n in sorted(set(now) - before):
                store.event("pr_opened", f'PR #{n} "{now[n]["title"]}" by {now[n]["user"]["login"]} is open', pr=n)
            for n in sorted(before - set(now)):
                store.event("pr_closed", f"PR #{n} was closed or merged", pr=n)
        store.set_state("open_prs", json.dumps(sorted(now)))
        ws.pulls = pulls

    reviewed = []
    for pr in sorted(ws.pulls, key=lambda p: p["number"]):
        if ws.baseline is not None and (pr["number"], pr["head"]["sha"]) in ws.baseline:
            continue  # --new-only: this commit was already open when the watcher started
        if not needs_review(gh, store, pr, posting):
            continue
        try:
            review(pr)
            reviewed.append(pr["number"])
        except Exception:  # the job already logged the failure; move on to the next PR
            continue
    return reviewed


def watch(gh, store: Store, review: Callable[[dict], object], interval: int = 60, once: bool = False,
          log: Callable[[str], None] = print, describe: str = "", posting: bool = False,
          new_only: bool = False) -> None:
    keep_awake(True)
    store.event("watcher_started", f"Started watching {gh.repo} every {interval} s{describe}")
    ws = WatchState()
    try:
        while True:
            try:
                poll_once(gh, store, ws, review, posting, new_only)
            except Exception as exc:  # GitHub or the network had a problem: log it and try again later
                store.event("watcher_error", f"A check failed: {exc}"[:300])
                log(f"check failed: {exc}")
            if once:
                return
            time.sleep(interval)
    finally:
        keep_awake(False)
        store.event("watcher_stopped", "Stopped watching")
