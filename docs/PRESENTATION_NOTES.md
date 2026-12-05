# Presentation notes (Mon Dec 7)

About 10 to 11 minutes for 14 slides. Split the slides between speakers as you like; if time is short, shorten slides 6 and 9. The deck: https://claude.ai/artifact/Sn43EjkXxihKYfRC8NUbQ2 (Share › Export downloads it as PowerPoint or PDF). Numbers and their sources: [KEY_NUMBERS.md](KEY_NUMBERS.md).

## Talk track

**1. Cover (20 s).** We built pr-review-bot: an AI reviewer that runs on one laptop, reviews pull requests while you're away, and tells you what it did when you come back. Free, with a local model on an 8 GB GPU.

**2. The idea (40 s).** Open a PR, walk away, come back, ask the chatbot what happened. The PRs are on our demo repo, a public copy of `requests` where we plant bugs on purpose, so we always know the right answer. Ground rules: no paid APIs, the model runs on the laptop, and code is committed only after a person types "apply".

**3. How it fits together (60 s).** Three flows. While you're away, a watcher checks GitHub every minute, the local model reviews each new commit with its answer forced into a JSON schema, and the review is posted and logged in SQLite. When you're back, the chat model picks tools and our code runs them. To fix a PR, the model drafts a fix, you see the diff, and only typing apply commits it; the watcher then reviews the new commit.

**4. Away mode (40 s).** A real run: 9 new PRs reviewed and posted within two minutes, 2 to 4 seconds each. Shown is PR #10: the planted off-by-one on line 630, flagged critical, with a suggested fix. Each commit is reviewed exactly once, even after a crash, because the database key is PR plus commit.

**5. Coming back (50 s).** Opening the page runs a catch-up: the model calls `get_activity`, and code returns what happened since your last visit. Two things are decided by code, not the model: the counts (it once said 8 PRs when there were 9) and what needs attention (security, critical or major labels go first).

**6. Follow-up questions (50 s).** Follow-ups use tools too: `get_review` reads the stored finding; `search_code` is our RAG over the whole repo, by name, keyword and meaning. An honest note: retrieval found the right code, but in 3 of 4 runs the 4B model got one detail backwards.

**7. Schemas (60 s).** The model sees the diff with a line number on every line, so it copies numbers instead of counting. The schema only allows lines inside the diff, so GitHub never rejects a comment. Ollama turns the schema into a grammar and blocks any token that would break it. That fixes the shape of the answer, not whether it's right, so code also drops style comments and decides what needs attention.

**8. Fixing a PR (45 s).** "Fix PR #8" shows a proposed diff; nothing changes yet. After someone types apply (PR #5 here), the page commits and the watcher re-reviews the new commit. In 2 of 5 runs the model said the fix was done before anyone typed apply; the commit still waited, because code controls it.

**9. Choosing a model (45 s).** Four models reviewed the same 4 small diffs. We chose `qwen3.5:4b`: tied on bug lines, among the fastest, and it leaves VRAM free. Fitting in VRAM predicted speed better than size: a 9B ternary model was as fast as the 4B one, and mimo spilled onto the CPU.

**10. Measuring review quality (60 s).** 43 PRs: 28 planted bugs, 10 of them security bugs, plus 15 clean PRs. A second model judges each explanation with two yes/no questions. Almost every setting puts a comment on the buggy line; explaining the bug is the hard part. Related code and thinking didn't help; hiding the PR description nearly tripled false alarms; `qwen3:8b` explains one more bug but flags 9 of 15 clean PRs.

**11. The biggest surprise (40 s).** On our first 12 PRs the bot explained 8 of 9 bugs. On all 43, 12 of 28: 7 of the first 9, but only 5 of the 19 new ones. We had built the bot while looking at those first bugs. Lesson: test on bugs you didn't build with.

**12. Tests and the bot (40 s).** `requests`' own tests caught 17 of 28 bugs, the bot 12, together 22. The bot explained 5 bugs the tests let through. Of the 6 bugs both missed, 4 are security bugs.

**13. Challenges (60 s).** Four problems and what we changed: the models invented time windows (code now picks the window); our first judge was lenient (yes/no questions, verdict computed in code); the model misread a log line as "merged" (plainer log lines, counts from code); and thinking sometimes ran until the context window was full and returned nothing (ask again without thinking, save every result).

**14. Limits and next steps (40 s).** The 4B model explains only 3 of 10 security bugs, and an extra thinking pass didn't change that. Next: distillation from a bigger model, a hand-written grammar that allows short reasoning before the JSON, keeping both reviews in the security pass, and a person checking the judge. Thank you; questions?

## Likely questions

- **Why a 4B local model and not GPT or Claude?** The rules were $0 and running on the laptop. We measured four local models and picked the best fit for 8 GB.
- **How do you know the judge is right?** It answers two yes/no questions and code computes the verdict. It agreed with 5 of 6 reference labels, but Claude Code wrote those labels while building, so a person still has to check them: a blind checklist of 30 comments is ready (`eval/labels_to_check.md`).
- **Why did related code (RAG) hurt?** The 4B model seems distracted by extra code: prompts nearly doubled (555 to 1,013 tokens) and false alarms doubled. A bigger model might use it better (D14). The chat's code search still uses it.
- **Could a PR description trick the bot (prompt injection)?** Our planted PRs come with persuasive descriptions. Hiding the description didn't improve explanations and raised false alarms. Even if tricked, the bot can't run code, can't commit without a person's apply, and its token works only on the demo repo.
- **What stops the model from citing a line that doesn't exist?** The schema only allows lines GitHub accepts, so it can't.
- **Why polling instead of webhooks?** A webhook needs a public address into the laptop. Polling with an ETag works on home Wi-Fi, and unchanged answers don't count against GitHub's limit.
- **Are the numbers repeatable?** Mostly. Temperature 0 still differs slightly between runs, and with 28 bugs one bug is about 4 points, so gaps of one or two are noise. The 8-vs-4 RAG gap on the first eval repeated exactly.
- **How long does the eval take?** About 50 minutes of reviews and 2 hours of judging on the laptop, plugged in.
