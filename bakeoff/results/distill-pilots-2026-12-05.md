# Distillation pilots (Sat Dec 5, 2026)

What was tried before the full training-data run. Every pilot asked about the same 30 functions (seed 7, `--jobs 30`), with the teacher `mimo-v2.6:9b-q4_K_M` on the laptop's 8 GB GPU, on the charger. Raw records: `data/distill/pilot`, `pilot2`, `pilot3`, `pilot4` (not committed).

**Who judged:** the verdicts below are Claude Code's readings of each comment against the library's source code, not a person's, so treat the counts as estimates.

- **right:** the comment's main claim is true.
- **partly:** the cause is right, but the main effect is wrong or missing.
- **wrong:** the claim is false.
- **not a bug:** the edit doesn't make the code worse.

## The four pilots

| Pilot | Teacher setup | Accepted (bugs + harmless edits) | Time | Bug comments: right / partly / wrong / not a bug |
|---|---|---|---|---|
| 1 | No thinking, first prompt | 10/30 (8 + 2) | 3.8 min (8 s per function) | 2 / 3 / 3 (not split from "not a bug") |
| 2 | No thinking; the teacher first copies the lines it replaces (`old_code`); one retry with the reason | 19/30 (14 + 5) | 6.9 min (22 s per accepted) | 2 / ~3 / 4 / 5 |
| 3 | Thinking with no cap (first 6 functions), then capped at 4,096 tokens with cut-off answers rejected (next 12; stopped there) | 10/18 (6 + 4) | 24.9 min (149 s per accepted) | 2 / 2 / 1 / 1 |
| 4 | Thinking, told to think briefly, capped at 3,000 tokens; a cut-off answer was finished from its notes without thinking | 23/30 (19 + 4) | 35.1 min (92 s per accepted) | 5 / 4 / 3 / 7 |

What each step showed:

- **Pilot 1 → 2.** Copying the old lines first fixed the most common slip: "edits" that changed nothing, 7 of 20 rejections. Acceptance rose from 10 to 19 of 30. But accepted didn't mean right: 2 of 14 comments were right, and 5 of the 14 "bugs" weren't bugs. The retry rescued 1 of 12 rejected answers.
- **Pilot 3.** Thinking made the comments mostly right: of the first 4 bugs, 2 right and 2 partly. But it took 18–252 s per function. With a 4,096-token cap, 7 of 9 bug answers ran out at about 110 s each, all of it wasted. The 2 that finished quickly were both wrong.
- **Pilot 4.** Even with "think briefly" and a 3,000-token cap, 14 of 23 bug answers still ran out.
  - Answers finished from their notes: 12 of 14 passed the code checks, but they were mostly wrong: 1 right, 3 partly, 8 wrong or not a bug.
  - Answers that finished thinking in time: 4 right, 1 partly, 2 wrong, out of 7.

## Per-function verdicts (pilots 3 and 4)

