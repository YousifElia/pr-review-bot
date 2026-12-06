import json
import random
from types import SimpleNamespace

import pytest

from distill import build_dataset, embed_data, plant, retitle, tells, verify
from distill.edits import equivalent, func_header, git_diff, invented_names, only_strings_differ, replace_lines
from distill.sources import Candidate, CopyIndex, code_tokens, find_candidates, pick, shingles, skip_file
from prbot.diff import parse_diff, render
from prbot.review import SYSTEM_PROMPT, FileReview

MODULE = '''"""Helpers."""
import os


def clamp_all(values, low, high):
    """Clamp every value into [low, high]."""
    out = []
    for v in values:
        if v < low:
            out.append(low)
        elif v > high:
            out.append(high)
        else:
            out.append(v)
    return out


class Box:
    def total(self, items):
        """Add up the items' sizes."""
        count = 0
        for item in items:
            count += item.size
        return count
'''
LINES = MODULE.splitlines()
CLAMP = Candidate(id="pkg/mod.py::clamp_all", package="pkg", rel_path="pkg/mod.py", qualname="clamp_all",
                  start=5, end=15, security=False)
TOTAL = Candidate(id="pkg/mod.py::Box.total", package="pkg", rel_path="pkg/mod.py", qualname="Box.total",
                  start=19, end=24, security=False)
GOOD_BUG = {"idea": "values equal to low", "start": 5, "end": 5, "old_code": "if v < low:", "new_code": "if v > low:",
            "comment": "This condition is inverted: every value above `low` is replaced by `low`. Use `v < low`.",
            "category": "bug", "severity": "major", "title": "Simplify clamping", "description": "Tidy the checks.",
            "fix_title": "Fix clamping of values above low", "fix_description": "Values above low were replaced."}


# --- edits -------------------------------------------------------------------------------------

def test_replace_lines_reindents_and_drops_copied_line_numbers():
    func = LINES[4:15]
    assert replace_lines(func, 5, 5, "if v > low:")[4] == "        if v > low:"
    assert replace_lines(func, 5, 6, "  5 |         if v > low:\n  6 |             out.append(low)")[4:6] == \
        ["        if v > low:", "            out.append(low)"]
    with pytest.raises(ValueError):
        replace_lines(func, 0, 2, "x = 1")
    with pytest.raises(ValueError):
        replace_lines(func, 3, 99, "x = 1")


def test_equivalent_ignores_comments_docstrings_and_local_names():
    a = "def f(xs, n):\n    '''Doc.'''\n    total = 0\n    for x in xs:\n        total += x * n\n    return total\n"
    renamed = "def f(xs, n):\n    # sum it\n    acc = 0\n    for item in xs:\n        acc += item * n\n    return acc\n"
    assert equivalent(a, renamed)
    assert not equivalent(a, a.replace("x * n", "x + n"))  # logic changed
    assert not equivalent(a, a.replace("xs", "values"))  # a parameter renamed: keyword callers break


def test_equivalent_catches_a_rename_that_shadows_a_global():
    a = "def f(items):\n    n = len(items)\n    return n + len(items)\n"
    shadowed = "def f(items):\n    len = len(items)\n    return len + len(items)\n"
    assert not equivalent(a, shadowed)
    assert not equivalent(a, "def f(items:\n")  # doesn't parse


def test_equivalent_sees_through_a_negated_test_with_swapped_branches():
    a = "def f(x, y):\n    if isinstance(x, int):\n        y = x\n    else:\n        y = len(x)\n    return y\n"
    swapped = "def f(x, y):\n    if not isinstance(x, int):\n        y = len(x)\n    else:\n        y = x\n    return y\n"
    assert equivalent(a, swapped)  # what a teacher once offered as "an inverted condition"
    assert equivalent("def f(x):\n    return 1 if x is None else 2\n", "def f(x):\n    return 2 if x is not None else 1\n")
    assert not equivalent(a, swapped.replace("not ", ""))  # inverted for real
    no_else = "def f(fd):\n    if fd is None:\n        return 1\n    return 2\n"
    assert not equivalent(no_else, no_else.replace("if fd", "if not fd"))


def test_only_strings_differ():
    a = "def f(x):\n    if x < 0:\n        raise ValueError('bad value')\n    return x\n"
    assert only_strings_differ(a, a.replace("bad value", "negative value"))
    assert not only_strings_differ(a, a.replace("x < 0", "x <= 0"))


