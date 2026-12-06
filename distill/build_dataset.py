"""Turn the teacher's accepted answers into chat examples in the reviewer's exact prompt format.

    .venv\\Scripts\\python -m distill.build_dataset data\\distill\\run1

Each accepted answer gives up to three kinds of example:
  bug            the diff that adds the bug; the answer is one comment on the changed line
  clean_fix      the same change backwards (it fixes the bug); the answer is {"comments": []}
  clean_refactor a harmless edit (comment, docstring, a local renamed); the answer is {"comments": []}
The clean ones teach the model to stay quiet on correct changes: a bug-fix diff has real logic
changes, so "something changed" can't be what triggers a comment. A clean_fix takes its title and
description from the folder's fix_texts.jsonl (distill.retitle) when there is one, since the
teacher's own fix_title says what it is ("Restore ..."); a bug without an accepted rewrite then
gets no clean_fix.

Writes train.jsonl and val.jsonl (one {"messages": [system, user, assistant], "meta": {...}} per
line: the chat format Unsloth/TRL's SFT trainers read) and preview.md (examples to read).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from distill.plant import read_jsonl  # noqa: E402
from distill.retitle import load_fix_texts  # noqa: E402
from prbot.diff import parse_diff  # noqa: E402
from prbot.review import CHARS_PER_TOKEN, FileReview, build_messages  # noqa: E402

CLEAN_FIX_SHARE = 0.5  # share of bugs whose reverse diff also becomes a clean example
NO_DESCRIPTION_SHARE = 0.15  # pull requests without a description, as on GitHub
VAL_SHARE = 5  # percent of source files held out to watch the training loss


def _example(diff: str, title: str, body: str | None, comments: list[dict], kind: str, rec: dict,
             rng: random.Random) -> dict:
    fd = parse_diff(diff)[0]
    pr = {"number": rng.randint(12, 3000), "title": title,
          "body": None if rng.random() < NO_DESCRIPTION_SHARE else body}
    messages = build_messages(pr, fd)  # the reviewer's own prompt code: training and use see the same text
    target = {"comments": [{"file": fd.path, **c} for c in comments]}
    FileReview.model_validate(target)
    for c in target["comments"]:
        if c["line"] not in fd.commentable_lines:  # the review schema would never allow it
            raise ValueError(f"{rec['id']}: line {c['line']} isn't in the diff")
    messages.append({"role": "assistant", "content": json.dumps(target, ensure_ascii=False)})
    return {"messages": messages,
            "meta": {"kind": kind, "id": rec["id"], "package": rec["package"], "rel_path": rec["rel_path"],
                     "category": comments[0]["category"] if comments else None}}


def examples_from(rec: dict, rng: random.Random, fix_texts: dict[str, dict] | None = None) -> list[dict]:
    """fix_texts: the run's rewritten fix texts by id (distill.retitle), or None to use the record's own."""
    if rec["kind"] == "refactor":
        return [_example(rec["diff"], rec["title"], rec["description"], [], "clean_refactor", rec, rng)]
    comment = {"line": rec["comment_line"], "comment": rec["comment"], "category": rec["category"],
               "severity": rec["severity"]}
    if rec.get("suggestion"):
        comment["suggestion"] = rec["suggestion"]
    out = [_example(rec["diff"], rec["title"], rec["description"], [comment], "bug", rec, rng)]
    if rng.random() < CLEAN_FIX_SHARE:
        if fix_texts is None:
            title, body = rec["fix_title"], rec["fix_description"]
        elif rec["id"] in fix_texts:
            title, body = fix_texts[rec["id"]]["title"], fix_texts[rec["id"]]["description"]
        else:
            return out
        out.append(_example(rec["reverse_diff"], title, body, [], "clean_fix", rec, rng))
    return out


def is_val(rel_path: str) -> bool:
    """Held out by source file, so a bug and its fix (or two functions of one file) stay together."""
    return int(hashlib.sha1(rel_path.encode()).hexdigest(), 16) % 100 < VAL_SHARE


def tokens(example: dict) -> int:
    return int(sum(len(m["content"]) for m in example["messages"]) / CHARS_PER_TOKEN)


def preview(examples: list[dict], n: int) -> str:
    out = ["# Training examples (a sample)", "",
           "Each example is what the reviewer sees (its user message; the system prompt is `prbot.review.SYSTEM_PROMPT`) "
           "and the answer it's trained to give.", ""]
    for ex in examples[:n]:
        meta = ex["meta"]
        out += [f"## {meta['kind']}: `{meta['id']}`", "", "```text", ex["messages"][1]["content"].rstrip(), "```", "",
                "Answer:", "", "```json", json.dumps(json.loads(ex["messages"][2]["content"]), indent=2, ensure_ascii=False),
                "```", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folders", nargs="+", help="folders with raw.jsonl from distill.plant")
    ap.add_argument("--out", help="where to write (default: the first folder)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--preview", type=int, default=12, help="examples in preview.md")
    args = ap.parse_args(argv)

    records, seen, texts_for = [], set(), {}
    for folder in args.folders:
        fix_texts = load_fix_texts(Path(folder))
        for rec in read_jsonl(Path(folder) / "raw.jsonl"):
            if rec["id"] not in seen:  # a function tried in two runs counts once
                seen.add(rec["id"])
                records.append(rec)
                texts_for[rec["id"]] = fix_texts
    rng = random.Random(args.seed)
    train, val = [], []
    for rec in sorted(records, key=lambda r: r["id"]):
        for ex in examples_from(rec, rng, texts_for[rec["id"]]):
            (val if is_val(rec["rel_path"]) else train).append(ex)
    rng.shuffle(train)
    rng.shuffle(val)

    out = Path(args.out or args.folders[0])
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train.jsonl", train), ("val.jsonl", val)):
        with open(out / name, "w", encoding="utf-8") as f:
            for ex in rows:
                f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    sample = sorted(train, key=lambda e: e["meta"]["kind"])  # every kind appears in the preview
    picked = [e for kind in ("bug", "clean_fix", "clean_refactor")
              for e in [x for x in sample if x["meta"]["kind"] == kind][:max(1, args.preview // 3)]]
    (out / "preview.md").write_text(preview(picked, args.preview), encoding="utf-8")

    sizes = sorted(tokens(e) for e in train + val)
    print(f"{len(records)} accepted answers -> {len(train)} training and {len(val)} validation examples in {out}")
    for kind, n in Counter(e["meta"]["kind"] for e in train + val).most_common():
        print(f"  {kind:15} {n}")
    cats = Counter(e["meta"]["category"] for e in train + val if e["meta"]["kind"] == "bug")
    print(f"  bugs by category: {dict(cats)}")
    bugs = [r for r in records if r["kind"] == "bug"]
    rewritten = [r for r in bugs if texts_for[r["id"]] is not None]
    if rewritten:
        missing = sum(r["id"] not in texts_for[r["id"]] for r in rewritten)
        print(f"  clean_fix texts rewritten by distill.retitle; {missing} of {len(rewritten)} bugs have no accepted "
              f"rewrite, so no clean_fix")
    if sizes:
        print(f"  tokens per example (estimated): median {sizes[len(sizes) // 2]}, max {sizes[-1]}")


if __name__ == "__main__":
    main()
