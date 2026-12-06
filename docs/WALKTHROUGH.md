# Walkthrough: a teammate's PR, reviewed while you're away, fixed when you're back

A real run on Sun Dec 6, 2026, on [PR #45](https://github.com/YousifElia/requests-review-demo/pull/45) of the demo repo. Nothing here is mocked: the reviews, the chat answers and the commit came from `qwen3.5:4b` running on the laptop. The chat answers are the first ones the model gave; they change a little from run to run.

**What was running**

- The watcher: `python -m prbot watch --post --new-only`, started at 17:24:32. `--new-only` leaves the 44 PRs that were already open alone (the eval set and demo PR #5), so it only reviews PRs and commits that come in after it starts.
- The chat page: `python -m prbot chat`.
- The "teammate": PR #45 was opened by a small script with the same GitHub account the bot uses, because the demo has only one account. It isn't part of the eval set.

## Part 1: while you're away

### 1. A teammate opens a PR (17:24:55)

"Use a plain dict for response headers": to make header lookups faster, `build_response` now stores the headers in a plain `dict` instead of requests' `CaseInsensitiveDict`, and the import goes away. The description says lookups keep working because servers send the usual names.

That's the trap. A plain dict is case-sensitive, so `response.headers["content-type"]` raises `KeyError` when the server sent `Content-Type`. HTTP header names are case-insensitive, so code that reads them any other way breaks.

### 2. The watcher reviews it on its own

At its next check, 39 s after the PR opened, the watcher saw PR #45 and posted a review 11 s later (2 s of that was the model). Nobody was at the laptop.

![The watcher's output](screenshots/walkthrough/01_watcher_terminal_first_review.png)

*The watcher's real output from its log file, drawn as a terminal window. The command is shown as you'd type it with the virtual environment active.*

### 3. The review on GitHub

One critical comment on the exact line, with a suggested change:

![PR #45 and the bot's review](screenshots/walkthrough/02_github_teammate_pr_and_review.png)

The same comment in "Files changed", under the line it's about. The removed import is visible at line 52:

![The comment under the line](screenshots/walkthrough/03_github_comment_on_the_line.png)

**Was the bot right?** Yes, checked two ways:

- Running the code: on `main`, `response.headers["content-type"]` returns `'application/json'`. With PR #45 it raises `KeyError: 'content-type'`.
- requests' own CI: all 46 test jobs failed on PR #45's commit (52 of its 60 checks in all). On `main`, the only failing check is the `urllib3 1.x` job.

**One flaw in the review:** its one-click "Suggested change" uses `CaseInsensitiveDict` without importing it. PR #45 removed that import, so committing the suggestion as it is would crash with `NameError`. The chat's fix (step 6) is checked for exactly this; review suggestions aren't yet.

## Part 2: when you're back

### 4. The chat catches you up

Opening the page counts as a visit. The bot sums up everything since the previous one: it called `get_activity`, and code (not the model) picked the time window and did the counting.

![The welcome-back summary](screenshots/walkthrough/04_chat_welcome_back.png)

### 5. Ask about the finding

**Prompt:** `Explain the problem you found in PR #45 in plain words, and show me where requests builds the response headers.`

![The explanation](screenshots/walkthrough/05_chat_explain.png)

It used two tools: `get_review` (the stored finding) and `search_code` (RAG over requests' code). The explanation is right, and so are the line numbers: `build_response` is lines 365–401 of `adapters.py`, and `Response.__init__` starts at line 765 of `models.py`. One slip: it says the headers are filled in `Response.__init__`. That only creates an empty `CaseInsensitiveDict`; `build_response` fills it.

### 6. Ask for a fix

**Prompt:** `Fix PR #45.`

![The proposed fix](screenshots/walkthrough/06_chat_fix_proposal.png)

What happened behind this diff:

- The model's first answer used `CaseInsensitiveDict` without importing it. That would have crashed, because PR #45 removed the import. The fixer's new check (`prbot/fixcheck.py`) caught it and asked the model once more, giving the reason. The second answer, above, imports it.
- Before the check existed, a dry run of this same step imported `caseless_dict` from `requests.utils`, a function that doesn't exist. The fixer would have offered that fix, because all it checked was that the file still parses.
- Before typing `apply`, the fixed file was tested the same way as in step 3: `response.headers["content-type"]` works again.

### 7. Type `apply`

![The commit](screenshots/walkthrough/07_chat_apply.png)

The page's code handles `apply`, not the model (DECISIONS.md D6). It committed `d29a650` to the PR's branch at 17:48:37.

### 8. The watcher reviews the new commit

21 s after the commit, the watcher reviewed it like any other new commit. It found no critical problem this time, only one minor comment:

![The watcher's second review](screenshots/walkthrough/08_watcher_terminal_re_review.png)

### 9. Ask whether the fix passed

**Prompt:** `I applied your fix. Did the new commit on PR #45 pass your review?`

![The chat reports the re-review](screenshots/walkthrough/09_chat_re_review.png)

### 10. The end state on GitHub

![The fix commit and the second review](screenshots/walkthrough/10_github_fix_commit_and_re_review.png)

- **The critical bug is fixed.**
- **The minor comment is fair:** the fix imports `CaseInsensitiveDict` inside the function, so the import line runs on every response. The fixer only replaces the flagged line, so it can't move the import back to the top of the file.
- **But its "Possible fix" is wrong:** going back to a plain dict would bring the critical bug back. A review sees the current diff and the PR's description ("the hot path"), but not the bot's earlier review of the same PR. The chat's summary in step 9 left that advice out.
- **CI on the fix commit:** the test jobs pass again (45 of 46; the last macOS job was still running when this was written), and so does `typecheck`. `lint` fails because `ruff format` wants a blank line after the import the fix added: the fixer doesn't run the repo's own tools. `urllib3 1.x` fails on `main` too.

**What a person would do next:** put `from .structures import CaseInsensitiveDict` back at the top of the file and remove the import inside the function. That is, undo PR #45, or close it.

## What this shows, and what it doesn't

- **While you're away:** a new PR was reviewed and posted with nobody at the laptop, less than a minute after it opened. The finding was a real bug that requests' own tests also catch.
- **When you're back:** the chat used tools (activity, review, code search, fix), kept the conversation going across turns, and committed only when a person typed `apply`. Then the watcher reviewed the commit on its own.
- **Limits seen in this one run:**
  - one wrong detail in an explanation;
  - a review suggestion that wouldn't run;
  - a first fix that used a name that wasn't imported (caught by the new check);
  - a re-review that advised undoing the fix;
  - a fix that fails the repo's formatter.

## How the pictures were made

- **GitHub pages:** opened signed out in headless Chrome with Playwright, at twice the screen resolution. The helpers are the ones in `scripts/take_screenshots.py`.
- **Chat pictures:** taken from the real chat page.
- **Terminal pictures:** drawn from the watcher's log file.
