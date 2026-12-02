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

## Model bake-off (Phase 0)

```powershell
.venv\Scripts\python bakeoff\bakeoff.py qwen3:8b bonsai-2:9b
```

Every model reviews the same 4 small diffs (3 with a planted bug, 1 clean). Results go to `bakeoff/results/`.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
