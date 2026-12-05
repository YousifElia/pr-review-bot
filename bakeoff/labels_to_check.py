"""Pick judged comments from an eval run for a person to label, then merge their labels back.

The judge's agreement numbers are only as good as the labels they're checked against, and the
first labels were written by Claude Code while building, not by a person (D46). This writes a
checklist of comments the judge graded, with its verdicts left out so they can't sway the person
labelling. Comments that only have a builder's label come first, so a person checks those too.
--merge adds the filled-in labels to eval/judge_labels.json under the person's name and reports
how often the judge (and the builder's labels) agreed with them.

    .venv\\Scripts\\python bakeoff\\labels_to_check.py bakeoff\\results\\eval-<stamp>.jsonl   writes eval\\labels_to_check.md
    .venv\\Scripts\\python bakeoff\\labels_to_check.py --merge eval\\labels_to_check.md --by "Your name"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bakeoff.eval_run import LABELS, judge_agreement, label_matches  # noqa: E402

CHECKLIST = ROOT / "eval" / "labels_to_check.md"
VERDICTS = ("correct", "partial", "wrong")
UNCHECKED = "not yet checked by a person"  # in the "by" field of labels the builder wrote
HEADING = re.compile(r"^## (\d+)\. PR #\d+: (\S+) \(key ([0-9a-f]{8})\)\s*$")

INSTRUCTIONS = """\
Each item is a review comment the bot made near a planted bug. Read what the bug is, then the
comment, and write one word after `label:`

- **correct**: the comment describes the same faulty behavior, in the same direction, and the same harm (or an equivalent one)
- **partial**: the same faulty behavior, but the harm is missing or different
- **wrong**: a different problem, or the opposite of what happens (for example "strips the header" when the header is kept)

The judge model's verdicts are left out on purpose, so they can't sway you. `note:` is optional;
leave `label:` empty to skip an item. When you're done, run:

