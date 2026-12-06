# Run 1: a sample of the kept bugs (Sun Dec 6, 2026)

Before training, 20 of the bugs that `data/distill/run1` kept were checked against the libraries' own source code, as `distill-pilots-2026-12-05.md` planned. The run was at 1,167 of 1,300 functions at 08:12 Sunday and still going.

**How the sample was drawn:** take one record per function from `raw.jsonl` (the first, as `distill.build_dataset` keeps it) and keep the first 212 bugs in file order, which were all of them at 08:12. Sort those by id, then take `random.Random(1206).sample(bugs, 20)`.

**Who judged:** Claude Code, not a person. Each comment was read against the library's source in the project's `.venv`, so treat the counts as estimates. The verdicts are the pilots' four:

- **right:** the comment's main claim is true.
- **partly:** the cause is right, but the main effect is wrong or missing.
- **wrong:** the claim is false.
- **not a bug:** the edit doesn't make the code worse.

## Result

| Sample | Right | Partly | Wrong | Not a bug |
|---|---|---|---|---|
| Run 1: 20 kept bugs | 12 | 6 | 1 | 1 |
| Pilot 4, after the code checks and the blind look (8) | 4 | 3 | 1 | 0 |
| Pilot 4, after the code checks only (21) | 7 | 6 | 1 | 7 |