def test_invented_names_are_names_the_file_never_defines():
    def total(*body):
        return "    def total(self, items):\n" + "".join(f"        {line}\n" for line in body)

    assert invented_names(MODULE, total("return sum(i.size for i in self.sections)")) == ["sections"]
    assert invented_names(MODULE, total("return random.random() < len(items)")) == ["random"]
    assert invented_names(MODULE, total("self.cache = {}", "tmp = os.path.join(*items)",
                                        "return self.cache, tmp, self.size")) == []
    # setting an attribute the file never mentions: the real one (here `size`) stays unset
    assert invented_names(MODULE, total("for item in items:", "    item.sized = 0", "return 0")) == ["sized"]


def test_func_header_is_the_nearest_def_or_class_line_like_github():
    assert func_header(LINES, 21) == "def total(self, items):"  # inside a method: the method, unindented
    assert func_header(LINES, 18) == "class Box:"
    assert func_header(LINES, 1) == ""


def test_git_diff_round_trips_through_the_reviewers_parser():
    new = LINES[:]
    new[8] = "        if v > low:"
    diff = git_diff("src/pkg/mod.py", LINES, new)
    [fd] = parse_diff(diff)
    assert fd.path == "src/pkg/mod.py"
    assert fd.hunks[0].header == "def clamp_all(values, low, high):"
    assert fd.added_lines == [9]
    assert fd.commentable_lines == [6, 7, 8, 9, 10, 11, 12]
    assert "    9 + |         if v > low:" in render(fd)
    [back] = parse_diff(git_diff("src/pkg/mod.py", new, LINES))
    assert [ln.text for ln in back.hunks[0].lines if ln.kind == "+"] == ["        if v < low:"]


# --- sources -----------------------------------------------------------------------------------

def test_skip_file():
    from pathlib import Path
    assert skip_file(Path("pip/_vendor/x.py")) and skip_file(Path("gradio/_vendor/y.py"))
    assert skip_file(Path("pkg/requests/compat.py")) and skip_file(Path("pkg/tests/test_x.py"))
    assert skip_file(Path("pkg/test_x.py")) and skip_file(Path("pkg/conftest.py"))
    assert not skip_file(Path("httpx/_auth.py"))


def test_copy_index_flags_copies_and_ignores_tiny_functions():
    helper = ("def parse_links(value):\n    links = []\n    for val in value.split(','):\n"
              "        url, _, params = val.partition(';')\n        link = {'url': url.strip('<> ')}\n"
              "        for param in params.split(';'):\n            key, _, v = param.partition('=')\n"
              "            link[key.strip()] = v.strip()\n        links.append(link)\n    return links\n")
    index = CopyIndex({"utils.py::parse_links": shingles(code_tokens(helper)),
                       "adapters.py::close": shingles(code_tokens("def close(self):\n    pass\n"))})
    copy = helper.replace("parse_links", "_parse_header_links").replace("'url'", "'href'")
    assert index.copied_from(shingles(code_tokens(copy)))[0] == "utils.py::parse_links"
    assert index.copied_from(shingles(code_tokens("def close(self):\n    pass\n"))) is None
    assert index.copied_from(shingles(code_tokens(MODULE))) is None


def test_find_candidates_skips_requests_code_and_flags_security(tmp_path):
    site, eval_code = tmp_path / "site", tmp_path / "requests"
    (site / "pkg").mkdir(parents=True)
    eval_code.mkdir()
    (site / "pkg" / "mod.py").write_text(MODULE, encoding="utf-8")
    auth = ('def check_token(headers, expected):\n    """Compare the request\'s token with the expected one."""\n'
            '    value = headers.get("Authorization", "")\n    if not value.startswith("Bearer "):\n'
            '        return False\n    token = value[len("Bearer "):]\n    if len(token) != len(expected):\n'
            '        return False\n    return token == expected\n')
    (site / "pkg" / "auth.py").write_text(auth, encoding="utf-8")
    (site / "pkg" / "uses.py").write_text("import requests\n\n" + MODULE.replace("clamp_all", "other"), encoding="utf-8")
    (eval_code / "utils.py").write_text(MODULE.replace("clamp_all", "copied_into_requests"), encoding="utf-8")
    found, stats = find_candidates(site, eval_code, {"pkg": 1})
    assert stats.skipped["file imports requests"] == 1
    assert stats.skipped["looks like requests code"] >= 1  # clamp_all is in "requests" too
    names = {c.qualname: c for c in found}
    assert "clamp_all" not in names and "other" not in names
    assert "Box.total" not in names  # too little logic
    assert names["check_token"].security


