# PR Review Bot: project plan

LLM course project. Presentation **Mon Dec 7, 2026** (screenshots, no live demo). One-page report due **Sat Dec 12, 2026**.

**Demo story:** open a PR, walk away, come back, and ask the chatbot what it did.

Decisions behind this plan: [DECISIONS.md](DECISIONS.md). Surprises and problems: [OBSERVATIONS.md](OBSERVATIONS.md), which becomes the "challenges and observations" slide.

## How it fits together

```text
PR opened on the demo repo
  → watcher.py notices within 60 s (it keeps running while you're away)
  → review engine: diff → related code (RAG) → LLM → JSON checked against a schema
  → review posted on the PR; every step written to an activity log (SQLite)
You come back
  → chat_app.py: "what did you do while I was away?" → reads the log → summary
  → "fix PR #14" → shows the diff → you say yes → commit → watcher reviews it again
Underneath: Ollama on the GPU (one chat/review model + one small embedding model)
```

Two ground rules:

- **The bot asks before it pushes code.** While you're away it only *suggests* fixes (GitHub suggested changes). In chat, "fix PR #14" shows the diff and commits only after you say yes. Small models write wrong fixes often enough that unattended pushes are a real risk.
- **Public repos: read, don't write.** The chatbot can review any public PR in chat, but it posts only to our demo repo: a copy of `psf/requests` where we open PRs containing bugs we planted. Because we know where every planted bug is, those PRs are also the eval set.

## Status (Sun Dec 6)