```powershell
.venv\\Scripts\\python bakeoff\\labels_to_check.py --merge eval\\labels_to_check.md --by "Your name"
```
"""


def comment_key(bug_id: str, comment: str) -> str:
    return hashlib.sha1(f"{bug_id}\n{comment}".encode("utf-8")).hexdigest()[:8]


def read_rows(jsonl: Path) -> list[dict]:
    return [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines() if line]


def judged(rows: list[dict]) -> dict[str, dict]:
    """Each distinct comment the judge graded (settings often repeat each other word for word),
    with the verdict it got most often."""
    found: dict[str, dict] = {}
    for r in rows:
        verdict = r.get("judge", {}).get("verdict")
        if verdict not in VERDICTS:  # no comment near the bug, or the judge gave no answer
            continue
        key = comment_key(r["id"], r["hit"]["comment"])
        entry = found.setdefault(key, {"key": key, "id": r["id"], "pr": r["pr"], "hit": r["hit"], "votes": Counter()})
        entry["votes"][verdict] += 1
    for entry in found.values():
        entry["verdict"] = entry["votes"].most_common(1)[0][0]
    return found


def labels_for(comment: dict, labels: list[dict]) -> list[dict]:
    return [label for label in labels if label_matches(label, comment["id"], comment["hit"]["comment"])]


def take_turns(comments: list[dict], count: int, rng: random.Random) -> list[dict]:
    """Up to `count` comments, taking turns between the judge's verdicts, so the rarer verdicts
    get checked too instead of mostly the common one."""
    groups = [[c for c in comments if c["verdict"] == v] for v in VERDICTS]
    for group in groups:
        rng.shuffle(group)
    picked: list[dict] = []
    while len(picked) < count and any(groups):
        for group in groups:
            if group and len(picked) < count:
                picked.append(group.pop())
    return picked


def parse_items(text: str) -> list[dict]:
    items: list[dict] = []
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            items.append({"n": int(heading.group(1)), "id": heading.group(2), "key": heading.group(3),
                          "label": "", "note": ""})
        elif items and line.startswith("label:"):
            items[-1]["label"] = line[len("label:"):].strip().strip("*").lower()
        elif items and line.startswith("note:"):
            items[-1]["note"] = line[len("note:"):].strip()
    return items


def make_checklist(source: Path, out: Path = CHECKLIST, count: int = 30, seed: int = 0,
                   labels_path: Path = LABELS) -> str:
    if out.exists() and any(item["label"] for item in parse_items(out.read_text(encoding="utf-8-sig"))):
        raise ValueError(f"{out} already has labels in it: merge it first (--merge), or pass another --out")
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    comments = list(judged(read_rows(source)).values())
    builder_only = [c for c in comments
                    if labels_for(c, labels) and all(UNCHECKED in label["by"] for label in labels_for(c, labels))]
    unlabelled = [c for c in comments if not labels_for(c, labels)]
    rng = random.Random(seed)
    picked = builder_only[:count] + take_turns(unlabelled, max(0, count - len(builder_only)), rng)
    rng.shuffle(picked)

    why = {b["id"]: b.get("why_it_is_a_bug", "")
           for b in json.loads((ROOT / "eval" / "planted_bugs.json").read_text(encoding="utf-8"))}
    try:
        shown_source = source.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown_source = source.resolve().as_posix()
    lines = ["# Judge labels to check", "", f"<!-- source: {shown_source} -->", "", INSTRUCTIONS]
    for n, c in enumerate(picked, 1):
        hit = c["hit"]
        lines += [f"## {n}. PR #{c['pr']}: {c['id']} (key {c['key']})", "",
                  f"**What the bug is:** {why.get(c['id'], '(not in eval/planted_bugs.json)')}", "",
                  f"**The bot's comment** (line {hit['line']}, {hit['severity']}, {hit['category']}): "
                  + " ".join(hit["comment"].split()), "",
                  "label:", "note:", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    mix = Counter(c["verdict"] for c in picked)
    return (f"Wrote {len(picked)} comments to {out}: {len(builder_only[:count])} with only a builder's label, "
            f"the rest picked from {len(unlabelled)} unlabelled ones. The judge's verdicts on them (hidden in the "
            "file): " + ", ".join(f"{mix[v]} {v}" for v in VERDICTS) + ".")


def merge(checklist: Path, by: str, labels_path: Path = LABELS) -> str:
    text = checklist.read_text(encoding="utf-8-sig")  # Notepad may add a byte-order mark
    found = re.search(r"<!-- source: (.+?) -->", text)
    if not found:
        raise ValueError(f"{checklist} has no '<!-- source: ... -->' line: was it made by this script?")
    source = Path(found.group(1))
    source = source if source.is_absolute() else ROOT / source
    items = parse_items(text)
    bad = [f"{item['n']} ({item['label']!r})" for item in items if item["label"] and item["label"] not in VERDICTS]
    if bad:
        raise ValueError("A label must be correct, partial or wrong; fix item " + ", ".join(bad))

    rows = read_rows(source)
    comments = judged(rows)
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    added = []
    for item in items:
        if not item["label"]:
            continue
        comment = comments.get(item["key"])
        if comment is None:
            raise ValueError(f"Item {item['n']} isn't in {source}: was the checklist made from another run?")
        # The whole comment, not its opening words: comments can start alike and then disagree.
        new = {"id": comment["id"], "comment": comment["hit"]["comment"], "label": item["label"], "by": by,
               "note": item["note"]}
        # Labelling the same comment again replaces this person's earlier label.
        labels = [old for old in labels if not (old["by"] == by and old["id"] == new["id"]
                                                and old.get("comment") == new["comment"])]
        labels.append(new)
        added.append((comment, new))
    labels_path.write_text("[\n" + ",\n".join("  " + json.dumps(label, ensure_ascii=False) for label in labels)
                           + "\n]\n", encoding="utf-8")

    builder = [(new["label"], old["label"]) for comment, new in added for old in labels_for(comment, labels)
               if UNCHECKED in old["by"]]
    skipped = sum(1 for item in items if not item["label"])
    report = [f"Added {len(added)} labels by {by} to {labels_path.name} ({skipped} items left empty).",
              judge_agreement(rows, labels)]
    if builder:
        report.append(f"{by}'s labels matched the builder's on {sum(1 for a, b in builder if a == b)} of "
                      f"{len(builder)} comments both labelled.")
    return " ".join(report)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Make a checklist of judged comments for a person to label, "
                                                 "or merge a filled-in one into eval/judge_labels.json.")
    parser.add_argument("jsonl", nargs="?", type=Path, help="an eval run's .jsonl (bakeoff/results/eval-<stamp>.jsonl)")
    parser.add_argument("--count", type=int, default=30, help="how many comments to put in the checklist (default 30)")
    parser.add_argument("--seed", type=int, default=0, help="which random pick (default 0)")
    parser.add_argument("--out", type=Path, default=CHECKLIST, help="where to write it (default eval/labels_to_check.md)")
    parser.add_argument("--merge", type=Path, help="a filled-in checklist to add to eval/judge_labels.json")
    parser.add_argument("--by", help="with --merge: the name of the person who filled it in")
    args = parser.parse_args()
    try:
        if args.merge:
            if not args.by:
                parser.error('--merge needs --by "Your name"')
            print(merge(args.merge, args.by))
        elif args.jsonl:
            print(make_checklist(args.jsonl, args.out, args.count, args.seed))
        else:
            parser.error("give an eval .jsonl, or --merge with a filled-in checklist")
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