def test_pick_is_prefix_stable_and_caps_functions_per_file():
    cands = [Candidate(f"p{p}/f{f}.py::g{g}", f"p{p}", f"p{p}/f{f}.py", f"g{g}", 1, 9, False)
             for p in range(3) for f in range(4) for g in range(3)]
    ten = pick(cands, 10, seed=1)
    assert pick(cands, 25, seed=1)[:10] == ten
    assert max(sum(1 for c in pick(cands, 30, seed=1) if c.rel_path == path) for path in {c.rel_path for c in cands}) <= 2


# --- checking the teacher's answers ------------------------------------------------------------

def test_check_bug_accepts_a_real_change_and_builds_both_diffs():
    rec = plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")
    assert rec["comment_line"] == 9 and rec["suggestion"] == "if v < low:"
    [fwd] = parse_diff(rec["diff"])
    [back] = parse_diff(rec["reverse_diff"])
    assert fwd.added_lines == back.added_lines == [9]


def test_check_bug_writes_out_control_characters_in_texts():
    comment = "This compares `ch` with the string '\r\n', which is never equal to one character; use `v < low`."
    rec = plant.check_bug({**GOOD_BUG, "comment": comment}, CLAMP, LINES, "pkg/mod.py")
    assert rec["comment"] == comment.replace("\r", "\\r")  # the carriage return written out, the newline kept
    assert "\r" not in rec["comment"] and "\n" in rec["comment"]


@pytest.mark.parametrize("change, reason", [
    ({"new_code": "if v < low:  # below the range"}, "behaves the same"),
    ({"start": 1, "end": 9}, "replaces 9 lines"),
    ({"start": 5, "end": 10, "old_code": "\n".join(LINES[8:14]),
      "new_code": "if v >= low:\n    out.append(low - 1)\nelif v >= high:\n    out.append(high - 1)\nelse:\n    out.append(v + 0)"},
     "changes 5 lines into 5"),
    ({"new_code": "if v > low"}, "doesn't parse"),
    ({"description": "This introduces a bug on purpose."}, "made on purpose"),
    ({"description": "Fixes a bug in clamping."}, "gives the bug away"),
    ({"comment": "I planted this: the check is inverted, so values above low become low."}, "made on purpose"),
    ({"comment": "Wrong."}, "comment has 6 characters"),
    ({"new_code": "if v > low:\n    out.append(low)"}, "repeats the line after"),
    ({"start": 6, "end": 6, "old_code": "out.append(low)", "new_code": "if v < low:\nout.append(high)"},
     "repeats the line before"),
    ({"comment": "Line 5 now replaces every value above low with low; compare with v < low instead."}, "cites a line"),
    ({"old_code": "elif v > high:"}, "old_code isn't lines 5-5"),
    ({"new_code": "    if v < low:"}, "same as old_code"),  # the teacher's most common slip in the first pilot
    ({"new_code": "if v < minimum:"}, "uses minimum, which this file never mentions"),
])
def test_check_bug_rejects(change, reason):
    with pytest.raises(plant.Reject, match=reason):
        plant.check_bug({**GOOD_BUG, **change}, CLAMP, LINES, "pkg/mod.py")


def test_check_refactor_accepts_a_rename_and_rejects_a_logic_change():
    rename = {"idea": "clearer name", "start": 3, "end": 6, "title": "Rename count", "description": "Clearer.",
              "old_code": "count = 0\nfor item in items:\n    count += item.size\nreturn count",
              "new_code": "size_sum = 0\nfor item in items:\n    size_sum += item.size\nreturn size_sum"}
    rec = plant.check_refactor(rename, TOTAL, LINES, "pkg/mod.py")
    assert "+        size_sum = 0" in rec["diff"]
    with pytest.raises(plant.Reject, match="changes behavior"):
        plant.check_refactor({**rename, "new_code": "count = 1\nfor item in items:\n    count += item.size\nreturn count"},
                             TOTAL, LINES, "pkg/mod.py")
    with pytest.raises(plant.Reject, match="nothing visible"):
        plant.check_refactor({**rename, "start": 6, "end": 6, "old_code": "return count", "new_code": "return count"},
                             TOTAL, LINES, "pkg/mod.py")


