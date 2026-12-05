"""Draw one distillation training example as a picture for the slides and the report.

    .venv\\Scripts\\python scripts\\distill_example_figure.py data\\distill\\run1 "httpcore/_synchronization.py::AsyncEvent.wait"

Shows exactly what the fine-tuned model is trained on: the reviewer's own prompt for a PR with a
planted bug, the answer it should give, and the same change backwards (a correct fix, whose right
review is empty). Writes docs/screenshots/examples/distill_training_example.png (needs Playwright).
"""
from __future__ import annotations

import html
import json
import random
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from distill.build_dataset import examples_from  # noqa: E402
from distill.plant import TEACHER, read_jsonl  # noqa: E402

OUT = ROOT / "docs" / "screenshots" / "examples" / "distill_training_example.png"

CSS = """
* { box-sizing: border-box; margin: 0 }
body { width: 1600px; padding: 44px 56px 48px; background: #F6F4EF; color: #16202C; font-family: 'Segoe UI', Arial, sans-serif }
.eyebrow { font-size: 17px; font-weight: 700; letter-spacing: 2px; color: #A84C17 }
h1 { font-size: 38px; font-weight: 700; margin: 8px 0 26px; line-height: 1.15 }
.grid { display: grid; grid-template-columns: 900px 1fr; gap: 28px; align-items: start }
.label { font-size: 15px; font-weight: 700; letter-spacing: 1.5px; color: #A84C17; margin-bottom: 10px }
pre { background: #16202C; color: #E9EDF1; font: 15px/1.5 Consolas, 'Courier New', monospace; padding: 18px 22px;
      border-radius: 12px; white-space: pre-wrap; word-break: break-word }
pre .title { font-weight: 700; color: #FFFFFF }
pre .del { background: #5B2B2B; display: inline-block; width: 100% }
pre .add { background: #1E4A31; display: inline-block; width: 100% }
pre .key { color: #F0A76A }
pre .dim { color: #8FA0B2 }
.card { background: #FBFAF7; border: 2px solid #D3CCBD; border-radius: 12px; padding: 14px 18px; font-size: 17px; line-height: 1.4; color: #4A5563 }
.card b { color: #16202C }
.card code { font: 15px Consolas, monospace; color: #16202C }
.steps { display: grid; grid-template-columns: repeat(3, 1fr); gap: 20px; margin-top: 26px }
.steps .n { font-size: 15px; font-weight: 700; letter-spacing: 1.5px; color: #A84C17; margin-bottom: 4px }
.foot { margin-top: 16px; font-size: 14px; color: #4A5563 }
"""


def prompt_html(text: str) -> str:
    lines = []
    for i, line in enumerate(text.splitlines()):
        safe = html.escape(line) or " "
        marker = line[6:9] if len(line) > 8 else ""  # "  143 + |": number, then +, - or a space, then "|"
        if i == 0:
            lines.append(f"<span class='title'>{safe}</span>")
        elif marker == "- |":
            lines.append(f"<span class='del'>{safe}</span>")
        elif marker == "+ |":
            lines.append(f"<span class='add'>{safe}</span>")
        elif line.startswith(("Diff (", "File:", "Description:")):
            lines.append(f"<span class='dim'>{safe}</span>")
        else:
            lines.append(safe)
    return "\n".join(lines)


def answer_html(answer: dict) -> str:
    text = json.dumps(answer, indent=2, ensure_ascii=False)
    out = []
    for line in text.splitlines():
        safe = html.escape(line)
        if '": ' in line:
            key, rest = safe.split(": ", 1)
            safe = f"<span class='key'>{key}</span>: {rest}"
        out.append(safe)
    return "\n".join(out)


def main(run_dir: str, example_id: str) -> None:
    rows = read_jsonl(ROOT / run_dir / "raw.jsonl")
    rec = next(r for r in rows if r["id"] == example_id)
    examples = examples_from(rec, random.Random(7))
    bug = next(e for e in examples if e["meta"]["kind"] == "bug")
    fix = next((e for e in examples if e["meta"]["kind"] == "clean_fix"), None)
    check = rec.get("check") or {}
    package = rec["package"]
    page = f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<p class="eyebrow">DISTILLATION · ONE TRAINING EXAMPLE</p>
<h1>A planted bug, and the review the 4B model should learn to write</h1>
<div class="grid">
  <div>
    <p class="label">WHAT THE MODEL IS SHOWN: ITS USUAL REVIEW PROMPT</p>
    <pre>{prompt_html(bug["messages"][1]["content"])}</pre>
  </div>
  <div>
    <p class="label">THE ANSWER IT LEARNS</p>
    <pre>{answer_html(json.loads(bug["messages"][2]["content"]))}</pre>
    {"<div class='card' style='margin-top:18px'><b>The same change backwards</b> (titled “" + html.escape(fix["messages"][1]["content"].splitlines()[0].split(": ", 1)[1]) + "”) is a correct fix: its answer is <code>{&quot;comments&quot;: []}</code>, so the model also learns to stay quiet.</div>" if fix else ""}
  </div>
</div>
<div class="steps">
  <div class="card"><p class="n">1 · PLANTED</p>The teacher, <b>{html.escape(TEACHER.split(':')[0])}</b> (9B), adds one realistic bug to a function from <b>{html.escape(package)}</b>, an installed package, never the eval repo, and writes a PR title and description that don't give it away.</div>
  <div class="card"><p class="n">2 · CHECKED BY CODE</p>The edit must parse, really change the code, use only names the file already has, and sit on the line the comment is about. Harmless edits are proven harmless by comparing syntax trees.</div>
  <div class="card"><p class="n">3 · A SECOND, BLIND LOOK</p>Shown the edit without its comment, the teacher must name an input where old and new code differ{(": <b>" + html.escape(check["input"]) + "</b>") if check.get("input") else ""}. Edits it finds harmless are dropped.</div>
</div>
<p class="foot">From the training-data run of Sat Dec 5 ({html.escape(run_dir)}). The model is also given the reviewer's usual rules (the system prompt), exactly as when it reviews a real PR.</p>
</body></html>"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        tab = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
        tab.set_content(page)
        tab.screenshot(path=str(OUT), full_page=True)
        browser.close()
    print(f"saved {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
