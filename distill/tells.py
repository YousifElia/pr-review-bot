"""How often a pull request's text alone tells a planted bug from its fix (50%: never better than a coin).

    .venv\\Scripts\\python -m distill.tells data\\distill\\run1 [--original]

Every kept bug gives two pull requests on the same function: the bug's (its title and description)
and its fix's. The fix's text is the rewrite from distill.retitle, or, with --original or before
any rewrite, the fix_title and fix_description the teacher wrote together with the bug. A naive
Bayes classifier over the words of each text, cross-validated so both texts of a function are
always tested together, says how often the text alone gives the answer away. It is a simple
classifier: a model in training may pick up more than it does. The words that differ most are
listed too.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from distill.retitle import FILE, kept_bugs, load_fix_texts  # noqa: E402

WORD = re.compile(r"[a-z][a-z'-]+")
FOLDS = 10


def words(title: str, description: str | None) -> set[str]:
    return set(WORD.findall(f"{title} {description or ''}".lower()))


def _fold(function_id: str) -> int:
    return int(hashlib.sha1(function_id.encode()).hexdigest(), 16) % FOLDS


def accuracy(pairs: list[tuple[str, set[str], set[str]]]) -> float:
    """pairs: (function id, the bug text's words, the fix text's words). Multinomial naive Bayes on
    word presence, add-one smoothing, folds by function."""
    right = total = 0
    for fold in range(FOLDS):
        train = [p for p in pairs if _fold(p[0]) != fold]
        counts = (Counter(w for _, b, _ in train for w in b), Counter(w for _, _, f in train for w in f))
        vocab = set(counts[0]) | set(counts[1])
        sums = [sum(c.values()) + len(vocab) for c in counts]

        def is_bug(ws: set[str]) -> bool:
            score = [sum(math.log((c[w] + 1) / s) for w in ws if w in vocab) for c, s in zip(counts, sums)]
            return score[0] > score[1]

        for fid, b, f in pairs:
            if _fold(fid) == fold:
                right += is_bug(b) + (not is_bug(f))
                total += 2
    return right / total if total else 0.0


def typical_words(pairs: list[tuple[str, set[str], set[str]]], n: int = 25, least: int = 8) -> tuple[list, list]:
    """(words most typical of fix texts, of bug texts), each as (word, in bug texts, in fix texts)."""
    in_bug = Counter(w for _, b, _ in pairs for w in b)
    in_fix = Counter(w for _, _, f in pairs for w in f)
    rows = [((in_fix[w] + 1) / (in_bug[w] + 1), w, in_bug[w], in_fix[w])
            for w in set(in_bug) | set(in_fix) if in_bug[w] + in_fix[w] >= least]
    rows.sort()
    return [r[1:] for r in rows[::-1][:n]], [r[1:] for r in rows[:n]]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="a run folder with raw.jsonl from distill.plant")
    ap.add_argument("--original", action="store_true", help="the fix texts the teacher wrote with the bug")
    ap.add_argument("--file", default=FILE, help=f"the rewrites to measure (default {FILE})")
    args = ap.parse_args(argv)
    folder = Path(args.folder)
    bugs = kept_bugs(folder)
    rewrites = None if args.original else load_fix_texts(folder, args.file)
    if rewrites is None:
        source = "the teacher's own fix_title and fix_description"
        pairs = [(r["id"], words(r["title"], r["description"]), words(r["fix_title"], r["fix_description"]))
                 for r in bugs]
    else:
        source = f"rewritten by distill.retitle ({len(rewrites)} of the {len(bugs)} fixes)"
        pairs = [(r["id"], words(r["title"], r["description"]),
                  words(rewrites[r["id"]]["title"], rewrites[r["id"]]["description"])) for r in bugs if r["id"] in rewrites]
    print(f"{len(pairs)} bugs with both texts; fix texts: {source}")
    print(f"the text alone tells a bug from its fix {accuracy(pairs):.0%} of the time "
          f"(50% = no better than a coin; naive Bayes, {FOLDS} folds by function)")
    fix_words, bug_words = typical_words(pairs)
    print("words most typical of the fix texts (texts with it: bug / fix):")
    print("  " + ", ".join(f"{w} {b}/{f}" for w, b, f in fix_words))
    print("words most typical of the bug texts (bug / fix):")
    print("  " + ", ".join(f"{w} {b}/{f}" for w, b, f in bug_words))


if __name__ == "__main__":
    main()