class FakeTeacher:
    """Gives the answers in turn (the last one again if asked more often)."""
    model = "fake"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def chat(self, messages, schema=None, think=False, temperature=0.0, num_predict=None):
        self.calls.append((messages, schema))
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        return SimpleNamespace(content=json.dumps(answer), thinking="", done_reason="stop", output_tokens=50,
                               prompt_tokens=400)


class SlowThinker(FakeTeacher):
    """Thinks past every budget; asked without thinking, gives its answers in turn."""

    def chat(self, messages, schema=None, think=False, temperature=0.0, num_predict=None):
        self.calls.append((messages, num_predict, think))
        if think:
            return SimpleNamespace(content="", thinking="Flip the check: v > low. Comment: values below low pass.",
                                   done_reason="length", output_tokens=num_predict, prompt_tokens=400)
        answer = self.answers[min(sum(not t for _, _, t in self.calls), len(self.answers)) - 1]
        return SimpleNamespace(content=answer if isinstance(answer, str) else json.dumps(answer), thinking="",
                               done_reason="stop", output_tokens=300, prompt_tokens=900)


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text(MODULE, encoding="utf-8")
    monkeypatch.setattr(plant, "task_for", lambda c: {"kind": "bug", "security": False, "ask": "an inverted condition"})
    return tmp_path


def test_run_job_asks_with_line_numbers_and_a_schema(site):
    teacher = FakeTeacher(GOOD_BUG)
    rec = plant.run_job(teacher, CLAMP, think=False, site=site, check_again=False)
    assert rec["accepted"] and rec["attempts"] == 1, rec.get("reason")
    messages, schema = teacher.calls[0]
    assert " 5 |         if v < low:" in messages[1]["content"]
    assert schema["properties"]["start"]["enum"] == list(range(1, 12))
    assert list(schema["properties"])[:5] == ["idea", "start", "end", "old_code", "new_code"]


def test_run_job_retries_once_with_the_reason(site):
    unchanged = {**GOOD_BUG, "new_code": "if v < low:"}
    teacher = FakeTeacher(unchanged, GOOD_BUG)
    rec = plant.run_job(teacher, CLAMP, think=False, site=site, check_again=False)
    assert rec["accepted"] and rec["attempts"] == 2 and "same as old_code" in rec["first_reason"]
    retry = teacher.calls[1][0]
    assert [m["role"] for m in retry] == ["system", "user", "assistant", "user"]
    assert "same as old_code" in retry[3]["content"] and json.loads(retry[2]["content"]) == unchanged
    bad = plant.run_job(FakeTeacher(unchanged), CLAMP, think=False, site=site, check_again=False)
    assert not bad["accepted"] and bad["attempts"] == 2 and "same as old_code" in bad["reason"]


def test_thinking_cut_off_by_the_budget_is_rejected(site):
    teacher = SlowThinker(GOOD_BUG)
    rec = plant.run_job(teacher, CLAMP, think=True, site=site, check_again=False)
    assert not rec["accepted"] and rec["reason"] == f"the answer ran out of its {plant.THINK_BUDGET}-token budget"
    assert [(budget, think) for _, budget, think in teacher.calls] == [(plant.THINK_BUDGET, True)]
    assert rec["config"] == {"think_budget": plant.THINK_BUDGET, "salvage": False, "check": None}


def test_with_salvage_a_cut_off_answer_is_finished_from_its_notes(site):
    teacher = SlowThinker(GOOD_BUG)
    rec = plant.run_job(teacher, CLAMP, think=True, site=site, check_again=False, salvage=True)
    assert rec["accepted"] and rec["salvaged"], rec.get("reason")
    assert [(budget, think) for _, budget, think in teacher.calls] == [(plant.THINK_BUDGET, True),
                                                                        (plant.ANSWER_BUDGET, False)]
    first, second = teacher.calls[0][0], teacher.calls[1][0]
    assert [m["role"] for m in second] == ["system", "user"] and second[0] == first[0]
    assert second[1]["content"].startswith(first[1]["content"])  # the same question, then the notes
    assert "<notes>\nFlip the check: v > low." in second[1]["content"]
    assert rec["output_tokens"] == plant.THINK_BUDGET + 300  # both calls are counted


