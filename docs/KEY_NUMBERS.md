# Key numbers, with where each one comes from

For the slides, the report and the Q&A. File paths are relative to the project folder.

## Setup

- Laptop: RTX 4060 laptop GPU (8 GB of VRAM), 16 GB of RAM. Ollama 0.40.19, temperature 0, context window 8,192 tokens.
- Reviewer: `qwen3.5:4b`. Embeddings: `qwen3-embedding:0.6b`. Judge (eval only): `mimo-v2.6:9b-q4_K_M`.
- Code: about 2,200 lines in `prbot/` and 1,900 in `distill/`; 112 tests pass. Cost: $0.

## Model bake-off (Tue Dec 1): 4 small diffs, 3 with a planted bug

Source: `bakeoff/results/SUMMARY.md`

| Model | Download | Speed | GPU memory | Bug lines | Explained |
|---|---|---|---|---|---|
| `qwen3.5:4b` (chosen) | 3.3 GB | 64 tokens/s | 4.0 GB, all on GPU | 3/3 | 2/3 |
| `qwen3:8b` | 5.2 GB | 45 tokens/s | 6.0 GB, all on GPU | 3/3 | 1/3 |
| `bonsai-2:9b` (ternary) | 3.2 GB | 65 tokens/s | 3.7 GB, all on GPU | 3/3 | 2/3 |
| `mimo-v2.6:9b` | 6.6 GB | 36 tokens/s | 6.3 GB, 88% on GPU | 2/3 | 2½/3 |

## Away mode (Wed Dec 2, 08:55 to 08:57)

- 9 of 9 new PRs reviewed and posted within two minutes, 2 to 4 s each (the watcher polled every 30 s in that run). Source: deck slide 4; the run is logged in `docs/OBSERVATIONS.md`.

## First eval (Wed Dec 2): 12 PRs, 9 planted bugs and 3 clean

Source: `bakeoff/results/eval-2026-12-02_0948.md`, repeated in `eval-2026-12-02_1004.md`

- Only the diff: 8 of 9 explained; with related code (RAG): 4 of 9. The second run gave the same numbers.
- The judge agreed with 10 of 10 reference labels (written by Claude Code; see the correction at the top of those files).

## Final eval (Fri Dec 4): 43 PRs, 28 planted bugs and 15 clean

Source: `bakeoff/results/eval-2026-12-04_1239.md`

| Setting (`qwen3.5:4b` unless named) | Bug line hit | Explained | Comments on bugs | Clean flagged | s per PR (mean) |
|---|---|---|---|---|---|
| Only the diff (default) | 28/28 | 12/28 (+1 partial) | 28/32 | 4/15 | 2.0 |
| With related code (RAG) | 27/28 | 10/28 (+3) | 27/35 | 8/15 | 2.7 |
| Thinking | 23/28 | 12/28 (+5) | 23/27 | 3/15 | 13.8 |
| RAG + thinking | 26/28 | 13/28 (+4) | 26/31 | 4/15 | 22.7 |
| PR title and description hidden | 27/28 | 12/28 (+4) | 27/40 | 11/15 | 1.9 |
| `qwen3:8b` | 26/28 | 13/28 (+2) | 26/39 | 9/15 | 2.4 |
| `bonsai-2:9b` | 24/28 | 7/28 (+1) | 24/33 | 9/15 | 1.9 |
| Security pass | 25/28 | 11/28 (+4) | 25/30 | 4/15 | 15.5 |

- Security bugs explained: default 3/10, security pass 3/10, thinking 3/10, RAG + thinking 4/10, `qwen3:8b` 2/10.
- Old vs new bugs (default): 7 of the first 9 explained, 5 of the 19 added later.
- Median seconds per PR: default 1.9, thinking 10.1, security pass 6.2.
- The security pass thought again on 23 of 43 PRs: all 10 security-bug PRs, 5 of 18 other bug PRs and 8 of 15 clean PRs.
- Prompt size: 555 tokens per PR without related code, 1,013 with it.
- Thinking filled the context window 8 times in this run (6,852 to 7,659 tokens, 117 to 133 s each); each time the bot answered again without thinking.
- The judge agreed with 5 of 6 reference labels (written by Claude Code, not yet checked by a person). 30 comments wait for a person in `eval/labels_to_check.md`.

## requests' own tests vs the bot (43-PR run)

Source: `bakeoff/results/eval-2026-12-04_1239-ci.md`

| | requests' tests | The bot (explained) | Either |
|---|---|---|---|
| Security bugs (10) | 5 | 3 | 6 |
| Other bugs (18) | 12 | 9 | 16 |
| All planted bugs (28) | 17 | 12 | 22 |
| Clean PRs flagged (15) | 0 | 4 | |

- The bot explained 5 bugs the tests let through. Missed by both: 6, and 4 of those are security bugs.
- A test job counts only if it passes on main and fails in every run on the PR (one CI job, "urllib3 1.x", fails on main too).

## Fine-tuned model (Sun Dec 6): the same 43 PRs

Source: `bakeoff/results/eval-2026-12-06_1527.md` (`eval_run.py --only 0,8`: both settings in one run)

| Setting (both see only the diff) | Bug line hit | Explained | Comments on bugs | Clean flagged | s per PR (mean) |
|---|---|---|---|---|---|
| `qwen3.5:4b` (default), this run | 28/28 | 13/28 (+1 partial) | 28/32 | 4/15 | 1.8 |
| `pr-reviewer-4b` (fine-tuned) | 12/28 | 9/28 | 12/13 | 1/15 | 0.9 |

- Security bugs: line hit 10/10 vs 4/10, explained 4/10 vs 2/10. Other bugs: line hit 18/18 vs 8/18, explained 9/18 vs 7/18.
- Rated critical or major: 22/28 vs 12/28. All 13 of the fine-tuned model's comments say "major", as do 206 of the 217 bug comments in its training file.
- No comment in this run has a reference label, so the judge's agreement couldn't be computed. Instead, Claude Code re-read every explanation rated correct against `why_it_is_a_bug` in `eval/planted_bugs.json` (not yet checked by a person):
  - Fine-tuned, 9 → 7: #8 says a 599 no longer raises (the bug is 500); #14 says the change drops the Authorization header (the bug keeps it on an https→http redirect).
  - Default, 13 → 13: #19 says the original code was the mistake (rated correct, should be wrong); #26 names the lost prefix order and what it breaks (rated wrong, should be correct).
- The default, Dec 4 vs Dec 6: the same prompts (equal token counts on all 43 PRs) and the same comment lines, but the wording changed on 18 of 43 PRs even at temperature 0. 3 verdicts changed (#1 and #19 to correct, #26 to wrong), so 12 → 13.

Training run 1 (free Colab T4 GPU, Sun Dec 6):

- Training file: 512 examples (217 bugs, 191 harmless edits, 104 correct fixes); in 295 of them (58%) the right answer is "no comment". 36 more held out.
- Held out: 9 of 15 bugs found on the right line, 20 of 21 clean examples left alone, every answer valid JSON.
- Model file: GGUF Q4_K_M, 2,815,884,448 bytes (2.8 GB). Colab's browser download stopped at 2 GiB, so the notebook now copies it to Google Drive.

## Resume line (update after Phase 6)

"Built a local LLM agent that reviews GitHub pull requests unattended (Ollama, RAG, constrained decoding, tool calling). On a 43-PR eval set it commented on every planted bug's line (28/28), 88% of its comments pointed at real bugs, and it explained 43% of the bugs correctly, at 2 s per PR on an 8 GB laptop GPU."