- Phase 0 done: tools installed; bake-off run on all 4 models (`bakeoff/results/SUMMARY.md`); `qwen3.5:4b` chosen.
- Phase 1 done: demo PRs #1–#3 with planted bugs; first review posted on PR #2.
- Phase 2 done: watcher, activity log, chat page with tools and a welcome-back summary; the posting run reviewed PRs #1, #3 and the new PR #4 while "away" (Tue 21:49).
- Phase 3 done: code index, focused retrieval in reviews, `search_code` in chat, the RAG experiment (`bakeoff/results/rag-2026-12-01_2222.md`), and "fix PR #N" (proposal with a diff; commit only when a person types `apply`; one-click suggested changes when they parse). Live fix done on demo-only PR #5 (Wed 08:59): proposed → `apply` → committed → re-reviewed.
- Phase 4 done (Wed Dec 2): eval set of 9 planted bugs + 3 clean PRs; judge checked against reference labels (10/10; the labels were written by Claude Code, not a person); 6 settings compared (`bakeoff/results/eval-2026-12-02_0948.md`). Result: reviews now skip related code (8/9 explained vs 4/9). Screenshot checklist: `docs/SCREENSHOTS.md`.
- Phase 5 done early (Thu Dec 3): a 14-slide deck (Claude slides artifact, downloads as .pptx or PDF) built from scripted screenshots (`scripts/take_screenshots.py`, `docs/screenshots/`). Fixed along the way: counts from code in the catch-up, plainer log lines for fixes, the PR title in fix proposals, CI counted against main (tests 7/9, bot 8/9, together 9/9). Next: the group edits the deck (team names on the cover), then Phase 6.
- Phase 6 started early (Thu Dec 3 night), item 1: the eval set grew to 43 PRs, #1–#44 without the demo-only #5 (28 planted bugs, 10 of them security incl. 5 replays of real `requests` CVE fixes; 15 clean). Every change was checked against `requests`' own 631 tests first: the clean ones pass, the tests catch 10 of the 19 new bugs. The full eval (7 settings) is running; the CI comparison (`bakeoff/ci_vs_bot.py`) waits for GitHub CI. Item 2 coded: the thinking security pass (`--security-pass`, D48, eval setting 7), to be measured once the full eval is done. Fri Dec 4: that first run paused overnight (the laptop slept) and then crashed when thinking filled the context window on PR #37 (D50); fixed, and all 8 settings restarted at 12:38 (saving as it goes). CI finished on every PR; flaky jobs no longer count (D49).
- Phase 6 items 1–2 done (Fri Dec 4, `bakeoff/results/eval-2026-12-04_1239.md`): on 43 PRs the default explains 12/28 bugs (7/9 old, 5/19 new) and flags 4/15 clean PRs; thinking doesn't help (12/28), RAG still hurts (10/28). The security pass explained 11/28 (security 3/10, same as without it) at 3x the median time, so it stays opt-in (D51). requests' CI caught 17/28; with the bot, 22/28. A person should fill in `eval/labels_to_check.md` to check the judge.
- Presentation kit (Sat Dec 5): the deck now shows the 43-PR numbers (slides 10–14: eval table, "a bigger eval set cut the score in half", tests vs bot, a thinking-loop challenge, next steps). New docs for the report and the talk: `docs/ARCHITECTURE.md` with `architecture.svg`/`.png`, `docs/REPORT_DRAFT.md`, `docs/KEY_NUMBERS.md`, `docs/PRESENTATION_NOTES.md`. Next: item 3 (distillation, go/no-go Wed Dec 9 noon), which needs a free Kaggle or Colab GPU session on a group member's account.
- Phase 6 item 3 started (Sat Dec 5): the training data is made on the laptop. The teacher (`mimo-v2.6:9b`) plants bugs in functions from other installed packages, never `requests`, and code checks each answer (D52). Four pilots on the same 30 functions showed that without thinking most accepted comments were wrong, and that cut-off thinking gives wrong answers; that set the teacher's settings and a 5-second blind second look (D53, `bakeoff/results/distill-pilots-2026-12-05.md`). The full run (`data/distill/run1`, 1,300 functions) started at 15:51 and runs overnight on the charger with the lid open. Next: judge a sample of its bugs, build the dataset (`distill.build_dataset`), then the training notebook for a free Colab or Kaggle GPU.
- Phase 6 item 3, training data ready (Sun Dec 6): run 1 finished at 10:02 after 18.2 h and kept 232 bugs and 205 harmless edits. Of 20 bugs checked against the libraries' source, 18 name a real bug and its cause, though about 1 in 3 overstates the effect (`bakeoff/results/distill-run1-sample-2026-12-06.md`). The fixes' PR titles gave the answer away ("Restore ..."), so the teacher rewrote them (`distill.retitle`, D54): the PR text alone now tells a bug from its fix 77% of the time instead of 92%. Training file: 512 examples plus 36 held out (232 bug, 205 harmless edit, 111 correct fix). The training notebook (`distill/train_reviewer.ipynb`: LoRA on Qwen3.5-4B, exported as a GGUF) and an Ollama Modelfile are written but not yet run. The project is on GitHub (private for now): `YousifElia/pr-review-bot`, with a step-by-step README for running it on another computer. Next: a group member runs the notebook on a free Colab or Kaggle GPU; then import the model into Ollama and run the 43-PR eval before the go/no-go (Wed Dec 9 noon).
- Phase 6 item 3, the eval is ready for the fine-tuned model (Sun Dec 6): setting 8 of `bakeoff/eval_run.py` is the default setting with `pr-reviewer-4b`, and `--only 0,8` puts the two side by side in one report (about 35 min). A missing model now stops a hand-picked run (`--only`, `--quick`) before any review; the full run skips that setting and says so.
- Phase 6 item 3, run 1 trained and measured (Sun Dec 6): the notebook ran on a free Colab T4 after two fixes (`datasets` 4, 52f053e; the model now goes to Google Drive because Colab's download stops at 2 GB, 88b5066), and `pr-reviewer-4b` is in Ollama. On the 43 PRs (`bakeoff/results/eval-2026-12-06_1527.md`) it flags 1/15 clean PRs (the default 4/15) and 12 of its 13 comments are on real bugs, but it comments on only 12 of the 28 bugs and explains 9/28 (the default 13/28 in the same run; 7 against 13 after Claude Code re-read the judge's verdicts). Next: the go/no-go (Wed Dec 9 noon). One option is a second run with fewer "no comment" examples (58% of run 1's).
- Walkthrough for the talk (Sun Dec 6 evening): a cleaner architecture diagram (`docs/architecture.svg`/`.png`), and one real run on a teammate-style PR #45, written up with 10 pictures in `docs/WALKTHROUGH.md`. The watcher (new `--new-only`, D56) reviewed it with nobody at the laptop, and the chat explained it, fixed it after `apply`, and reported the re-review. Along the way the fixer got a name and import check with one retry (D55): a dry run had imported a function that doesn't exist. Seen in the run: the re-review suggested undoing the fix, and the review's suggested change wouldn't run (OBSERVATIONS.md).

## Timeline

| Phase | When | Result |
|---|---|---|
| 0. Setup + model bake-off | Tue Dec 1 | Everything installed; model chosen from measurements |
| 1. Review on command | Wed Dec 2 | The bot posts a real review on a PR |
| 2. Away mode + chatbot = **MVP** | Thu Dec 3 | Open a PR, leave, come back, ask what happened |
| 3. RAG + "fix PR #N" | Fri Dec 4 | Reviews that see related code; fixes after your OK |
| 4. Experiments | Sat Dec 5 | Speed, memory and quality numbers, plus screenshots |
| 5. Slides | Sun Dec 6 | Deck for Mon Dec 7 |
| 6. Report upgrades | Tue Dec 8 – Fri Dec 11 | Bigger eval, thinking pass, distillation, hand-written GBNF |
| Report | Sat Dec 12 | One page + README |

## Phase 0: Setup and model bake-off (Tue Dec 1)

- Delete `gemma4:e4b` (9.6 GB) and update Ollama 0.30.10 → 0.40.19.
- Download `qwen3:8b`, `qwen3-embedding:0.6b`, and newer models that might fit in 8 GB of VRAM.
- Project folder with its own git repo and a Python 3.12 environment. No PyTorch locally; training happens on free cloud GPUs.
- Bake-off (`bakeoff/bakeoff.py`): every model reviews 4 small diffs (3 with planted bugs, 1 clean). Recorded: valid JSON, bugs found, false alarms, tokens per second, share of the model in VRAM, and whether schema + thinking work together.
- GitHub, by hand: a public copy of `psf/requests` and a fine-grained token that only works on that repo, stored in `.env`.

**Concept: tokens per second.** To write each token, the GPU reads the model's weights. VRAM is several times faster to read than normal RAM, so a model that doesn't fit completely in VRAM slows down sharply. `ollama ps` shows "100% GPU" or a CPU/GPU split.

## Phase 1: Review one PR on command (Wed Dec 2)

Goal: one command posts a real review, with comments on specific lines, on a PR.

- Fetch the PR's diff, split it into files and hunks, and work out which lines GitHub accepts comments on.
- For each changed file, send the model the PR title and description plus the hunks, with a line number printed next to every line.
- Give Ollama a schema built for that file: `line` must be one of the lines GitHub accepts; `severity` and `category` come from fixed lists; at most 5 comments; `suggestion` is optional.
- Check the result, drop nitpicks, and post everything as one GitHub review.
- A script plants bugs and opens the first 3 demo PRs.

**Concept: diff hunk.** One block of changed lines (`+` added, `-` removed) with a few unchanged lines around it. GitHub accepts comments only on lines inside a hunk; a comment anywhere else fails with HTTP 422.

**Concept: constrained decoding (where GBNF fits).** At every step the model scores every possible next token. Ollama turns the schema into a grammar and blocks any token that would break it. Because `line` can only be one of a fixed list, the model *can't* name a line GitHub would reject. This controls the shape of the answer, not whether it's right.

**Concept: printed line numbers.** LLMs can't count lines reliably. Printing the number next to each line turns counting into copying.

## Phase 2: Away mode + chatbot = the MVP (Thu Dec 3)

- **SQLite tables** store PRs and the last commit reviewed, review jobs, the activity log, and when you last opened the chat.
- **`watcher.py`** checks the open PRs every 60 s. A new PR or a new commit becomes a job: review, post, log. It catches up after a restart or sleep, keeps Windows awake while it works (closing the lid still puts the laptop to sleep), and never runs the PR's code.
- **`chat_app.py`** is a Gradio web chat. The model can call tools: `get_activity(since)`, `get_review(pr)` and `review_pr(pr, post)`. When you open it, it tells you everything since your last visit.
- **Code decides what happens next, based on the schema.** If a review has a major security finding, the code (not the model) puts it at the top of the summary and, later, sends that file to the thinking pass.

**Concept: polling vs webhooks.** Polling means asking GitHub every minute whether anything changed. A webhook means GitHub contacts the laptop instead, which needs a public address pointing into it. Polling works on home Wi-Fi without exposing anything. With an ETag (a version tag GitHub hands out), GitHub replies "not modified" when nothing changed, and those replies don't count against the API limit.

**Concept: idempotency.** No commit is ever reviewed twice, even after a crash: each review is stored under the key (PR, commit).

**Concept: tool calling (the agent loop).** Instead of answering in text, the model can reply "call `get_activity` with since=…". Our code runs that tool, sends back the result, and repeats until the model answers in plain text. The model chooses which tool to call; our code decides which tools exist.

**Concept: retrieval doesn't always mean vectors.** "What happened while I was away" is a database query over the log. The LLM only turns the result into a summary.

## Phase 3: RAG + "fix PR #N" (Fri Dec 4)

RAG:

- Index the repo. Python files are split into functions and classes with Python's built-in `ast` module; other files into blocks of lines. Each piece is turned into an embedding with `qwen3-embedding` and stored in SQLite.
- For each changed file, gather related code three ways: definitions of the functions and classes the diff uses (exact lookup), code with similar meaning (embeddings), and code that shares rare words (keyword search). Combine the rankings and keep what fits in the prompt.
- Chat tool `search_code` for questions like "where is X defined?".

Fixes:

- Reviews include GitHub suggested changes.
- "fix PR #14" collects the bot's suggestions (writing any missing ones) and shows the combined diff. On "yes" it commits to the PR's branch, and the watcher reviews the new commit.

**Concept: embedding.** A list of numbers that represents what a piece of text means; similar code gets similar lists. *Cosine similarity* measures how close two of them are.

**Concept: chunking.** Cutting the repo into retrievable pieces. Whole functions work better than fixed 50-line slices, which can cut a function in half.

**Concept: why embeddings alone are weak for code.** A diff that calls `rebuild_auth()` needs that function's definition, not code that merely looks similar. Names in code are exact strings, so exact lookup and keyword search (BM25, built into SQLite's FTS5) catch what embeddings miss. *Reciprocal rank fusion* combines the rankings, so anything ranked high by any method rises to the top.

