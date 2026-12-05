# pr-review-bot: a local AI reviewer for GitHub pull requests

[Team names] · [Course name] · December 2026

*Draft, about 750 words: trim to one page. Fill in the last section if distillation or the grammar experiment finishes by Dec 11. Every number is in KEY_NUMBERS.md with its source file.*

## Problem

Pull requests wait for a reviewer. We built a reviewer that works while nobody is at the computer, runs entirely on a student laptop (RTX 4060, 8 GB of VRAM) for $0, and can explain afterwards what it did.

## What we built

A watcher checks GitHub every 60 s. Each new commit is reviewed one file at a time by `qwen3.5:4b` running in Ollama, and the review is posted on the PR as inline comments with suggested fixes. Every step is logged in SQLite. A Gradio chat page answers "what did you do while I was away?" by calling tools (the activity log, stored reviews, code search), and it can propose a fix for a PR, which is committed only after a person types `apply`. Our test bed is a public copy of `psf/requests` where we open PRs containing bugs we planted, so we know the right answers.

## LLM techniques

- **Constrained decoding.** A JSON schema built for each file lets the model cite only lines GitHub accepts comments on. Ollama turns the schema into a grammar, so every answer parses and no comment is rejected. Printing a line number beside each line turned counting into copying.
- **Tool calling.** The model chooses among six tools; our code runs them. Code also picks the time window, the counts and what needs attention, after the model invented timestamps and miscounted PRs.
- **RAG.** Hybrid search over the repository (functions cut with `ast`, embeddings, BM25 keywords and exact names, merged with reciprocal rank fusion) powers the chat's code search.
- **Thinking and an LLM judge.** Reviews can let the model reason first. A second model (`mimo-v2.6`) grades each explanation by answering two yes/no questions, and code computes the verdict.

## Evaluation

43 PRs: 28 with a planted bug (10 security bugs, 5 of them replays of real `requests` CVE fixes) and 15 clean ones, each first run against `requests`' 631 tests. For each setting we count bugs with a comment on the right line, bugs explained correctly (judge), comments on real bugs out of all comments, clean PRs flagged, and seconds per PR.

| Setting (`qwen3.5:4b` unless named) | Explained | Comments on bugs | Clean PRs flagged | s per PR |
|---|---|---|---|---|
| Only the diff (default) | 12/28 | 28/32 | 4/15 | 2.0 |
| With related code (RAG) | 10/28 | 27/35 | 8/15 | 2.7 |
| Thinking on every file | 12/28 | 23/27 | 3/15 | 13.8 |
| Security pass (thinking on sensitive files) | 11/28 | 25/30 | 4/15 | 15.5 |
| PR title and description hidden | 12/28 | 27/40 | 11/15 | 1.9 |
| `qwen3:8b` | 13/28 | 26/39 | 9/15 | 2.4 |

## What we learned

1. **Finding the line is easy; explaining the bug is not.** The default commented on all 28 bug lines but explained 12.
2. **Small eval sets mislead.** On our first 12 PRs the bot explained 8 of 9 bugs; on the 19 bugs we added later, 5.
3. **More context hurt the 4B model.** Related code lowered correct explanations and doubled false alarms, so reviews now leave it out.
4. **Thinking didn't pay off**, not even only on security-sensitive files: the same accuracy at 7 to 8 times the time per PR. Security bugs stay the gap: 3 of 10 explained.
5. **Tests and the bot complement each other.** `requests`' own CI caught 17 of 28 bugs and the bot 12; together, 22. Four of the six missed by both are security bugs.
6. **The PR description helps.** Hiding it raised false alarms on clean PRs from 4 to 11 of 15.

## Challenges

The model invented time windows and miscounted PRs, so both moved into code. Thinking sometimes filled the 8K context window and returned nothing, so the bot now asks again without thinking. The laptop slept during long runs, so the eval saves every result as it goes and can resume. Our first judge agreed with the reference labels on only 5 of 8 comments until its verdict was computed in code from yes/no answers. Those labels were written by Claude Code, our coding assistant, so a person still needs to check them.

## Limits and next steps

One repository, one language, planted bugs, single runs: with 28 bugs, one bug is about 4 points, and temperature-0 runs still differ slightly. Next: distillation, under way since Dec 5. A larger open model (`mimo-v2.6`) adds one realistic bug to functions from other open-source packages (never `requests`) and writes the review comment; code checks every answer, and a second, blind look drops edits that don't actually break anything. The 4B model is then fine-tuned on these examples with LoRA. Also a hand-written GBNF grammar in llama.cpp that allows short reasoning before the JSON. [Results, if done by Dec 11.]
