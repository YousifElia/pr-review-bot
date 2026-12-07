from prbot.store import Store

EPOCH = "2000-01-01T00:00:00+00:00"


def test_one_row_per_pr_commit_and_retries_are_counted(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    first = store.start_review(1, "abc", "Title", "m", "watcher")
    store.fail_review(first, "Ollama is not running")
    again = store.start_review(1, "abc", "Title", "m", "watcher")
    assert again == first
    assert store.review_state(1, "abc") == {"status": "reviewing", "attempts": 2}
    assert store.start_review(1, "def", "Title", "m", "watcher") != first  # a new commit is a new review


def test_finished_reviews_keep_their_comments(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    rid = store.start_review(2, "abc", "Speed up lookups", "m", "chat")
    store.finish_review(rid, [{"file": "a.py", "line": 3, "severity": "major", "category": "security",
                               "comment": "Leaks credentials.", "suggestion": None}], 2.5, posted=True, url="u")
    latest = store.latest_review(2)
    assert latest["status"] == "posted"
    assert latest["comments"][0]["line"] == 3
    [summary] = store.reviews_finished_since(EPOCH)
    assert summary["categories"] == ["security"] and summary["severities"] == ["major"]


def test_earlier_findings_are_the_prs_other_commits_newest_first(tmp_path):
    store = Store(tmp_path / "t.sqlite")

    def review(pr: int, sha: str, comment: str) -> None:
        rid = store.start_review(pr, sha, "Title", "m", "watcher")
        store.finish_review(rid, [{"file": "a.py", "line": 3, "severity": "major", "category": "bug",
                                   "comment": comment}], 1.0, posted=True, url=None)

    review(4, "a1", "Found on the first commit.")
    review(4, "b2", "Found on the second commit.")
    review(5, "c1", "Found on another PR.")
    assert [f["comment"] for f in store.earlier_findings(4, "c3")] == [
        "Found on the second commit.", "Found on the first commit."]
    assert [f["comment"] for f in store.earlier_findings(4, "b2")] == ["Found on the first commit."]  # not its own
    assert store.earlier_findings(6, "d1") == []


def test_events_since_and_state(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    store.event("pr_opened", "PR #1 is open", pr=1)
    assert [e["summary"] for e in store.events_since(EPOCH)] == ["PR #1 is open"]
    assert store.events_since("2999-01-01T00:00:00+00:00") == []
    store.set_state("k", "1")
    store.set_state("k", "2")
    assert store.get_state("k") == "2"
    assert store.get_state("missing", "default") == "default"