**Concept: no vector database.** A few thousand chunks of about 1,000 numbers each is a small table; numpy compares against all of them in milliseconds. Vector databases pay off at millions of chunks.

**Concept: context window and KV cache.** The context window is how many tokens the model sees at once. The KV cache is the memory holding them, and it grows with the window. On 8 GB, a large window can push the model onto the CPU. Ollama also quietly cuts off prompts longer than the window, so we set the window ourselves and count tokens.

## Phase 4: Experiments and screenshots (Sat Dec 5)

- **Mini eval set:** about 10 PRs with planted bugs plus 3 clean PRs, with the answers in a JSON file.
- **Compare:** model size (8B / ~4B / ~1.7B), thinking on/off, RAG on/off, context window (4k / 8k / 16k), temperature 0 vs 0.8, and the PR description shown vs hidden (the planted PRs come with persuasive descriptions: can one talk the model out of a bug?). For each, record precision, recall, seconds per PR, tokens per second, and the GPU/CPU split.
- Turn OBSERVATIONS.md into the "challenges and observations" slide.

**Concept: precision and recall.** *Precision*: how many of the bot's comments point at real bugs (low = an annoying bot). *Recall*: how many of the planted bugs it caught. *F1* combines the two. Clean PRs matter because that's where false alarms show up.

