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


def test_events_since_and_state(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    store.event("pr_opened", "PR #1 is open", pr=1)
    assert [e["summary"] for e in store.events_since(EPOCH)] == ["PR #1 is open"]
    assert store.events_since("2999-01-01T00:00:00+00:00") == []
    store.set_state("k", "1")
    store.set_state("k", "2")
    assert store.get_state("k") == "2"
    assert store.get_state("missing", "default") == "default"
