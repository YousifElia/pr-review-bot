# Architecture

pr-review-bot reviews GitHub pull requests with a model running on the laptop, posts the review on the PR, and answers questions about what it did in a chat page. Everything runs on one laptop (RTX 4060 laptop GPU, 8 GB); GitHub is the only outside service, and it costs $0.

![How the parts fit together](architecture.png)

`architecture.svg` is the same diagram as an editable vector file.

## The three flows

**1. While you're away: the watcher reviews new PRs** (`python -m prbot watch --post`)

1. `watcher.py` asks GitHub for the open PRs every 60 s. It sends the ETag (a version tag) from the last answer, so "nothing changed" costs nothing against the API limit.
2. Every PR whose latest commit has no review yet becomes a job in `jobs.py`. The database key is PR + commit, so no commit is reviewed twice, even after a crash or a restart. With `--new-only`, the PRs already open when the watcher starts are left alone, so starting it on a repo with a backlog doesn't review and post on all of it (D56).
3. `review.py` reviews one changed file at a time:
   - `diff.py` splits the diff into hunks and prints a line number next to every line, so the model copies line numbers instead of counting them.
   - A review of a PR's new commit is also told what the bot flagged on the PR's older commits, and not to suggest bringing any of it back (D57). A PR's first review gets the same prompt as before.
   - A JSON schema is built for that file: `line` may only be a line GitHub accepts comments on, and `severity` and `category` come from fixed lists. Ollama turns the schema into a grammar, so the answer always parses (constrained decoding).
   - The answer is checked with pydantic. Style nitpicks are dropped by code, because every model ignored "skip style" in the prompt.
4. `post.py` posts one GitHub review per commit: a summary plus inline comments. A suggestion becomes a one-click suggested change only if it parses in place of its line and passes the same checks as a fix (`fixcheck.py`). One that parses but fails is left out, and its comment is posted without it (D57); one that doesn't parse is shown as plain text.
5. Every step is written to the activity log in SQLite (`store.py`).

**2. When you're back: the chatbot** (`python -m prbot chat`, then http://127.0.0.1:7860)

1. `chat_app.py` is a Gradio page. When it opens, it sums up everything since your previous visit.
2. `agent.py` runs a tool-calling loop. The model can only ask for one of six tools; our code runs it and returns JSON. Then the model asks for another tool or answers.
   - `get_activity`: what happened since your last visit. Code picks the time window, and the counts come from code: the model once said 8 PRs for 9.
   - `get_review`: one PR's stored review (finding, file, line, severity).
   - `list_pull_requests`: the open PRs.
   - `search_code`: RAG over the repository (see `rag.py` below).
   - `review_pull_request`: review a PR now; it's posted on GitHub only with `post=true`, which the prompt allows only when you clearly ask.
   - `propose_fix`: flow 3.
3. Code, not the model, decides what needs attention: reviews labelled security, critical or major go first.

**3. Fixing a PR: the model proposes, a person commits**

1. "Fix PR #5." → `fixer.propose` asks the model for replacement code for each flagged line (up to 3) and checks the patched file (`fixcheck.py`, D55): it must compile, and every name the fix adds must exist. Imports are checked against the repo's own files at the PR's commit and against Python's standard library, without running anything. A fix that fails gets one more try, with the reason. Then the chat shows the diff. Nothing changes on GitHub yet.
2. Only when a person types `apply` does the page (not the model) call `fixer.apply`. It commits through GitHub's API, and refuses if the branch moved since the proposal or the PR comes from a fork.
3. The watcher sees the new commit and reviews it like any other, knowing what it flagged before (D57).

## Shared parts

| Part | What it does |
|---|---|
| `store.py`, `data/prbot.sqlite` | Tables `reviews`, `comments`, `events` (the activity log) and `state` (e.g. your last visit). The watcher writes; the chat page reads. WAL mode lets both processes use the file at once. |
| `rag.py`, `data/index.sqlite` | The code index. Python files are cut into functions, methods and class headers with `ast`; each chunk is embedded with `qwen3-embedding:0.6b` and also indexed for keywords (SQLite FTS5, ranked by BM25) and exact names. Rankings are merged with reciprocal rank fusion (RRF). Used by `search_code`; reviews leave it out unless `--rag` (it made reviews worse, D14). |
| `llm.py` | Talks to Ollama over plain HTTP. `chat_json` asks again without thinking when thinking fills the context window (D50). |
| `github.py` | A small GitHub REST client with only the calls the bot needs. Errors never print the request headers, which hold the token. |
| `config.py` | Settings from `.env`. The token is left out of every printout. |
| `cli.py` | The `python -m prbot ...` commands: `review`, `watch`, `chat`, `ask`, `activity`, `index`, `search`, `fix`, `show-prompt`. |

