# Decision log

Every design decision gets a row. Rows for later phases (teacher model, student model, fine-tuning setup, grammar runtime, eval-set makeup) are added when we reach them, so they rest on what we've measured by then.

| # | Decision | What we chose | Alternatives | Why this one | Tradeoff |
|---|---|---|---|---|---|
| D1 | Overall shape | Chatbot + always-on watcher sharing one review engine | Pipeline only; GitHub Actions bot | The grade needs a chatbot; away mode needs a background process | Two programs to run |
| D2 | Build language | Python 3.12 (virtual environment) | Python 3.14; TypeScript; Java | LLM, RAG and fine-tuning tools are Python-first; some libraries don't support 3.14 yet | Teammates must use 3.12 |
| D3 | Model runtime | Ollama, updated to 0.40.19 | llama.cpp server; LM Studio; vLLM (Linux only) | Used in the course; schemas, tool calling and a thinking switch built in | No hand-written GBNF (docs: JSON schema only) |
| D4 | Chat + review model | Winner of the Phase 0 bake-off; baseline `qwen3:8b`; challengers `bonsai-2:9b`, `mimo-v2.6:9b-q4_K_M`, `qwen3.5:4b` | `qwen2.5-coder:7b`; models over 9B | The library changed since the assistant's training data, so we measure; one model for both chat and review avoids reloading | ~1 h and ~15 GB of temporary downloads |
| D5 | Review format | JSON schema per file; `line` limited to lines GitHub accepts | Free-form JSON + retries; plain JSON mode | Always valid; GitHub never rejects a comment's line | Guarantees the format, not that the review is right |
| D6 | Fixes | Suggestions while away; commits only after a "yes" in chat | Bot pushes fixes on its own | Small models write wrong fixes; unattended pushes are risky | One extra step for the developer |
| D7 | Noticing new PRs | Check GitHub every 60 s with ETags | Webhooks + a tunnel; GitHub Actions runner on the laptop | Nothing on the laptop is exposed; catches up after sleep | Up to 60 s delay |
| D8 | GitHub access | Direct REST calls (httpx) + a token for one repo | PyGithub; gh CLI; GitHub App | We see every request; the token can only touch one repo | Comments appear under the owner's name (a GitHub App bot is a later upgrade) |
| D9 | Demo + eval repo | Public copy of `psf/requests` + PRs with planted bugs | Real PRs on other people's repos; a toy repo | Known answers → precision and recall; big enough for RAG; famous; no spamming other people's repos | Planted bugs are easier than real ones (say so in the report) |
| D10 | Code reviewed | Python | JS/TS; Java | Built-in `ast` for chunking; matches the demo repo | Results say nothing about other languages |
| D11 | Storage | One SQLite file (log, reviews, chunks, vectors) | JSON files; Postgres | No setup; easy to inspect; full-text search (FTS5) confirmed on Python 3.12.4 / SQLite 3.45.3 | One writer at a time (fine here) |
| D12 | Embedding model | `qwen3-embedding:0.6b` in Ollama | `embeddinggemma`; `nomic-embed-text`; `bge-m3` | Small; good at code search; runs in the same program | ~0.6 GB of VRAM next to the main model |
| D13 | Vector search | numpy, comparing against every chunk | Chroma; LanceDB; Qdrant; FAISS | Thousands of chunks → milliseconds; retrieval stays visible | Switch to LanceDB if the repo gets huge |
| D14 | Retrieval | Definition lookup + embeddings + keywords, merged with RRF | Embeddings only | Reviews need the code the diff calls | More moving parts; measured on vs off |
| D15 | Chunking | Functions and classes via `ast`; blocks of lines elsewhere | Fixed-size blocks; tree-sitter | Whole units, plus a free "where is X defined" table | Smart chunking only for Python |
| D16 | Chat UI | Gradio | Streamlit; terminal; replies inside PRs | Fast to build; shows tool calls as steps (good screenshots) | Local web page only |
| D17 | Tool use | Ollama's built-in tool calling | A schema-based router | Standard; least code | Small models sometimes pick the wrong tool (we log it; the router is the fallback) |
| D18 | Thinking pass | Same model with thinking on, only for security-related files | A separate reasoning model | No extra VRAM; clean on/off comparison | Tens of seconds more per file |
| D19 | Scoring | Match = same file, within ±3 lines; precision, recall, seconds per PR, tokens per second | Another LLM as judge; human rating | Objective and repeatable | ±3 lines is a judgment call |
| D20 | Talking to Ollama | Raw HTTP API with httpx (no SDK) | `ollama` Python package; OpenAI-compatible endpoint + `openai` SDK | We see exactly what's sent (schema, think, options) and every timing field; one HTTP library for Ollama and GitHub | A few more lines than an SDK |
| D21 | Bake-off test set | 4 hand-written diffs in requests' style: 3 planted bugs (security, off-by-one, shared-dict mutation) + 1 clean refactor | Real PRs; a bigger set | Known answers; a few minutes per model | Tiny: picks a sensible model, can't rank close ones |
| D22 | Review unit | One model call per changed file; hunks grouped so each call fits the context window | One call per hunk; the whole PR in one call | Keeps a file's hunks together; a whole PR can overflow an 8K window; single hunks lose context | Bugs that span files need RAG (Phase 3) |
| D23 | Fixes in Phase 1 | Shown as a plain "Possible fix" code block | GitHub suggested changes (one click) | A suggestion that doesn't exactly replace the commented lines would corrupt code in one click | The author copies the fix by hand until Phase 3 adds checks |
| D24 | Posting | `review` only prints; `--post` posts | Post by default | Safe to experiment; nothing public by accident | One extra flag |
| D25 | Planting bugs | Exact snippet replacements in real requests code (`eval/planted_bugs.json`); answer key in `eval/answer_key.json` | Hand-made toy files | Real code and real context; exact bug line known; the script checks each snippet appears exactly once | Only as realistic as the bugs we choose |
| D26 | Files reviewed | Python files only; other files listed as "not reviewed" in the summary | Every file | The prompt and demo repo are Python | Docs and config changes go unreviewed |
| D27 | Style comments | Dropped by the code, like nitpicks, unless `--keep-nits` | Trust the prompt's "ignore style" | In the bake-off both models broke that rule on the clean diff, with the same wrong claim; labels from the schema let code enforce the rule | A real style problem goes unreported |
