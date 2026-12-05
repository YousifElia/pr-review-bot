# pr-review-bot

A local AI code reviewer for GitHub pull requests (LLM course project).
It watches a repo, reviews new PRs with a local model (Ollama) while you're away, posts inline comments and suggested fixes, and lets you ask a chatbot what it did.

**Status:** Phase 0, setup and model bake-off. See [docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md) and [docs/OBSERVATIONS.md](docs/OBSERVATIONS.md).

## Setup (Windows)

1. Python 3.12 environment:
   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```
   `requirements.lock.txt` lists the exact versions we tested with.
2. Ollama 0.40 or newer, with the models:
   ```powershell
   ollama pull qwen3:8b
   ollama pull qwen3-embedding:0.6b
   ```
3. Copy `.env.example` to `.env` and fill in `GITHUB_TOKEN` and `GITHUB_REPO`. Never commit `.env`.
4. Check everything works (never prints the token):
   ```powershell
   .venv\Scripts\python scripts\check_setup.py
   ```

## Review a pull request (Phase 1)

```powershell
.venv\Scripts\python -m prbot show-prompt 3      # what the model would see (no model call)
.venv\Scripts\python -m prbot review 3           # review PR #3 and print it; nothing is posted
.venv\Scripts\python -m prbot review 3 --post    # ...and post it on GitHub as one review
```

Demo PRs with known bugs are planted by `scripts\seed_demo_prs.py` (bugs listed in `eval/planted_bugs.json`, answer key written to `eval/answer_key.json`). Before committing, run `scripts\check_secrets.py`: it fails if a token is anywhere but `.env`.

## Away mode and the chatbot (Phase 2)

```powershell
.venv\Scripts\python -m prbot watch            # check GitHub every 60 s; review new PRs and commits (dry run)
.venv\Scripts\python -m prbot watch --post     # ...and post the reviews on GitHub
.venv\Scripts\python -m prbot chat             # chat page at http://127.0.0.1:7860
.venv\Scripts\python -m prbot ask "What did you do while I was away?"   # one question, in the terminal
.venv\Scripts\python -m prbot activity         # the raw activity log
```

The watcher and the chat page share `data/prbot.sqlite`. The watcher keeps Windows awake while it runs (closing the lid still sleeps the laptop) and never runs a PR's code. When the chat page opens, it sums up everything since your previous visit.

## Related code (RAG, Phase 3)

```powershell
.venv\Scripts\python -m prbot index                   # build the code index from main (about 20 s)
.venv\Scripts\python -m prbot search "where is the Authorization header removed on redirect"
.venv\Scripts\python -m prbot review 4 --rag          # include related code in a review (off by default)
.venv\Scripts\python -m prbot review 4 --think        # let the model reason first (slower, fewer false alarms)
.venv\Scripts\python -m prbot review 4 --security-pass   # reason only on files that touch auth, cookies, proxies, redirects or TLS (also on watch; no gain measured, D51)
```

The chat's `search_code` tool uses the index. Reviews leave related code out by default: on the 12-PR eval set it halved the number of correct explanations, and on 43 PRs it explained fewer bugs (10 vs 12 of 28) and doubled the false alarms (see "Evaluation" below).

## Evaluation (Phases 4 and 6)

```powershell
.venv\Scripts\python bakeoff\eval_run.py               # 8 settings x 43 PRs: ~50 min of reviews, then ~2 h of judging by a second model (keep it plugged in)
.venv\Scripts\python bakeoff\eval_run.py --only 0,2,7  # just some settings: the default, thinking everywhere, the security pass
.venv\Scripts\python bakeoff\eval_run.py --resume bakeoff\results\eval-<stamp>.jsonl   # finish a run that stopped (each review is saved as it's done)
.venv\Scripts\python bakeoff\ci_vs_bot.py bakeoff\results\eval-<stamp>.jsonl   # requests' own CI tests vs the bot, PR by PR
.venv\Scripts\python bakeoff\labels_to_check.py bakeoff\results\eval-<stamp>.jsonl   # checklist for a person to label (eval\labels_to_check.md)
.venv\Scripts\python bakeoff\labels_to_check.py --merge eval\labels_to_check.md --by "Your name"   # add those labels, see how the judge did
```

43 PRs (`eval/answer_key.json`): 28 planted bugs, 10 of them security bugs (5 replay real `requests` CVE fixes), and 15 clean PRs. Each change was first checked against `requests`' own tests (the clean ones pass). A separate model (`mimo-v2.6`) judges each explanation against the answer key by answering two yes/no questions; its verdicts are checked against reference labels in `eval/judge_labels.json`. Each label says who wrote it: so far all were written by Claude Code while building, so a person should check them (with `labels_to_check.py`, which hides the judge's verdict) before the numbers count as human-validated. Results: `bakeoff/results/eval-*.md`.

## Fixing a PR (Phase 3)

```powershell
.venv\Scripts\python -m prbot fix 4            # propose a fix for the bot's findings on PR #4: shows a diff, changes nothing
.venv\Scripts\python -m prbot fix 4 --apply    # commit that proposal to the PR's branch
```

In the chat, "Fix PR #4." shows the same diff; it's committed only when you type `apply`, which the page handles itself (the model can't commit). It refuses if the branch moved since the proposal or the PR comes from a fork.

## Slides and screenshots (Phase 5)

The deck for Mon Dec 7 is a Claude slides artifact; it downloads as .pptx or PDF for editing. Its pictures are in `docs/screenshots/`, taken by a script so they can be retaken after a change:

```powershell
.venv\Scripts\python -m pip install playwright             # once; only needed for screenshots
.venv\Scripts\python scripts\take_screenshots.py github    # GitHub pages, opened signed out
.venv\Scripts\python scripts\take_screenshots.py chat      # needs Ollama and the chat page running
```

Close any other tab showing the chat page first: every page load counts as a visit and can use up the "while you were away" window. Chat answers change from run to run, so look at every picture before using it.

## Model bake-off (Phase 0)

```powershell
.venv\Scripts\python bakeoff\bakeoff.py qwen3:8b bonsai-2:9b
```

Every model reviews the same 4 small diffs (3 with a planted bug, 1 clean). Results go to `bakeoff/results/`.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
