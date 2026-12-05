import json

import pytest

from bakeoff.labels_to_check import make_checklist, merge, parse_items

BUILDER = "Claude Code (builder), not yet checked by a person"


def row(setting: str, bug: str, comment: str, verdict: str, pr: int = 1) -> dict:
    return {"setting": setting, "pr": pr, "id": bug, "clean": False, "comments": [], "seconds": 1.0,
            "prompt_tokens": 1, "judge": {"verdict": verdict},
            "hit": {"file": "a.py", "line": 3, "severity": "major", "category": "bug", "comment": comment}}


@pytest.fixture
def run(tmp_path):
    rows = [row("A", "bug-1", "Leaks the token to another host.", "correct"),
            row("B", "bug-1", "Leaks the token to another host.", "correct"),  # another setting, same words
            row("A", "bug-2", "Breaks the retry count.", "wrong", pr=2),
            row("A", "bug-3", "Drops the last line.", "partial", pr=3)]
    source = tmp_path / "eval-x.jsonl"
    source.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps([{"id": "bug-2", "comment_starts": "Breaks the retry", "label": "wrong",
                                   "by": BUILDER, "note": ""}]), encoding="utf-8")
    return source, labels, tmp_path / "check.md"


def fill(checklist, word: str, count: int = -1) -> None:
    checklist.write_text(checklist.read_text(encoding="utf-8").replace("label:\n", f"label: {word}\n", count),
                         encoding="utf-8")


def test_checklist_lists_each_comment_once_and_builder_labels_first(run, tmp_path):
    source, labels, out = run
    make_checklist(source, out, count=10, labels_path=labels)
    items = parse_items(out.read_text(encoding="utf-8"))
    assert sorted(item["id"] for item in items) == ["bug-1", "bug-2", "bug-3"]
    assert all(item["label"] == "" for item in items)

    make_checklist(source, tmp_path / "one.md", count=1, labels_path=labels)
    assert [item["id"] for item in parse_items((tmp_path / "one.md").read_text(encoding="utf-8"))] == ["bug-2"]


def test_merged_labels_are_compared_with_the_judge_and_the_builder(run):
    source, labels, out = run
    make_checklist(source, out, count=10, labels_path=labels)
    fill(out, "correct")
    report = merge(out, "Tester", labels_path=labels)
    saved = json.loads(labels.read_text(encoding="utf-8"))
    assert [label["by"] for label in saved] == [BUILDER, "Tester", "Tester", "Tester"]
    # The judge said correct (twice, same words: counted once), wrong and partial.
    assert "1 of 3 comments labelled by Tester" in report
    assert f"1 of 1 comments labelled by {BUILDER}" in report
    assert "Tester's labels matched the builder's on 0 of 1" in report

    # Relabelling replaces the person's earlier labels instead of adding more.
    out.write_text(out.read_text(encoding="utf-8").replace("label: correct\n", "label: wrong\n"), encoding="utf-8")
    merge(out, "Tester", labels_path=labels)
    assert len(json.loads(labels.read_text(encoding="utf-8"))) == 4


def test_bad_labels_and_overwriting_a_filled_checklist_are_refused(run):
    source, labels, out = run
    make_checklist(source, out, count=10, labels_path=labels)
    fill(out, "maybe", count=1)
    with pytest.raises(ValueError, match="correct, partial or wrong"):
        merge(out, "Tester", labels_path=labels)
    with pytest.raises(ValueError, match="already has labels"):
        make_checklist(source, out, labels_path=labels)
