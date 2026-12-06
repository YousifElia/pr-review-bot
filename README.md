# pr-review-bot

A local AI code reviewer for GitHub pull requests, with a chatbot. It watches a repository, reviews each new pull request while you're away, posts inline comments with suggested fixes, and answers questions about what it did. It runs on a laptop with free, open models in [Ollama](https://ollama.com), so nothing goes to a paid API. Built for an LLM course in December 2026, for $0, on a laptop with an 8 GB GPU.

**Status (Sun Dec 6):** works end to end (away mode, chat, fixes) and is measured on a 43-PR eval set. Distillation: Qwen3.5-4B was fine-tuned on a free Colab GPU and measured on the same set. It flagged fewer clean PRs (1 of 15 instead of 4) but explained fewer bugs (9 of 28 instead of 13), see [Results](#results). Still to come: the decision on the fine-tuned model (Wed Dec 9), a hand-written grammar and the one-page report.

![The chat page sums up what the bot did while you were away](docs/screenshots/chat_1_welcome_back.png)

**Contents:** [What it does](#what-it-does) · [Course rubric](#what-this-project-shows-course-rubric) · [Results](#results) · [Challenges](#challenges-and-observations) · [How it works](#how-it-works) · [Run it yourself, step by step](#run-it-yourself-step-by-step) · [Fine-tuning](#fine-tune-the-reviewer-distillation) · [Command reference](#command-reference) · [Troubleshooting](#troubleshooting) · [Project layout](#project-layout) · [Documents](#documents)

## What it does

- **Reviews a pull request on command.** Each changed file goes to `qwen3.5:4b`, which has to answer in a JSON schema. The review is printed, or posted on GitHub as inline comments with one-click suggested changes.
- **Away mode.** A watcher checks GitHub every 60 s and reviews every new pull request or commit on its own, logging each step.
- **A chatbot.** A chat page answers "What did you do while I was away?", reviews or searches code when asked, and proposes a fix for a pull request. The fix is committed only when you type `apply`.
- **Code search (RAG).** An index of the reviewed repository powers the chat's `search_code` tool.
- **Evaluation.** 43 pull requests with known answers (28 planted bugs, 15 clean), scored by a second model whose verdicts are checked against reference labels.
- **Distillation.** A bigger local model writes training examples, and a free Colab GPU fine-tunes the 4B reviewer on them.

## What this project shows (course rubric)

The course asks us to show what we built (with screenshots, not a live demo), the LLM techniques we used, and our challenges and observations. Where each one is:

| The course asks for | In this project | See |
|---|---|---|
| A chatbot | `python -m prbot chat`: a chat page about the bot's work that can also review, search code and fix | [chat screenshots](docs/screenshots/), `prbot/chat_app.py` |
| Multi-turn chat | The page sends the whole conversation to the model each time: follow-up questions build on earlier answers, and `apply` commits the fix proposed a few messages before | `docs/screenshots/chat_2_follow_up.png`, `chat_4_fix_proposal.png`, `github_pr5_after_apply.png` |
| Schemas controlling the flow | Every review must fit a JSON schema built for that file: `file` and `line` can only be values GitHub accepts comments on, and `category` and `severity` come from fixed lists. Ollama turns the schema into a grammar, so every answer parses | `prbot/review.py` (`review_schema`) |
| RAG with extra documents | A code index of the reviewed repository: functions cut with `ast`, searched by embeddings (`qwen3-embedding:0.6b`), BM25 keywords and exact names, merged with reciprocal rank fusion. Used by the chat's `search_code` tool, and by reviews with `--rag` | `docs/screenshots/chat_3_search_code.png`, `prbot/rag.py`, the RAG row in [Results](#results) |
| Parameter changes vs compute and performance | 9 settings on the same 43 pull requests: thinking on or off, related code on or off, 3 models, our fine-tuned model, PR text hidden, a security pass. Each reports quality and seconds per PR; the model bake-off adds speed and GPU memory | [Results](#results), `bakeoff/results/` |
| Tool calls and agents | The chat model chooses among 6 tools (`get_activity`, `get_review`, `list_pull_requests`, `search_code`, `propose_fix`, `review_pull_request`), and our code runs them. The watcher acts on its own while you're away | `prbot/agent.py`, `prbot/watcher.py` |
| Distillation and fine-tuning | `mimo-v2.6` (9B) plants bugs in other open-source code and writes the reviews, code checks every answer, and Qwen3.5-4B is fine-tuned with LoRA on a free Colab GPU and loaded into Ollama. On the eval it flagged fewer clean PRs but explained fewer bugs | [Fine-tuning](#fine-tune-the-reviewer-distillation), [Results](#results), `distill/` |
| Screenshots | Taken by a script, so they can be retaken after a change | `docs/screenshots/`, `scripts/take_screenshots.py` |
| Challenges and observations | Every surprise, good or bad, with its evidence | [below](#challenges-and-observations), [docs/OBSERVATIONS.md](docs/OBSERVATIONS.md) |
| One-page report | A draft, with every number traced to its source | [docs/REPORT_DRAFT.md](docs/REPORT_DRAFT.md), [docs/KEY_NUMBERS.md](docs/KEY_NUMBERS.md) |

## Results

**Final eval (Fri Dec 4): 43 pull requests on a copy of `psf/requests`.** 28 have a planted bug (10 security bugs, 5 of them replays of real `requests` CVE fixes) and 15 are clean. Every change was first run against `requests`' own 631 tests. A second model (`mimo-v2.6`) judges whether each explanation is right. Full report: [bakeoff/results/eval-2026-12-04_1239.md](bakeoff/results/eval-2026-12-04_1239.md).

| Setting (`qwen3.5:4b` unless named) | Comment on the bug's line | Bug explained | Comments that are on real bugs | Clean PRs flagged | Seconds per PR |
|---|---|---|---|---|---|
| Only the diff (default) | 28/28 | 12/28 | 28/32 | 4/15 | 2.0 |
| With related code (RAG) | 27/28 | 10/28 | 27/35 | 8/15 | 2.7 |
| Thinking | 23/28 | 12/28 | 23/27 | 3/15 | 13.8 |
| Security pass (thinking on sensitive files) | 25/28 | 11/28 | 25/30 | 4/15 | 15.5 |
| PR title and description hidden | 27/28 | 12/28 | 27/40 | 11/15 | 1.9 |
| `qwen3:8b` | 26/28 | 13/28 | 26/39 | 9/15 | 2.4 |
| `bonsai-2:9b` | 24/28 | 7/28 | 24/33 | 9/15 | 1.9 |

- **Tests and the bot complement each other.** `requests`' own CI caught 17 of the 28 bugs and the bot explained 12; together, 22. Four of the six missed by both are security bugs ([details](bakeoff/results/eval-2026-12-04_1239-ci.md)).
- **Security bugs are the gap:** the default explained 3 of 10.
- **Model bake-off (Tue Dec 1):** `qwen3.5:4b` was chosen, at 64 tokens/s in 4.0 GB of GPU memory against 45 tokens/s and 6.0 GB for `qwen3:8b` ([summary](bakeoff/results/SUMMARY.md)).
- **Away mode:** 9 new pull requests reviewed and posted within two minutes, 2 to 4 s each.

**Fine-tuned model (Sun Dec 6).** `pr-reviewer-4b`, our fine-tuned Qwen3.5-4B ([how it was made](#fine-tune-the-reviewer-distillation)), next to the default on the same 43 pull requests, in one run. Full report: [bakeoff/results/eval-2026-12-06_1527.md](bakeoff/results/eval-2026-12-06_1527.md).

| Model (both see only the diff) | Comment on the bug's line | Bug explained | Comments that are on real bugs | Clean PRs flagged | Seconds per PR |
|---|---|---|---|---|---|
| `qwen3.5:4b` (default) | 28/28 | 13/28 | 28/32 | 4/15 | 1.8 |
| `pr-reviewer-4b` (fine-tuned) | 12/28 | 9/28 | 12/13 | 1/15 | 0.9 |

- **Quieter, not smarter.** The fine-tuned model commented on 12 of the 28 bug PRs and on 1 clean PR. It explained 9 bugs, 2 of them security bugs (the default: 13 and 4). In its training data, 58% of the right answers were "no comment".
- **The judge slipped both ways.** Claude Code read every explanation the judge rated correct. Two of the fine-tuned model's 9 are wrong: PR #14 says the change drops the Authorization header, but the bug is that it keeps it. The default stays at 13: one wrong explanation was rated correct and one right one wrong. So 7 against 13; a person hasn't checked this yet.
- **Differences of one bug are noise.** The default explained 12 bugs on Dec 4 and 13 here, with the same prompts. Even at temperature 0 its wording changed on 18 of the 43 PRs.

Every number with its source: [docs/KEY_NUMBERS.md](docs/KEY_NUMBERS.md).

![A review posted on GitHub: inline comments on the changed lines](docs/screenshots/github_pr10_review.png)

## Challenges and observations

1. **Finding the line is easy; explaining the bug is not.** The default commented on all 28 bug lines but explained 12.
2. **Small eval sets mislead.** On the first 12 pull requests the bot explained 8 of 9 bugs; on the 19 bugs added later, 5.
3. **More context hurt the 4B model.** Related code lowered correct explanations and doubled false alarms, so reviews leave it out by default.
4. **Thinking didn't pay off.** The same accuracy at 7 to 8 times the time per PR, and it sometimes filled the 8K context window without answering, so the bot now asks again without thinking.
5. **Small models are bad at counting and time.** The model invented time windows and miscounted pull requests, so both moved into code; the model only words the answer.
6. **An LLM judge needs checking.** The first judge agreed with the reference labels on only 5 of 8 comments. Asking it two yes/no questions and computing the verdict in code fixed that. The labels were written by Claude Code, our coding assistant, so a person still needs to check them. It still slips: in the Dec 6 run it rated 3 wrong explanations correct (2 of them say the opposite of the bug) and 1 right one wrong.
7. **Training data can give the answer away.** The teacher titled its correct fixes "Restore ...", so a model could learn to stay quiet whenever a title says "Restore". A simple classifier could tell a bug from its fix by the PR text alone 92% of the time; after the fixes' titles and descriptions were rewritten, 77%.
8. **Long runs on a laptop.** It slept in the middle of runs, so the eval and the training-data run save every result as they go and can resume.
9. **Fine-tuning made the reviewer quieter, not smarter.** Trained on 512 examples from the bigger model, Qwen3.5-4B flagged 1 clean PR instead of 4, and 12 of its 13 comments were on real bugs. But it commented on only 12 of the 28 bugs and explained 9 (7 after checking the judge), against the default's 13. In 58% of its training examples the right answer was "no comment", which probably taught it to stay quiet.
10. **Free GPUs have limits of their own.** Colab's browser download stops at 2 GB and the model file is 2.8 GB, so the notebook now saves to Google Drive. Its first run also broke on a newer library version (`datasets` 4) that the laptop didn't have, so its cells could only be tested on Colab.
11. **A fix that parses can still crash.** On a teammate-style PR (#45), the model's fixes imported a function that doesn't exist and used a name that wasn't imported. Both parsed, so the fixer now checks names and imports and gives the model one more try. The re-review of the fixed PR then suggested undoing the fix, because a review doesn't see the bot's earlier review of the same PR ([walkthrough](docs/WALKTHROUGH.md)).

All of them, with evidence: [docs/OBSERVATIONS.md](docs/OBSERVATIONS.md). Why things are built the way they are: [docs/DECISIONS.md](docs/DECISIONS.md).

## How it works

![How the parts fit together](docs/architecture.png)

The watcher and the chat page share one SQLite file (`data/prbot.sqlite`): the watcher logs what it does, and the chat reads that log through its tools. Reviews go file by file. The model sees the diff with a line number beside each line, the PR title and description, and a JSON schema that only allows lines GitHub can comment on. More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it yourself, step by step

These steps are for Windows, in PowerShell. On macOS or Linux, use `python3.12` instead of `py -3.12`, `.venv/bin/python` instead of `.venv\Scripts\python`, `cp` instead of `copy`, and `/` instead of `\` in paths.

### 1. Install the tools

- **Python 3.12** from [python.org](https://www.python.org/downloads/). Check: `py -3.12 --version` prints 3.12.
- **Git** from [git-scm.com](https://git-scm.com/downloads). Check: `git --version`.
- **Ollama 0.40 or newer** from [ollama.com](https://ollama.com/download). It keeps running in the background after you install it. Check: `ollama --version`.

The computer needs about 5 GB of free disk for the two models and the Python environment. A graphics card with 4 GB of free memory makes a review take seconds; without one, Ollama uses the processor and is much slower. We used a laptop with an RTX 4060 (8 GB) and 16 GB of RAM.

### 2. Get the code

```powershell
git clone https://github.com/YousifElia/pr-review-bot.git
cd pr-review-bot
```

If the repository is private, ask its owner to add you as a collaborator (on GitHub: **Settings → Collaborators → Add people**) and accept the email invitation first.

### 3. Create the Python environment

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

This installs about 60 packages (about 300 MB). If a newer version of a package breaks something, `requirements.lock.txt` has the exact versions we tested with on Windows.

### 4. Download the models

```powershell
ollama pull qwen3.5:4b              # reviews and chat (3.3 GB)
ollama pull qwen3-embedding:0.6b    # the code index (0.6 GB)
```

Only for the evaluation or for making training data: `ollama pull mimo-v2.6:9b-q4_K_M` (6.6 GB). The eval also compares `qwen3:8b`, `bonsai-2:9b` and [the fine-tuned model](#use-the-trained-model), and skips any you don't have.

### 5. Choose a repository to review, and make a GitHub token

The bot reviews the pull requests of one GitHub repository. There are two ways:

**A. Try it on our demo repository (read-only).** [`YousifElia/requests-review-demo`](https://github.com/YousifElia/requests-review-demo) is public and has 44 pull requests with planted bugs and clean changes. A read-only token is enough to review them, chat and run the eval. Posting reviews or committing fixes there needs write access, which only the owner's token has.

**B. Your own demo repository (everything, including posting, away mode and fixes).**
1. Fork [`psf/requests`](https://github.com/psf/requests) and give the fork a name with `demo` in it, such as `requests-review-demo`. The planting script refuses other names, so it can't plant bugs in a real project.
2. Make the token below with write access to your fork.
3. After step 8, open the pull requests with planted bugs: `.venv\Scripts\python scripts\seed_demo_prs.py`. It opens one pull request per bug in `eval/planted_bugs.json` and writes their numbers to `eval/answer_key.json`. If `requests` has changed since December 2026, a bug whose code is no longer there is skipped.

**Make a fine-grained token.** On GitHub, click your picture, then **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:
- Give it a name and an expiry date.
- **Repository access:** for A, choose **Public repositories** (read-only). For B, choose **Only select repositories** and pick your fork, then under **Permissions → Repository permissions** set **Contents** and **Pull requests** to **Read and write**.
- Click **Generate token** and copy it. Treat it like a password: it goes only in `.env` (next step), never in code, chat messages or screenshots.

### 6. Fill in `.env`

```powershell
copy .env.example .env
notepad .env
```

Fill in the two empty lines, with no quotes or spaces:

- `GITHUB_TOKEN=` followed by the token from step 5.
- `GITHUB_REPO=YousifElia/requests-review-demo` for way A, or `GITHUB_REPO=<your GitHub name>/<your fork's name>` for way B.

Save the file. `.env` is listed in `.gitignore`, so git never commits it.

### 7. Check the setup

```powershell
.venv\Scripts\python scripts\check_setup.py
```

It checks Ollama, the models, `.env` and the token (without printing it), and says what to fix if something is missing.

### 8. Build the code index

```powershell
.venv\Scripts\python -m prbot index
```

It downloads the repository's main branch into `data\repo\` and indexes its functions (about 20 s). The chat's code search uses it.

### 9. Use it

**Review one pull request.** Nothing is posted unless you add `--post`.

```powershell
.venv\Scripts\python -m prbot show-prompt 3      # what the model would see (no model call)
.venv\Scripts\python -m prbot review 3           # review PR #3 and print it
.venv\Scripts\python -m prbot review 3 --post    # ...and post it on GitHub (way B)
```

**Chat.**

```powershell
.venv\Scripts\python -m prbot chat
```

Open http://127.0.0.1:7860 in your browser and try:
- "What did you do while I was away?"
- "Which pull requests need attention?"
- "Review PR #3."
- "Where is the Authorization header removed on redirect?" (code search)
- "Fix PR #5." It shows a diff; typing `apply` commits it to the pull request's branch (way B, on your own fork).

Stop the page with Ctrl+C. Every page load counts as a visit, and "while you were away" covers the time since the previous one. To ask one question in the terminal without counting as a visit: `.venv\Scripts\python -m prbot ask "What did you do while I was away?"`.

**Away mode.** In a second terminal:

```powershell
.venv\Scripts\python -m prbot watch            # check GitHub every 60 s; review new PRs and commits (dry run)
.venv\Scripts\python -m prbot watch --post     # ...and post the reviews (way B)
.venv\Scripts\python -m prbot watch --post --new-only   # ...but leave the PRs already open alone (a repo with a backlog)
```

Open a new pull request on your fork, watch it get reviewed, then ask the chat what happened. The watcher keeps Windows awake while it runs (closing the lid still sleeps the laptop), and it never runs a pull request's code. A full run of this, with pictures: [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md).

**Fix a pull request from the terminal.**

```powershell
.venv\Scripts\python -m prbot fix 4            # propose a fix for the bot's findings: shows a diff, changes nothing
.venv\Scripts\python -m prbot fix 4 --apply    # commit that proposal to the PR's branch (way B)
```

Before showing a fix, the bot checks it: the file must compile, and every name the fix adds must exist (imports are checked against the repository and Python's standard library). A fix that fails gets one more try with the reason. It refuses to commit if the branch moved since the proposal or the pull request comes from a fork. On `YousifElia/requests-review-demo`, pull requests #1–#4 and #6–#44 are the eval set: commit fixes only to #5 and #45, which are there for demos.

### 10. Run the evaluation (optional)

It needs the judge model (`ollama pull mimo-v2.6:9b-q4_K_M`). Keep the charger in and the lid open.

```powershell
.venv\Scripts\python bakeoff\eval_run.py --quick    # only the default setting
.venv\Scripts\python bakeoff\eval_run.py            # all 9 settings: about 50 min of reviews, then about 2 h 15 min of judging
```

A setting whose model isn't in Ollama is skipped, and the run says which. With `--quick` or `--only`, a missing model stops the run before any review. The report goes to `bakeoff\results\eval-<date>.md`. The committed answer key matches the pull request numbers on `YousifElia/requests-review-demo`; on your own fork, the planting script writes a new one.

## Fine-tune the reviewer (distillation)

A bigger model that explains bugs better (`mimo-v2.6`, 9B) teaches the 4B reviewer. It plants a realistic bug in a function from another open-source package (never `requests`, the eval repo) and writes the review comment, and code checks every answer. The same change backwards (a correct fix) and harmless edits become examples where the right review is empty. Run 1 made 548 examples: 232 bugs, 111 correct fixes and 205 harmless edits. How good they are and what was fixed along the way: [the run 1 write-up](bakeoff/results/distill-run1-sample-2026-12-06.md); what the examples look like: [a sample](bakeoff/results/distill-run1-preview.md).

### Train on a free Colab GPU (about an hour)

The notebook carries the training file, so there is nothing to upload.

1. Open [distill/train_reviewer.ipynb in Colab](https://colab.research.google.com/github/YousifElia/pr-review-bot/blob/main/distill/train_reviewer.ipynb). If the repository is private, Colab first asks you to connect your GitHub account: tick **Include private repos**.
2. **Runtime → Change runtime type → T4 GPU → Save.**
3. **Runtime → Run all.** Colab warns that the notebook wasn't written by Google; choose **Run anyway**. Then it asks for access to your Google Drive: allow it, as the results are saved there.
4. Keep the tab open. The notebook installs Unsloth, trains a LoRA adapter on Qwen3.5-4B (2 passes over 512 examples), tries it on the 36 held-out examples and exports a GGUF file.
5. At the end, the notebook copies `pr-reviewer-lora.zip` and `pr-reviewer-Q4_K_M.gguf` (2.8 GB) to your Google Drive (**My Drive**; it needs about 3 GB free). Download both from [drive.google.com](https://drive.google.com); for the GGUF, Drive says it can't scan large files for viruses: choose **Download anyway**. Colab's own browser download stops at 2 GB, too small for the GGUF.

Kaggle works too: **Settings → Accelerator → GPU T4 x2** and **Internet on**, then **Run all**, and download the files from the **Output** panel.

### Use the trained model

Run 1's model went through these steps on Sun Dec 6. The GGUF file is too big for GitHub, so share it some other way (Google Drive, for example) or train your own copy.

```powershell
mkdir data\distill\model
move $HOME\Downloads\pr-reviewer-Q4_K_M.gguf data\distill\model\
ollama create pr-reviewer-4b -f distill\pr-reviewer.Modelfile   # same renderer, parser and settings as qwen3.5:4b
ollama show pr-reviewer-4b                                       # must list "thinking" under Capabilities
.venv\Scripts\python -m prbot review 3 --model pr-reviewer-4b
.venv\Scripts\python bakeoff\eval_run.py --only 0,8              # it and the default on the 43 eval PRs (about 35 min)
```

Every command that takes `--model` (`review`, `watch`, `chat`, `ask`, `fix`) can use it. The eval command puts it next to the default in one report: about 3 min of reviews, then about 30 min of judging, and it needs the judge model (step 10). Compare bugs explained and clean PRs flagged. Run 1's model explained 9 of 28 bugs and flagged 1 of 15 clean PRs; the default, in the same run, 13 and 4 ([Results](#results)).

### Make your own training data (optional, a night of GPU time)

Needs `mimo-v2.6:9b-q4_K_M`. Run 1 (1,300 functions) took 18 hours on the RTX 4060 laptop. Keep the charger in and the lid open.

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

The teacher thinks briefly and writes the review comment plus a PR title and description that don't give the bug away. Code checks every answer, and the teacher takes a quick second look at each bug without seeing its comment, to drop edits that don't actually break anything. Harmless edits (comments, docstrings, a renamed local) are proven harmless by comparing syntax trees. The fixes get their PR text rewritten in a separate pass, because the teacher's own fix titles said "Restore ..." and gave the answer away (D54). Every example is built with the reviewer's own prompt code, so the fine-tuned model trains on exactly the text it sees when reviewing. Why it's built this way: D52–D54 in [docs/DECISIONS.md](docs/DECISIONS.md); the pilots: `bakeoff/results/distill-pilots-2026-12-05.md`.

## Command reference

**Reviews:**

```powershell
.venv\Scripts\python -m prbot review 4 --rag            # include related code (off by default: worse on our eval set)
.venv\Scripts\python -m prbot review 4 --think          # let the model reason first (slower, fewer false alarms)
.venv\Scripts\python -m prbot review 4 --security-pass  # reason only on files that touch auth, cookies, proxies, redirects or TLS (no gain measured, D51)
.venv\Scripts\python -m prbot review 4 --keep-nits      # keep "nit" and "style" comments, which are dropped by default
.venv\Scripts\python -m prbot search "where is the Authorization header removed on redirect"   # search the code index
.venv\Scripts\python -m prbot activity                  # the raw activity log (last 24 hours)
.venv\Scripts\python -m prbot watch --once              # check once and exit
```

**Evaluation:**

```powershell
.venv\Scripts\python bakeoff\eval_run.py --only 0,2,7   # some settings: the default, thinking everywhere, the security pass
.venv\Scripts\python bakeoff\eval_run.py --only 0,8     # the default and the fine-tuned model, side by side
.venv\Scripts\python bakeoff\eval_run.py --resume bakeoff\results\eval-<stamp>.jsonl   # finish a run that stopped (each review is saved as it's done)
.venv\Scripts\python bakeoff\ci_vs_bot.py bakeoff\results\eval-<stamp>.jsonl           # requests' own CI tests vs the bot, PR by PR
.venv\Scripts\python bakeoff\labels_to_check.py bakeoff\results\eval-<stamp>.jsonl     # checklist for a person to label (eval\labels_to_check.md)
.venv\Scripts\python bakeoff\labels_to_check.py --merge eval\labels_to_check.md --by "Your name"   # add those labels, see how the judge did
.venv\Scripts\python bakeoff\bakeoff.py qwen3:8b bonsai-2:9b                           # the model bake-off: 4 small diffs per model
```

Setting numbers for `--only`: 0 the default, 1 RAG, 2 thinking, 3 RAG + thinking, 4 PR text hidden, 5 `qwen3:8b`, 6 `bonsai-2:9b`, 7 the security pass, 8 the fine-tuned model.

The eval set is described in `eval/`: `planted_bugs.json` (the changes), `answer_key.json` (where each bug is) and `judge_labels.json` (reference labels for checking the judge; each says who wrote it).

**Screenshots** (pictures for the slides, in `docs/screenshots/`):

```powershell
.venv\Scripts\python -m pip install playwright             # once; only needed for screenshots
.venv\Scripts\python scripts\take_screenshots.py github    # GitHub pages, opened signed out
.venv\Scripts\python scripts\take_screenshots.py chat      # needs Ollama and the chat page running
.venv\Scripts\python scripts\take_screenshots.py examples  # more GitHub pictures (docs/screenshots/examples/)
.venv\Scripts\python scripts\distill_example_figure.py data\distill\run1 "httpcore/_synchronization.py::AsyncEvent.wait"   # one training example as a picture
```

Close any other tab showing the chat page first: every page load counts as a visit. Chat answers change from run to run, so look at every picture before using it.

**Tests and the secrets check:**

```powershell
.venv\Scripts\python -m pytest                  # 112 tests, no models or network needed
.venv\Scripts\python scripts\check_secrets.py   # fails if a token is anywhere but .env; run it before every commit
```

## Troubleshooting

| Problem | What to do |
|---|---|
| `py` isn't recognized, or Python 3.12 isn't found | Install Python 3.12 from python.org. On macOS or Linux, use `python3.12` |
| "Set GITHUB_TOKEN and GITHUB_REPO in .env first" | Step 6: copy `.env.example` to `.env` and fill in both lines |
| `check_setup.py` says a model is missing | `ollama pull qwen3.5:4b` and `ollama pull qwen3-embedding:0.6b` |
| Can't connect to Ollama | Start the Ollama app, or run `ollama serve` in a terminal |
| GitHub answers 401, or the token can't see the repository | The token expired, wasn't copied completely, or has no access to `GITHUB_REPO` (step 5) |
| Posting a review or committing a fix fails | A read-only token (way A) can't write: use your own fork and a token with write access (way B) |
| A review takes a minute or more | Ollama is running on the processor (no GPU), or another model is loaded: `ollama ps` shows what's loaded |
| The chat says nothing happened while you were away | Every page load counts as a visit. Run the watcher first, or ask about a specific pull request |

## Project layout

```
prbot/      the bot: GitHub client, diffs, prompts and schemas, reviews, the watcher, the chat agent and page, RAG, fixes
distill/    training data for the fine-tuned reviewer, the training notebook and the Ollama Modelfile
bakeoff/    the model bake-off, the eval runner and every results file (bakeoff/results/)
eval/       the planted bugs, the answer key and the judge's reference labels
scripts/    setup check, secrets check, planting the demo pull requests, screenshots
tests/      pytest tests
docs/       architecture, walkthrough, plan, decisions, observations, key numbers, report draft, presentation notes, screenshots
data/       made when you run it: the activity log, the code index, training data (never committed)
```

## Documents

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the parts fit together.
- [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md): one real run, step by step with pictures: a teammate's PR reviewed while you're away, then explained, fixed and re-reviewed from the chat.
- [docs/REPORT_DRAFT.md](docs/REPORT_DRAFT.md): the report draft, and [docs/PRESENTATION_NOTES.md](docs/PRESENTATION_NOTES.md): notes for the talk.
- [docs/KEY_NUMBERS.md](docs/KEY_NUMBERS.md): every number, with the file it comes from.
- [docs/OBSERVATIONS.md](docs/OBSERVATIONS.md): challenges and observations, with evidence.
- [docs/DECISIONS.md](docs/DECISIONS.md): every design decision, the alternatives and why.
- [docs/PLAN.md](docs/PLAN.md): the plan and day-by-day progress.
- [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md): what each screenshot shows.

## Safety

- **Tokens:** the GitHub token lives only in `.env`, which git ignores. `scripts\check_secrets.py` fails if a token appears anywhere else.
- The bot never runs a pull request's code; it only reads diffs.
- It posts only to the repository in `GITHUB_REPO`, and only with `--post`.
- A fix is committed only after a person types `apply` (the model can't commit), and not if the branch moved or the pull request comes from a fork.
- The planting script refuses any repository whose name doesn't contain `demo`.