def test_an_answer_from_notes_that_still_fails_is_rejected_and_counted(site):
    teacher = SlowThinker("not json")
    rec = plant.run_job(teacher, CLAMP, think=True, site=site, check_again=False, salvage=True)
    assert not rec["accepted"] and "written from its notes isn't valid JSON" in rec["reason"]
    assert len(teacher.calls) == 2  # no third try: invalid JSON from a grammar-bound answer is a real error
    assert rec["output_tokens"] == plant.THINK_BUDGET + 300 and rec["prompt_tokens"] == 1300


BLIND = {"input": "values [0, 5] with low=1", "old_behavior": "[1, 5]", "new_behavior": "[0, 1]", "harmful": True}


def test_run_job_keeps_a_bug_only_if_the_blind_second_look_finds_it_harmful(site):
    teacher = FakeTeacher(GOOD_BUG, BLIND)
    rec = plant.run_job(teacher, CLAMP, think=False, site=site)
    assert rec["accepted"] and rec["check"] == BLIND, rec.get("reason")
    messages, schema = teacher.calls[1]
    assert schema == verify.BLIND_SCHEMA and messages[0]["content"] == verify.BLIND_SYSTEM
    assert "Review comment" not in messages[1]["content"] and GOOD_BUG["comment"] not in messages[1]["content"]
    assert rec["output_tokens"] == 100  # both calls counted
    harmless = plant.run_job(FakeTeacher(GOOD_BUG, {**BLIND, "harmful": False, "new_behavior": "the same list"}),
                             CLAMP, think=False, site=site)
    assert not harmless["accepted"]
    assert harmless["reason"] == "the blind check found the edit harmless: the same list"


def test_a_line_cut_off_by_a_power_loss_is_skipped_and_ended(tmp_path):
    raw = tmp_path / "raw.jsonl"
    raw.write_text('{"id": "a"}\n{"id": "b", "ki', encoding="utf-8")
    assert plant._done_ids(tmp_path) == {"a"}
    with open(raw, "a", encoding="utf-8") as f:  # what the next run appends
        f.write('{"id": "c"}\n')
    assert [r["id"] for r in plant.read_jsonl(raw)] == ["a", "c"]


def test_read_jsonl_keeps_records_with_unusual_line_breaks_inside_strings(tmp_path):
    path = tmp_path / "checked.jsonl"
    rows = [{"id": "yaml", "reason": "a lone \x85 is dropped"}, {"id": "next", "reason": "a   b"}]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    assert plant.read_jsonl(path) == rows


# --- the second look (verify) ------------------------------------------------------------------

LIMITS_MODULE = '''LIMITS = {
    "low": 0,
    "high": 10,
}


def clip(v):
    return min(max(v, LIMITS["low"]), LIMITS["high"])


def show(v):
    print(LIMITS, clip(v))
'''


def test_changed_names_and_related_lines():
    rec = plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")
    assert verify.changed_names(rec["diff"]) == ["low"]  # `if` is a keyword, `v` too short to search for
    lines = LIMITS_MODULE.splitlines()
    # the whole definition of LIMITS (not just its first line), and uses outside clip (lines 7-8)
    assert verify.related_lines(lines, 7, 8, ["LIMITS", "clip"]) == [1, 2, 3, 4, 12]


class FakeChecker:
    model = "fake"

    def __init__(self, verdict, done_reason="stop"):
        self.verdict, self.done_reason, self.calls = verdict, done_reason, []

    def chat(self, messages, schema=None, think=False, temperature=0.0, num_predict=None):
        self.calls.append((messages, think, num_predict))
        content = json.dumps(self.verdict) if self.verdict is not None else ""
        return SimpleNamespace(content=content, thinking="...", done_reason=self.done_reason, output_tokens=100,
                               prompt_tokens=900)


VERDICT = {"input": "values [0, 5] with low=1", "old_behavior": "[1, 5]", "new_behavior": "[0, 1]",
           "harmful": True, "comment_right": True, "problem": "none"}


