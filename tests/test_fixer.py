import json

from prbot import fixer
from prbot.fixer import apply_replacement
from prbot.github import GitHubError
from prbot.llm import ChatResult
from prbot.store import Store

FILE = "def merge(a, b):\n    out = a\n    out.update(b)\n    return out\n"
HEAD = "abc123"


def test_replacement_is_reindented_and_must_parse():
    fixed = apply_replacement(FILE, 2, "out = dict(a)")  # no indentation given: borrowed from line 2
    assert fixed == FILE.replace("    out = a\n", "    out = dict(a)\n")
    assert apply_replacement(FILE, 2, "Copy the dict before updating it.") is None  # prose doesn't parse
    assert apply_replacement(FILE, 2, "out = a") is None  # changes nothing
    assert apply_replacement(FILE, 99, "x = 1") is None  # no such line


def test_multi_line_replacements_keep_their_relative_indentation():
    fixed = apply_replacement(FILE, 2, "```python\nif a is None:\n    a = {}\nout = dict(a)\n```")
    assert "    if a is None:\n        a = {}\n    out = dict(a)\n" in fixed


class FakeGitHub:
    repo = "me/demo"

    def __init__(self):
        self.head = HEAD
        self.files = {"src/m.py": (FILE, "blob1")}
        self.commits = []

    def pull(self, number):
        return {"number": number, "head": {"sha": self.head, "ref": "demo/branch", "repo": {"full_name": self.repo}}}

    def get_file(self, path, ref):
        if path not in self.files:
            raise GitHubError(f"GitHub GET {path} -> HTTP 404", 404)
        return self.files[path]

    def put_file(self, path, branch, text, blob_sha, message):
        self.commits.append((path, branch, text))
        return {"commit": {"html_url": f"https://github.com/me/demo/commit/{len(self.commits)}"}}


class FixLLM:
    def chat(self, messages, schema=None, think=False, temperature=0.0, tools=None):
        answer = {"explanation": "Copy the dict.", "replacement": "out = dict(a)"}
        return ChatResult(content=json.dumps(answer), thinking="", prompt_tokens=0, output_tokens=0,
                          seconds=0.0, tokens_per_second=None)


def store_with_finding(tmp_path) -> Store:
    store = Store(tmp_path / "t.sqlite")
    rid = store.start_review(4, HEAD, "Reuse dict", "m", "watcher")
    store.finish_review(rid, [{"file": "src/m.py", "line": 2, "severity": "major", "category": "bug",
                               "comment": "Mutates the caller's dict."}], 1.0, posted=True, url=None)
    return store


def test_propose_changes_nothing_and_apply_commits_the_diff(tmp_path):
    store, gh = store_with_finding(tmp_path), FakeGitHub()
    proposal = fixer.propose(gh, FixLLM(), store, 4)
    assert "-    out = a\n+    out = dict(a)\n" in proposal["diff"]
    assert gh.commits == []  # proposing never touches GitHub
    result = fixer.apply(gh, store, 4)
    assert result["commits"] and gh.commits[0][1] == "demo/branch"
    assert "out = dict(a)" in gh.commits[0][2]
    assert "error" in fixer.apply(gh, store, 4)  # the proposal is used up


def test_apply_refuses_when_the_branch_moved(tmp_path):
    store, gh = store_with_finding(tmp_path), FakeGitHub()
    fixer.propose(gh, FixLLM(), store, 4)
    gh.head = "def456"  # someone pushed after the proposal
    assert "changed" in fixer.apply(gh, store, 4)["error"]
    assert gh.commits == []


def test_apply_refuses_pull_requests_from_forks(tmp_path):
    store, gh = store_with_finding(tmp_path), FakeGitHub()
    fixer.propose(gh, FixLLM(), store, 4)
    gh.repo = "someone-else/fork"
    assert "fork" in fixer.apply(gh, store, 4)["error"]


class ScriptedLLM:
    """Answers with these replacements in turn and keeps every request it got."""

    def __init__(self, *replacements):
        self.replacements, self.requests = list(replacements), []

    def chat(self, messages, schema=None, think=False, temperature=0.0, tools=None):
        self.requests.append(messages)
        answer = {"explanation": "Copy the dict.", "replacement": self.replacements.pop(0)}
        return ChatResult(content=json.dumps(answer), thinking="", prompt_tokens=0, output_tokens=0,
                          seconds=0.0, tokens_per_second=None)


def test_a_fix_using_a_name_that_does_not_exist_gets_one_more_try(tmp_path):
    store, gh = store_with_finding(tmp_path), FakeGitHub()
    llm = ScriptedLLM("out = copy_dict(a)", "out = dict(a)")
    proposal = fixer.propose(gh, llm, store, 4)
    [fix] = proposal["fixes"]
    assert fix["ok"] and "`copy_dict` isn't defined" in fix["retried_because"]
    assert "copy_dict" in llm.requests[1][-1]["content"]  # the second request says what was wrong
    assert "+    out = dict(a)\n" in proposal["diff"]


def test_a_fix_that_fails_twice_is_left_out(tmp_path):
    store, gh = store_with_finding(tmp_path), FakeGitHub()
    proposal = fixer.propose(gh, ScriptedLLM("out = copy_dict(a)", "out = clone(a)"), store, 4)
    [fix] = proposal["fixes"]
    assert not fix["ok"] and "`clone` isn't defined" in fix["reason"]
    assert proposal["diff"] == "" and store.get_state("proposed_fix:4") is None