## Models

| Model | Used for | Why |
|---|---|---|
| `qwen3.5:4b` | Reviews, chat, fixes | Bake-off winner: tied on bug lines, 64 tokens/s, 4.0 GB of VRAM, leaving room for longer prompts (D4) |
| `qwen3-embedding:0.6b` | The code index | Small and fast |
| `mimo-v2.6:9b-q4_K_M` | Judging the eval only | A different model from the ones scored; explained bugs best in the bake-off but runs at 36 tokens/s with 12% on the CPU |

Settings: temperature 0, an 8,192-token context window. `--think` lets the model reason first; `--security-pass` reviews quickly, then again with thinking on files that touch auth, cookies, proxies, redirects or TLS (opt-in: no gain measured, D51).

## Evaluation (offline, nothing is posted)

- `scripts/seed_demo_prs.py` plants bugs from `eval/planted_bugs.json` in the demo repo (one branch, commit and PR each) and records where each bug is in `eval/answer_key.json`.
- `bakeoff/eval_run.py` reviews all 43 eval PRs under 9 settings (the 9th is the fine-tuned model). Recall: a comment within ±3 lines of the bug. Explained: a judge model (`mimo-v2.6`) answers two yes/no questions about each comment, and code turns them into correct, partial or wrong. Every review and verdict is saved as it's made, so `--resume` can finish a run that stopped.
- `bakeoff/ci_vs_bot.py` compares `requests`' own CI tests with the bot, PR by PR. A test job counts only if it passes on main and fails in every run on the PR (D42, D49).
- `bakeoff/labels_to_check.py` writes a checklist for a person to label, with the judge's verdicts hidden, and merges the labels back (D46).

## Ground rules

- The bot never runs a PR's code; it only reads diffs through GitHub's API.
- Only a person typing `apply` commits code. The model can propose a fix but has no tool that commits; the chat page handles the word `apply` itself.
- The bot posts only to the demo repo `YousifElia/requests-review-demo` (a copy of `psf/requests`): its fine-grained token works on that repo alone.
- The GitHub token stays in `.env`, which git ignores; `scripts/check_secrets.py` fails if a token shows up anywhere else.

## Project structure

```text
pr-review-bot/
├── prbot/                    the bot (about 2,500 lines of Python)
│   ├── watcher.py            away mode: poll GitHub, queue reviews
│   ├── jobs.py               one review job: review, post, log
│   ├── review.py             per-file review with a JSON schema; optional thinking and security pass
│   ├── diff.py               hunks, line numbers, the lines GitHub accepts comments on
│   ├── post.py               one GitHub review with inline comments
│   ├── chat_app.py           the Gradio chat page
│   ├── agent.py              tool-calling loop and the 6 tools
│   ├── fixer.py              propose a fix; commit it only after "apply"
│   ├── fixcheck.py           a fix must compile, and every name it adds must exist
│   ├── rag.py                code index and hybrid search
│   ├── store.py              SQLite: reviews, comments, activity log, state
│   ├── llm.py                Ollama client (chat, JSON with fallback, embeddings)
│   ├── github.py             minimal GitHub REST client
│   ├── config.py             settings from .env
│   └── cli.py                python -m prbot ...
├── bakeoff/                  experiments
│   ├── bakeoff.py            Phase 0 model bake-off (4 small diffs)
│   ├── rag_experiment.py     Phase 3 RAG experiment
│   ├── eval_run.py           the eval: 9 settings x 43 PRs, judged
│   ├── ci_vs_bot.py          requests' CI vs the bot
│   ├── labels_to_check.py    blind checklist so a person can check the judge
│   └── results/              every run's report (.md) and raw rows (.jsonl)
├── eval/
│   ├── planted_bugs.json     the bugs we planted, with why each one is a bug
│   ├── answer_key.json       PR number, file and line of every planted bug
│   ├── judge_labels.json     reference labels for checking the judge
│   └── labels_to_check.md    the checklist waiting for a person
├── distill/                  training data for the fine-tuned reviewer, the Colab notebook, the Modelfile
├── scripts/                  setup check, secret check, seeding demo PRs, screenshots
├── tests/                    130 tests, with a fake GitHub and a fake model
├── docs/                     PLAN, DECISIONS (D1-D56), OBSERVATIONS, WALKTHROUGH, this file, screenshots
└── data/                     git-ignored: SQLite files, the repo copy, the CI cache
```

Decisions are numbered in [DECISIONS.md](DECISIONS.md) (D-numbers above); surprises and problems are in [OBSERVATIONS.md](OBSERVATIONS.md).