def test_the_check_passes_a_harmful_change_with_a_right_comment():
    rec = {**plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py"), "repo_path": "pkg/mod.py"}
    checker, calls = FakeChecker(VERDICT), []
    assert verify.check(checker, rec, LINES, CLAMP.start, CLAMP.end, calls) == VERDICT
    [(messages, think, budget)] = checker.calls
    assert think and budget == verify.VERIFY_BUDGET and len(calls) == 1
    question = messages[1]["content"]
    assert "    9 |         if v < low:" in question  # the function before the edit, with file line numbers
    assert render(parse_diff(rec["diff"])[0]) in question and f"Review comment on line 9:\n{GOOD_BUG['comment']}" in question


@pytest.mark.parametrize("verdict, done_reason, reason", [
    ({**VERDICT, "harmful": False, "problem": "same result"}, "stop", "found the edit harmless: same result"),
    ({**VERDICT, "comment_right": False}, "stop", "found the comment wrong"),
    (None, "length", "ran out of its budget"),
])
def test_the_check_fails(verdict, done_reason, reason):
    rec = {**plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py"), "repo_path": "pkg/mod.py"}
    with pytest.raises(verify.Failed, match=reason):
        verify.check(FakeChecker(verdict, done_reason), rec, LINES, CLAMP.start, CLAMP.end, [])


# --- building the training examples ------------------------------------------------------------

def test_examples_use_the_reviewers_exact_prompt_and_valid_answers(monkeypatch):
    monkeypatch.setattr(build_dataset, "CLEAN_FIX_SHARE", 1.0)
    monkeypatch.setattr(build_dataset, "NO_DESCRIPTION_SHARE", 0.0)
    rec = {"id": CLAMP.id, "kind": "bug", "package": "pkg", "rel_path": "pkg/mod.py",
           **plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")}
    bug, fix = build_dataset.examples_from(rec, random.Random(0))
    for ex in (bug, fix):
        system, user, answer = ex["messages"]
        assert system == {"role": "system", "content": SYSTEM_PROMPT}
        assert user["content"].startswith("Pull request #") and "File: pkg/mod.py\n" in user["content"]
        assert render(parse_diff(rec["diff"] if ex is bug else rec["reverse_diff"])[0]) in user["content"]
        FileReview.model_validate_json(answer["content"])
    assert "Simplify clamping" in bug["messages"][1]["content"]
    assert json.loads(bug["messages"][2]["content"]) == {"comments": [{
        "file": "pkg/mod.py", "line": 9, "comment": GOOD_BUG["comment"], "category": "bug", "severity": "major",
        "suggestion": "if v < low:"}]}
    assert json.loads(fix["messages"][2]["content"]) == {"comments": []}
    assert "Fix clamping" in fix["messages"][1]["content"]
    assert bug["meta"]["kind"] == "bug" and fix["meta"]["kind"] == "clean_fix"


# --- rewriting the fixes' pull request text ------------------------------------------------------

NEUTRAL = {"title": "Clamp values below low to low",
           "description": "Values under the lower bound are now replaced by it, so every result is in range."}


@pytest.mark.parametrize("answer, reason", [
    ({**NEUTRAL, "title": "Restore clamping of low values"}, '"Restore"'),
    ({**NEUTRAL, "description": "This reverts the change to the lower bound check."}, '"reverts"'),
    ({**NEUTRAL, "title": "Fix bug in clamp_all"}, '"bug"'),
    ({**NEUTRAL, "description": "Clamp again so that values below low are replaced."}, '"again"'),
    ({**NEUTRAL, "description": "The check on line 9 now compares with low."}, "line number"),
    ({**NEUTRAL, "description": "Short."}, "characters"),
])
def test_fix_text_check_rejects_words_that_point_back(answer, reason):
    with pytest.raises(plant.Reject, match=reason):
        retitle.check_text(answer)


def test_fix_text_check_accepts_plain_text_including_falls_back_to():
    assert retitle.check_text(NEUTRAL) == NEUTRAL
    fallback = {"title": "Use UTF-8 when no encoding is given",
                "description": "The reader falls back to UTF-8 when the caller passes no encoding."}
    assert retitle.check_text(fallback) == fallback


def test_function_after_is_the_packages_own_code_while_it_holds_the_fix(site):
    rec = {"id": CLAMP.id, **plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")}
    assert retitle.function_after(rec, {CLAMP.id: CLAMP}, site) == "\n".join(LINES[4:15])
    assert retitle.function_after(rec, {}, site) is None
    (site / "pkg" / "mod.py").write_text(MODULE.replace("if v < low:", "if v <= low:"), encoding="utf-8")
    assert retitle.function_after(rec, {CLAMP.id: CLAMP}, site) is None


def test_style_examples_are_other_bugs_and_stay_the_same_between_runs():
    bugs = [{"id": f"pkg/m{i}.py::f", "title": f"Speed up f{i}", "description": "Faster."} for i in range(10)]
    picked = retitle.style_examples(bugs[0], bugs)
    assert len(picked) == 3 and bugs[0] not in picked and picked == retitle.style_examples(bugs[0], bugs)


def test_rewrite_shows_the_style_examples_the_function_and_the_diff_and_retries_once_with_the_reason():
    rec = {"id": CLAMP.id, "repo_path": "pkg/mod.py", **plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")}
    leaky = {**NEUTRAL, "title": "Restore clamping"}
    teacher = FakeTeacher(leaky, NEUTRAL)
    examples = [{"id": "other.py::g", "title": "Simplify g", "description": None}]
    out = retitle.rewrite(teacher, rec, "\n".join(LINES[4:15]), examples)
    assert out["accepted"] and out["attempts"] == 2 and '"Restore"' in out["first_reason"]
    assert (out["title"], out["description"]) == (NEUTRAL["title"], NEUTRAL["description"])
    assert out["style_from"] == ["other.py::g"]
    first = teacher.calls[0][0][1]["content"]
    assert "1. Title: Simplify g\n   Description: (none)\n" in first and "for their style only" in first
    assert "The function after the change:" in first and "+        if v < low:" in first and "diff --git" not in first
    retry = teacher.calls[1][0]
    assert [m["role"] for m in retry] == ["system", "user", "assistant", "user"] and '"Restore"' in retry[3]["content"]
    bad = retitle.rewrite(FakeTeacher(leaky), rec, None)
    assert not bad["accepted"] and bad["attempts"] == 2 and '"Restore"' in bad["reason"]


def test_clean_fix_takes_the_rewritten_text_and_is_skipped_without_one(monkeypatch):
    monkeypatch.setattr(build_dataset, "CLEAN_FIX_SHARE", 1.0)
    monkeypatch.setattr(build_dataset, "NO_DESCRIPTION_SHARE", 0.0)
    rec = {"id": CLAMP.id, "kind": "bug", "package": "pkg", "rel_path": "pkg/mod.py",
           **plant.check_bug(GOOD_BUG, CLAMP, LINES, "pkg/mod.py")}
    bug, fix = build_dataset.examples_from(rec, random.Random(0), {CLAMP.id: NEUTRAL})
    assert NEUTRAL["title"] in fix["messages"][1]["content"] and "Fix clamping" not in fix["messages"][1]["content"]
    assert json.loads(fix["messages"][2]["content"]) == {"comments": []}
    assert [e["meta"]["kind"] for e in build_dataset.examples_from(rec, random.Random(0), {})] == ["bug"]


def test_tells_accuracy_is_one_for_a_giveaway_word_and_a_half_for_identical_texts():
    giveaway = [(f"f{i}", {"simplify", f"name{i}"}, {"restore", f"name{i}"}) for i in range(40)]
    assert tells.accuracy(giveaway) == 1.0
    identical = [(f"f{i}", {"update", f"name{i}"}, {"update", f"name{i}"}) for i in range(40)]
    assert tells.accuracy(identical) == 0.5


def test_embedded_data_cell_writes_the_same_bytes_and_is_replaced_not_added(tmp_path, monkeypatch):
    data = tmp_path / "run"
    data.mkdir()
    files = {"train.jsonl": '{"a": "café \u0085"}\n{"b": 2}\n'.encode("utf-8"), "val.jsonl": b'{"c": 3}\n'}
    for name, content in files.items():
        (data / name).write_bytes(content)
    notebook = {"cells": [
        {"cell_type": "markdown", "metadata": {}, "source": ["## The data"]},
        {"cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
         "source": ["import glob, json, os\n", "print('data cell')"]},
    ]}
    embed_data.embed(notebook, data, today="2026-12-06")
    embed_data.embed(notebook, data, today="2026-12-07")
    kinds = [c["cell_type"] for c in notebook["cells"]]
    assert kinds == ["markdown", "code", "code"]
    cell = notebook["cells"][1]
    source = "".join(cell["source"])
    assert cell["metadata"] == {"cellView": "form"} and source.startswith(embed_data.TITLE)
    assert "on 2026-12-07: train.jsonl (2 examples), val.jsonl (1 examples)" in source

    work = tmp_path / "colab"
    work.mkdir()
    monkeypatch.chdir(work)
    exec(source, {})
    assert {name: (work / name).read_bytes() for name in files} == files

    digest = embed_data.hashlib.sha256(files["val.jsonl"]).hexdigest()
    with pytest.raises(AssertionError, match="val.jsonl came out different"):
        exec(source.replace(digest, "0" * 64), {})
