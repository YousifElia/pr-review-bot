# Screenshot checklist for the presentation (Mon Dec 7)

For the live-walkthrough section there's a separate set: 10 pictures of one real run on PR #45, with the prompts and what each step shows, in [WALKTHROUGH.md](WALKTHROUGH.md) (pictures in `screenshots/walkthrough/`).

The course asks for screenshots, not a live demo, and for what we built rather than concept lectures. Each row maps one of the announcement's example demos to a screenshot and how to get it. Take them in a normal browser window (wide), not the narrow app pane.

Before you start: Ollama running, then in the project folder:

```powershell
.venv\Scripts\python -m prbot chat        # chat page at http://127.0.0.1:7860
```

| # | Announcement example | What to capture | How |
|---|---|---|---|
| 1 | (title / architecture) | The flow from `docs/PLAN.md` ("How it fits together") redrawn as one slide | Slide, no screenshot |
| 2 | Tool calls / agents | Away mode: a PR page with the bot's review and an inline critical comment | https://github.com/YousifElia/requests-review-demo/pull/10 (iter_slices, critical) or /pull/8 |
| 3 | Multi-turn conversation | Chat: the welcome-back summary with "Needs attention" first | Set your last visit back, then open the page: `.venv\Scripts\python -c "from prbot.config import DB_PATH; from prbot.store import Store; Store(DB_PATH).set_state('last_chat_visit', '2026-12-02T13:50:00+00:00')"` |
| 4 | Multi-turn conversation | A follow-up question answered with a tool call ("Used tool: get_review(pr=10)") | Type: `Explain the problem you found in PR #10.` |
| 5 | Schemas so code controls the flow | The JSON schema with `line` limited to the diff's lines | `.venv\Scripts\python -m prbot show-prompt 8` (bottom line: "Lines the schema allows") plus `review_schema` in `prbot/review.py` |
| 6 | Schemas so code controls the flow | Code deciding from labels: style comments dropped, "needs attention" ordering, the judge's yes/no answers turned into verdicts | Code snippets: `prbot/review.py` (D27), `prbot/agent.py` `needs_attention`, `bakeoff/eval_run.py` `judge` |
| 7 | RAG with extra documents | Chat answering a code question with `search_code` | Type: `Where is the Authorization header removed on redirects?` |
| 8 | RAG with extra documents | The RAG story: the 4-PR experiment said focused retrieval was fine; the 12-PR eval reversed it (8/9 correct explanations without related code, 4/9 with) | `bakeoff/results/rag-2026-12-01_2222.md`, then `eval-2026-12-02_0948.md` |
| 9 | Parameters vs compute and performance | Bake-off table: speed, GPU memory, share in VRAM per model | `bakeoff/results/SUMMARY.md` |
| 10 | Parameters vs compute and performance | Eval table: thinking on/off (precision vs seconds), model size (8B flags every clean PR), PR description hidden (no change) | `bakeoff/results/eval-2026-12-02_0948.md` |
| 11 | Tool calls / agents | "Fix PR #5.": the proposed diff in chat, then `apply`, then the commit | Chat history from Wed 08:59, or redo on a new demo-only PR; commit: https://github.com/YousifElia/requests-review-demo/commit/a8bbd7d5f5c48be150a5c321ae0499770e555d15 |
| 12 | Tool calls / agents | Activity log showing the loop closing: proposed → committed → re-reviewed, "no problems found" | `.venv\Scripts\python -m prbot activity --hours 48` (PR #5 lines) |
| 13 | Challenges / observations | 3–4 lines from `docs/OBSERVATIONS.md`: invented time windows, context dilution, the persuasive PR description, the lenient judge | Slide text |
| 14 | Distillation and fine-tuning | (Phase 6, for the report) | — |

More pictures, not in the deck, are in `docs/screenshots/examples/`:

| Picture | What it shows | How |
|---|---|---|
| `github_pr1_security_caught.png` | A security bug caught: credentials kept on a redirect to another host, critical comment on the right line | `scripts/take_screenshots.py examples` |
| `github_pr6_cve_missed.png` | A security bug missed: the CVE-2024-47081 replay, which the bot calls a fix | same |
| `github_pr8_suggested_fix.png` | A one-click "Suggested change" on the right line (HTTP 500 no longer raises) | same |
| `github_pr11_clean_no_problems.png` | A clean PR left alone: "No problems found in 1 file" | same |
| `distill_training_example.png` | One distillation training example: the prompt the 4B model sees, the answer it learns, the three checks | `scripts/distill_example_figure.py data\distill\run1 "httpcore/_synchronization.py::AsyncEvent.wait"` |

The `examples` group never retakes the deck's pictures. Retaking those (`github`) changes their "x days ago" text, so only do it if a slide needs a new picture.

Tips:
- Hide the token: never screenshot `.env`, GitHub's token page, or a terminal that printed it (nothing in this project prints it).
- Most rows are now taken by `scripts/take_screenshots.py` (see the README). Close any other tab showing the chat page first: every page load counts as a visit and can use up the "while you were away" window.
- The CI checks on demo PRs are `requests`' own tests. One job ("urllib3 1.x") fails on main too, so count only test jobs that pass on main: the tests caught 7 of 9 planted bugs, the bot (without related code) 8 of 9, together 9 of 9 (the deck's "ci" slide).
