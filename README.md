# pr-review-bot

A local AI code reviewer for GitHub pull requests (LLM course project).
It watches a repo, reviews new PRs with a local model (Ollama) while you're away, posts inline comments and suggested fixes, and lets you ask a chatbot what it did.

**Status (Sun Dec 6):** works end to end (away mode, chat, fixes) and is measured on a 43-PR eval set. Still to come: Phase 6 items 3–4 (distillation, whose training data is ready and whose training notebook still has to run on a free GPU; a hand-written grammar) and the one-page report. How it's built: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). See also [docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md) and [docs/OBSERVATIONS.md](docs/OBSERVATIONS.md).

## Setup (Windows)

1. Python 3.12 environment:
   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```
   `requirements.lock.txt` lists the exact versions we tested with.
2. Ollama 0.40 or newer, with the models:
   ```powershell
   ollama pull qwen3.5:4b              # reviews and chat (the default)
   ollama pull qwen3-embedding:0.6b    # the code index
   ollama pull mimo-v2.6:9b-q4_K_M     # only for the eval's judge
   ```
   The eval also compares `qwen3:8b` and `bonsai-2:9b`; pull those to run every setting.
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
.venv\Scripts\python scripts\take_screenshots.py examples  # more GitHub pictures, not in the deck (docs/screenshots/examples/)
.venv\Scripts\python scripts\distill_example_figure.py data\distill\run1 "httpcore/_synchronization.py::AsyncEvent.wait"   # one training example as a picture
```

Close any other tab showing the chat page first: every page load counts as a visit and can use up the "while you were away" window. Chat answers change from run to run, so look at every picture before using it.

## Training data for a fine-tuned reviewer (Phase 6, distillation)

```powershell
.venv\Scripts\python -m distill.sources                                   # usable functions, and what the copy guard dropped
.venv\Scripts\python -m distill.plant --jobs 30 --out data\distill\pilot    # a pilot: 30 functions (about 30 min)
.venv\Scripts\python -m distill.plant --jobs 1300 --out data\distill\run1   # the full run: overnight; resumes if stopped, pauses on battery; run one copy only
.venv\Scripts\python -m distill.verify data\distill\pilot --blind --out-name checked-blind.jsonl   # look at a run's bugs again
.venv\Scripts\python -m distill.retitle data\distill\run1                 # rewrite the fixes' PR titles and descriptions (about 8 min)
.venv\Scripts\python -m distill.tells data\distill\run1                   # how often the PR text alone tells a bug from its fix
.venv\Scripts\python -m distill.build_dataset data\distill\run1           # train.jsonl, val.jsonl and preview.md
.venv\Scripts\python -m distill.embed_data data\distill\run1              # put those two files inside the training notebook
```

A teacher model (`mimo-v2.6`, thinking briefly) adds one realistic bug to a function from another installed package, never from `requests` (the eval repo), and writes the review comment plus a PR title and description that don't give the bug away. Code checks every answer, and the teacher takes a quick second look at each bug without seeing its comment, to drop edits that don't actually break anything. The same change backwards (a correct fix) and harmless edits (comments, docstrings, a renamed local, proven harmless by comparing syntax trees) become examples where the right review is empty. The fixes get their PR text rewritten in a separate pass, because the teacher's own fix titles said "Restore ..." and gave the answer away (D54). Every example is built with the reviewer's own prompt code, so the fine-tuned model trains on exactly the text it sees when reviewing. Keep the charger in and the lid open during a run. Why it's built this way: D52–D54 in [docs/DECISIONS.md](docs/DECISIONS.md); the pilots: `bakeoff/results/distill-pilots-2026-12-05.md`; run 1: `bakeoff/results/distill-run1-sample-2026-12-06.md`.

**Training** runs on a free GPU: open [distill/train_reviewer.ipynb](distill/train_reviewer.ipynb) in Colab (T4) or Kaggle and run all cells. The notebook carries run 1's `train.jsonl` and `val.jsonl` (put in by `distill.embed_data`), so nothing needs uploading. It trains a LoRA on Qwen3.5-4B, tries it on the held-out examples and exports a Q4_K_M GGUF. Save that as `data\distill\model\pr-reviewer-Q4_K_M.gguf`, then:

```powershell
ollama create pr-reviewer-4b -f distill\pr-reviewer.Modelfile   # same renderer, parser and settings as qwen3.5:4b
ollama show pr-reviewer-4b                                       # must list "thinking" under Capabilities
```

## Model bake-off (Phase 0)

```powershell
.venv\Scripts\python bakeoff\bakeoff.py qwen3:8b bonsai-2:9b
```

Every model reviews the same 4 small diffs (3 with a planted bug, 1 clean). Results go to `bakeoff/results/`.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
