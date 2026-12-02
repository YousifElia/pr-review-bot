"""Phase 3 experiment: does related code (RAG) make the reviewer better?

Reviews every planted-bug PR in eval/answer_key.json under several settings, then writes
bakeoff/results/rag-<date_time>.md with a summary table and every comment.

    .venv\\Scripts\\python bakeoff\\rag_experiment.py            (default model from .env)
    .venv\\Scripts\\python bakeoff\\rag_experiment.py --model qwen3:8b

Automatic columns: did a comment land within ±3 lines of the bug, was it rated critical or major,
and does its category match the answer key. Whether the explanation is right still needs a human:
read the comments at the bottom of the report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from prbot.config import INDEX_PATH, load_settings  # noqa: E402
from prbot.github import GitHub  # noqa: E402
from prbot.llm import Ollama  # noqa: E402
from prbot.rag import CodeIndex, OllamaEmbedder, Retriever  # noqa: E402
from prbot.review import review_pull  # noqa: E402

LINE_WINDOW = 3
CONFIGS = [
    # (label, retriever mode, context budget in tokens, thinking)
    ("no related code", None, 0, False),
    ("full related code, 2000 tokens", "full", 2000, False),
    ("focused related code, 800 tokens", "focused", 800, False),
    ("no related code + thinking", None, 0, True),
    ("focused related code + thinking", "focused", 800, True),
]


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", help="Ollama model (default: REVIEW_MODEL in .env)")
    args = parser.parse_args()

    s = load_settings(require_github=False)
    model = args.model or s.model
    gh = GitHub(s.github_repo, s.github_token)
    llm = Ollama(s.ollama_url, model, s.num_ctx)
    index = CodeIndex(INDEX_PATH, OllamaEmbedder(s.ollama_url, s.embed_model))
    if index.count() == 0:
        sys.exit("No code index yet. Run: python -m prbot index")
    key = json.loads((ROOT / "eval" / "answer_key.json").read_text(encoding="utf-8"))
    bugs = [b for b in key if b.get("eval", True) and b["line"] is not None]  # planted bugs only

    summary, details = [], []
    for label, mode, budget, think in CONFIGS:
        retriever = Retriever(index, budget_tokens=budget, mode=mode) if mode else None
        hits = strong = category_ok = 0
        seconds = prompt_tokens = 0.0
        for bug in bugs:
            review = review_pull(gh, llm, bug["pr"], retriever=retriever, think=think)
            near = [c for c in review.comments
                    if c.file == bug["path"] and abs(c.line - bug["line"]) <= LINE_WINDOW]
            best = near[0] if near else None
            hits += bool(best)
            strong += bool(best and best.severity in ("critical", "major"))
            category_ok += bool(best and best.category == bug["category"])
            seconds += review.seconds
            prompt_tokens += sum(f.prompt_tokens for f in review.files)
            verdict = f"line {best.line} · {best.severity} · {best.category}: {best.comment}" if best else "missed"
            details.append(f"- **{label}**, PR #{bug['pr']} ({bug['id']}): {verdict}")
            print(f"{label:34} PR #{bug['pr']}: {verdict[:110]}", flush=True)
        n = len(bugs)
        summary.append(f"| {label} | {hits}/{n} | {strong}/{n} | {category_ok}/{n} | "
                       f"{seconds / n:.1f} | {prompt_tokens / n:.0f} |")

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    report = ROOT / "bakeoff" / "results" / f"rag-{stamp}.md"
    report.write_text("\n".join([
        f"# Does related code help? ({model}, {stamp})",
        "",
        f"{len(bugs)} planted-bug PRs from `eval/answer_key.json`; temperature 0; context window {s.num_ctx} tokens.",
        "",
        "| Setting | Bug line hit | Rated critical/major | Category matches | Seconds per PR | Prompt tokens per PR |",
        "|---|---|---|---|---|---|",
        *summary,
        "",
        "## Every comment on the planted line",
        "",
        *details,
        "",
    ]), encoding="utf-8")
    print(f"\nReport: {report}")


if __name__ == "__main__":
    main()