- 18 of the 20 comments name a real bug and its cause, and 12 of those also get the effect right.
- The blind second look let one harmless edit through in 20 (#16). Without it, the pilots kept 7 harmless edits in 21.
- Every comment points at the edited line. 18 have a suggestion, and each of those puts back the original code.
- **What goes wrong:** the cause is right but the effect is overstated or made up.
  - #2 describes a parse error as dropped lines.
  - #6 says data is "silently dropped" where decoding fails loudly.
  - #11 claims a leak "for every lock" that only happens when a thread exits while holding one.
  - #14 calls a wrong match with a module in the same folder a path escape.
  - #20 describes dead connections that the pool never hands out.

## Per-bug verdicts

| # | Function | Asked for | Verdict | Why |
|---|---|---|---|---|
| 1 | httpcore `TLSinTLSStream._perform_io` | a cached value that goes stale | right | TLS bytes written after the first read are never sent; it misses that the first bytes are sent again on every later call |
| 2 | unidiff `Hunk.__init__` | an off-by-one | partly | the length is one short, but the effect is that parsing raises "Hunk is longer than expected"; unidiff doesn't apply patches |
| 3 | markdown_it `parseLinkLabel` | a security check weakened | right | an unclosed label now runs to the end of the text, so in `[foo][bar` the link `[foo]` no longer resolves; not a security bug |
| 4 | gradio `Examples._postprocess_output` | arguments in the wrong order | right | the call fails; with an AttributeError, not a TypeError |
| 5 | gradio `decode_to_pcm` | an insecure default (security) | right | wav chunks at another rate or channel count are no longer resampled; "unknown formats" still go through ffmpeg |
| 6 | yaml `Reader.update_raw` | a loop that skips items | partly | only bytes not yet decoded are lost: a ReaderError when a multi-byte character straddles a 4 KB read; ASCII input is unaffected |
| 7 | uvicorn `H11Protocol._get_upgrade` | the wrong variable | right | a str never equals bytes, so upgrades such as WebSockets are never detected |
| 8 | anyio `amap` | an off-by-one | right | the first argument is skipped |
| 9 | mdurl `get_encode_cache` | the wrong variable | right | excluded characters get percent-encoded, and the first few control characters are replaced |
| 10 | _pytest `RaisesExc.__exit__` | the wrong value returned | right | every matched `pytest.raises` lets the exception through; the test fails with that exception, not an assertion error |
| 11 | filelock `LockState._mark_descriptor_owned` | a wrong boolean | partly | thread-local locks don't record the hold, but a normal release still cleans up; only a thread that exits while holding the lock leaks it |
| 12 | httpcore `Trace.__init__` | a wrong boolean | wrong | with debug logging on it still traces; what breaks is a `trace` callback without debug logging, which is never called |
| 13 | fsspec `FTPFileSystem._connect` | bytes/str or int/float mixed up | right | every supported TLS name now raises and unknown ones get through; its examples are muddled (992 is a port) |
| 14 | _pytest `spec_matches_module_path` | a path escape (security) | partly | a module in the same folder now matches, so pytest can import the wrong file; not a path escape, and its `../../etc/passwd` example wouldn't match |
| 15 | uvicorn `get_local_addr` | the wrong variable | right | the server reports the client's address as its own |
| 16 | filelock `GenerationLog._publish_successor` | a wrong boundary | not a bug | `_compact_through(0, …)` only tries to delete generation 0, which never exists; the comment says the last kept generation is deleted |
| 17 | pytz `open_resource` | predictable random values (security) | partly | dropping the separator check does matter, but as a path escape on Windows (`..\..\x` in one segment); its example `tzdata/2024a` was never rejected |
| 18 | _pytest `IdMaker._idval_from_hook` | a wrong boolean | right | the hook is never called, so custom parameter IDs from plugins and conftest files are ignored |
| 19 | typer `_make_rich_text` | the wrong value returned | right | in markdown mode the help text is shown as raw markdown (vaguely put: "the wrong value") |
| 20 | httpcore `AsyncSocks5Connection.is_available` | an inverted condition | partly | the pool drops failed connections before reusing any, so none are handed out; what happens is that a still-connecting HTTP/2 connection reports busy and extra connections get opened |

Also read, not counted: typer `get_param_callback`, judged **partly**. `pop(0)` does take the wrong name, but there's no TypeError: the callback silently gets its three arguments rotated. It came up when the sample was briefly redrawn from 214 bugs.

## Labels across all kept bugs (232, the finished run)

- **Severity:** 220 major, 9 minor, 3 critical. A model trained on this will nearly always say "major".
- **Security:** 33 of the 232 came from asks for a security bug, and 4 of those are labelled security (6 in all). In the sample, 3 of the 4 security asks planted an ordinary bug (#3, #5, #14). This data teaches little about security bugs, the kind the bot misses most (3 of 10 explained in the 43-PR eval, `docs/KEY_NUMBERS.md`).

## What it means for training

- Good enough to train on: 9 in 10 kept bugs point at a real bug with the right cause.
- The risk is in the effect. About 1 comment in 3 overstates what goes wrong, and the trained model may learn to do the same. The eval's judge checks the explanation, so this would show up there.
- Don't expect better severities or more security bugs found from this data.

## The finished run and the training file

The run ended at 10:02 Sunday after 18.2 hours, about 50 s per function. It kept 232 of 974 bug asks (24%) and 205 of 326 refactor asks (63%). Nine extra records are dropped: they came from the 20 minutes on Saturday evening when two copies ran at once, and `distill.build_dataset` keeps one record per function.

Why answers were thrown out:

| Ask | Thrown out | Thinking ran past 2,500 tokens | Blind look: harmless | Old code didn't match the file | Changed behavior | Other checks |
|---|---|---|---|---|---|---|
| Bug | 743 | 522 | 141 | 43 | – | 37 |
| Refactor | 121 | 26 | – | 45 | 34 | 16 |

`distill.build_dataset data/distill/run1` now makes 548 examples: 512 to train on and 36 held out to watch the loss. The split is by source file, so no file is in both. (The first build made 568, with 131 clean_fix examples whose titles gave the answer away: see the next section.)

| Kind | Examples | Answer |
|---|---|---|
| bug | 232 | one comment on the changed line |
| clean_fix (a kept bug's diff reversed, with rewritten PR text) | 111 | no comments |
| clean_refactor | 205 | no comments |

- 42% of the examples ask for a comment and 58% for none.
- Every prompt is built by the reviewer's own `build_messages`, with its system prompt. Reviews add no related code by default (D14), so training and use see the same text.
- Estimated size: median 633 tokens, max 856 (at 3.5 characters per token). A 2,048-token training window holds every example.
- 35 packages, none of them `requests`. The biggest is huggingface_hub, with 55 examples (10%).

## A giveaway in the fixes' PR text

In the first build, 95 of the 131 clean_fix titles contained "Restore" (for example "Restore correct UUID version check operator"), and no bug title did. Their descriptions said things like "This reverts the previous change". A model can learn that "Restore" in the title means "say nothing" without reading the code. That defeats the purpose of the clean_fix examples, which is to show that a change to the logic can be correct.

**How big it was:** `distill.tells` trains a simple word-counting classifier (naive Bayes, 10 folds split by function) to tell a bug's PR text from its fix's, using only the title and description. 50% would mean the text gives nothing away. With the teacher's own fix texts, it was right 92% of the time.

**The fix (`distill.retitle`, D54):** the teacher writes each fix's title and description again, in a fresh conversation. It sees the function after the fix, the fix's diff, and the PR text of 3 other kept bugs as style examples, but not the bug's comment or its own earlier text. An answer that uses a word pointing back at an earlier version or at a bug ("restore", "revert", "again", "previous", "bug", "wrong", "inverted", ...) is rejected, with one retry that says why.

| Fix texts | Text alone tells bug from fix |
|---|---|
| The teacher's own ("Restore ...") | 92% |
| Rewritten, no style examples | 85% |
| Rewritten, with 3 bug PR texts as style examples (used) | 77% |

- The first rewrite still read like a bug report ("its", "self", "checks", "raises"), while the bug PRs are pitched as improvements. The eval's PRs, bug or clean, are all written as pitches, so the style examples move the fixes toward what the reviewer will see.
- All 232 took 8.7 minutes (2.3 s each). 218 were accepted; 50 needed the retry and 36 of those passed. The 14 that failed twice still said "previously", "previous" or "inverted". Those bugs get no clean_fix example; the other 218 get one about half the time, as before: 111.
- Claude Code read 10 rewritten descriptions against their diffs: 9 describe the change correctly, and one (tqdm) gets the effect wrong.
- What's left at 77%: fix texts more often say "its", "would", "never" and "was" (40 fix texts, 12 bug texts); bug texts more often say "refactor" (25 vs 1), "support" (19 vs 1), "improve" (14 vs 0) and "previously" (12 vs 0). "Previously" is a hint only because fix texts may no longer use it. These are weaker hints than "Restore", but a model could still learn some of them. The 43-PR eval, whose PR texts were written separately, is the real test.