| Function | Pilot | How it was answered | Verdict | Why |
|---|---|---|---|---|
| pygments `Formatter.__init__` | 3 | thinking, 49 s | right | the fallback to the detected encoding is dropped |
| yaml `Scanner.scan_line_break` | 3 | thinking, 252 s, 2nd try | right | a lone `\x85` (next line) is no longer a line break; the comment calls it a form feed |
| markupsafe `Markup.striptags` | 3 | thinking, 212 s | partly | rightly says the scan restarts inside the comment; the effect (comment text left in the output) is described as rescanning |
| starlette `StreamingResponse.__init__` | 3 | thinking, 18 s | partly | describes a subclass's default being lost; misses that every explicit `media_type` is now dropped |
| unidiff `Hunk.__str__` | 3 | thinking, capped, 12 s | wrong | `self.sections` doesn't exist (AttributeError); the comment describes dropped hunks. Now caught by code |
| markupsafe `EscapeFormatter.format_field` | 3 | thinking, capped, 31 s | not a bug | `getattr(..., None) is not None` instead of `hasattr` only differs for `__html_format__ = None`, which the new code handles better |
| pygments `Formatter.__init__` | 4 | 19 s | partly | flipping `full`'s default does change output, but for HTML/LaTeX (whole documents), not ANSI escapes |
| yaml `Scanner.scan_line_break` | 4 | 21 s | right | CRLF now counts as two line breaks |
| markupsafe `Markup.striptags` | 4 | 31 s | right | one character after each comment is dropped (its example is muddled) |
| starlette `StreamingResponse.__init__` | 4 | 84 s, from notes | not a bug | a `not` added and the branches swapped: same logic. Now caught by code |
| filelock `lock_path_occupant` | 4 | 25 s | right | `os.close(None)` raises when there's no descriptor (a leaked descriptor on the other path isn't mentioned) |
| unidiff `Hunk.__str__` | 4 | 81 s, from notes | partly | an empty section header now adds a trailing space, not a "' @@' token" |
| markupsafe `EscapeFormatter.format_field` | 4 | 119 s, 2nd try | not a bug | dropping `str()` around `escape()`, which already returns a `str` subclass; no TypeError |
| shellingham `_get_shell` | 4 | 158 s, 2nd try, from notes | not a bug | the edit avoids an IndexError the old code had; the comment describes the old crash as new |
| fsspec `MMapCache.__init__` | 4 | 84 s, from notes | right | `sorted()` turns the set into a list, which breaks `self.blocks.update` (the comment names other methods) |
| anyio `ConnectedUNIXDatagramSocket.send` | 4 | 83 s, from notes | not a bug | `sendall` on a non-blocking datagram socket behaves like `send` |
| typer `_interpret_color` | 4 | 82 s, from notes | not a bug | the color names are already lowercase, so `.lower()` only makes "RED" work too |
| uvicorn `ZttpProtocol.on_response_complete` | 4 | 84 s, from notes | not a bug | `on_response` is only called once `response_complete` is true, so the added test changes nothing |
| jinja2 `Parser.parse_import_context` | 4 | 83 s, from notes | wrong | there's no `with_globals`; `with_context` is never set. Now caught by code |
| uvicorn `subprocess_started` | 4 | 86 s, from notes | not a bug | the added cleanup runs in the child process, after the server stops |
| pydantic `ModelConfigData.__init__` | 4 | 85 s, from notes | partly | the flag is lost when both options are set, but in the mypy plugin: mypy stops flagging assignments, nothing becomes mutable |
| starlette `FileResponse._parse_ranges` | 4 | 20 s | right | inclusive byte ranges lose their last byte |
| huggingface_hub `_adjust_range_header` | 4 | 89 s, from notes | wrong | multi-range headers are rejected earlier by the comma check; the real effect is that trailing junk is accepted |
| h11 `_body_framing` | 4 | 51 s | wrong | h11 has no `LOGGER`: a NameError, not a credential leak. Now caught by code |
| jinja2 `CondExpr.as_const` | 4 | 92 s, from notes | partly | truthy non-`True` tests fall through, but `Impossible` means "evaluate when rendering", not a crash; with an else branch the expression folds to the wrong value |

Two code checks were added after reading these: an edit may not use a name the file never mentions, and a negated test with swapped `if`/`else` branches counts as no change. They reject 4 of the 25 (all wrong or not a bug).

## A second look by the teacher

The 25 accepted bugs above (7 right, 6 partly, 4 wrong, 8 not a bug) were shown again to the same teacher in a fresh conversation. It got the diff, the function, and other lines of the file that use the same names. It was asked for an input where the old and new code differ, and whether the edit is harmful.

| Second look | Time per bug | Kept: right / partly / wrong / not a bug (of 25) | Notes |
|---|---|---|---|
| Thinking, shown the comment, 3,000-token cap | 51 s | 3 / 1 / 0 / 1 | ran out of budget on 13 of 25; agreed with Claude Code on 10 of the 12 it finished |
| No thinking, shown the comment | 6 s | 6 / 2 / 4 / 3 | tends to believe the comment |
| No thinking, without the comment ("blind") | 5 s | 4 / 3 / 3 / 1 | rejected 7 of the 8 harmless edits, including all 7 that the code checks miss |

After the code checks (21 left), the blind look keeps 4 right, 3 partly, 1 wrong and none that aren't bugs (8 of 21). Without it, the 21 hold 7 right, 6 partly, 1 wrong and 7 not bugs. The cost: it also drops 3 of the 7 right ones.

## What the full run uses (`data/distill/run1`, started Sat 15:51)

- **Thinking:** capped at 2,500 tokens. Every bug answer judged right in pilot 4 used under about 1,900.
- **Cut-off answers:** skipped, not finished from their notes.
- **Checks:** the code checks, then the blind second look.

Expected from pilot 4's numbers: about 1 kept bug per 5–6 bug functions, roughly 6 minutes of GPU time per kept bug. A sample of the run's bugs gets judged the same way before training.