**Concept: temperature.** How random the word choices are. At 0 the model always picks the most likely token, so runs repeat; higher values give more varied output.

**Concept: small samples.** With 13 PRs, one bug is about 10% recall, so small differences are noise. Say so on the slide.

## Phase 5: Slides (Sun Dec 6), present Mon Dec 7

One screenshot for each example in the course announcement: multi-turn chat, a schema controlling the flow, RAG, parameter changes vs compute, and tool calls. Distillation goes in the report. The group can build the slides from the screenshots and OBSERVATIONS.md.

## Phase 6: Upgrades for the report and resume (Tue Dec 8 – Fri Dec 11)

In order; stop wherever time runs out:

1. **Bigger eval set (30–50 PRs):** more planted bugs, more clean PRs, and real past security fixes from requests' history, undone so they become "buggy PRs" (e.g. CVE-2018-18074, where requests kept sending the Authorization header after a redirect from HTTPS to HTTP). This produces the final results table.
2. **Thinking security pass:** files that touch auth, redirects, TLS, file paths or subprocess, or that the first review flags as security issues, are reviewed again with thinking on. Measure the bugs gained against the seconds added.
3. **Distillation (go/no-go Wed Dec 9, noon):** a larger open model (the teacher) runs on a free Kaggle or Colab GPU and writes ~500–1,000 reviews of diffs from *other* repos. It must never see the eval repo, or the score means nothing. Free API tiers are rate-limited and many don't allow training on their outputs, so the teacher is an open model. A small model (the student) is fine-tuned on those reviews with LoRA on free Colab, exported to GGUF (the single-file model format Ollama loads), and scored on the same eval set.
4. **Hand-written GBNF, while the teacher runs:** llama.cpp's server gets a grammar that lets the model write a short reasoning section *before* the JSON, which a JSON schema can't express. Compare with schema-only and with thinking.

Then the one-page report and README.

Resume line to fill in with real numbers: *"Built a local LLM agent that reviews GitHub PRs unattended (Ollama, RAG, constrained decoding, tool calling); on a 40-PR eval set: X% precision, Y% recall, Z s/PR on an 8 GB laptop GPU."*

## Assumptions

About a 10-minute talk; the builder works on this most of each day; the GPU is free this week; Python as the main language; the chat runs as a local web page.

## Working agreement

- Each phase: design explained first, then code in small, commented files. The builder runs it and changes one thing by hand.
- Pause after every phase for an OK. No commits or pushes without it.
- `.env` (the GitHub token) is never committed.
