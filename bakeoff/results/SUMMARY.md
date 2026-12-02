# Model bake-off summary (Tue Dec 1, 2026)

Laptop: RTX 4060 Laptop GPU (8 GB), 16 GB RAM. Ollama 0.40.19, context window 8192 tokens, temperature 0.
Each model reviewed the same 4 small diffs: 3 with one planted bug (security: credentials sent to another host on redirect; bug: off-by-one; bug: shared dict mutated) and 1 clean refactor. Details: `bakeoff-2026-12-01_*.md` in this folder.

| Model | Download | Bug lines hit (±3 lines) | Right explanation (my reading) | False alarm on the clean diff | Speed | GPU memory (share of model in VRAM) | Security bug with thinking on |
|---|---|---|---|---|---|---|---|
| `qwen3.5:4b` | 3.3 GB | 3/3 | 2/3 | 1: "docstring should go before the function" (wrong) | 64 tokens/s | 4.0 GB (100%) | explained correctly, labeled security, 11 s |
| `qwen3:8b` | 5.2 GB | 3/3 | 1/3, plus 1 vague | 1: same docstring claim | 45 tokens/s | 6.0 GB (100%) | partly right, 34 s |
| `bonsai-2:9b` (ternary) | 3.2 GB | 3/3 | 2/3 | 1: harmless shallow copy labeled "security" | 65 tokens/s | 3.7 GB (100%) | explained correctly, 10 s |
| `mimo-v2.6:9b-q4_K_M` | 6.6 GB | 2/3 (its correct off-by-one comment sat on the `def` line) | 2½/3, the most precise wording | 1: a "lost docstring" that never existed | 36 tokens/s | 6.3 GB (88%, rest on CPU) | explained correctly, labeled security, 14 s |

All 4: valid JSON every time, never cited a line outside the diff, and thinking + JSON schema worked together.

**Choice:** `qwen3.5:4b` for reviews and chat (DECISIONS.md D4). It ties on bug lines, is among the fastest, fits fully in VRAM with room left for retrieved code (Phase 3), and gave the quickest, most accurate chat answers.

**Caveats:** 4 diffs can't separate close models; "my reading" is one person's judgment; line matching both overstates (right line, wrong reason) and understates (right reason, line 6 away) quality. The Phase 4 eval set grades the explanation too.
