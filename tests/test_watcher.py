from prbot.store import Store
from prbot.watcher import MAX_ATTEMPTS, WatchState, poll_once

EPOCH = "2000-01-01T00:00:00+00:00"


def pull(number: int, sha: str) -> dict:
    return {"number": number, "title": f"PR {number}", "user": {"login": "dev"}, "head": {"sha": sha}}


class FakeGitHub:
    """Answers like GitHub: the same ETag (and no list) when nothing changed."""

    repo = "me/demo"

    def __init__(self):
        self.pulls: list[dict] = []
        self.posted: dict[int, list[dict]] = {}

    def open_pulls_if_changed(self, etag):
        current = repr([(p["number"], p["head"]["sha"]) for p in self.pulls])
        return (None, etag) if etag == current else (list(self.pulls), current)

    def reviews(self, number):
        return self.posted.get(number, [])


def recording_reviewer(store: Store):
    def review(pr):
        rid = store.start_review(pr["number"], pr["head"]["sha"], pr["title"], "m", "test")
        store.finish_review(rid, [], 1.0, posted=True, url=None)
    return review


def test_each_commit_is_reviewed_exactly_once(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()
    review = recording_reviewer(store)
    gh.pulls = [pull(1, "a1"), pull(2, "b1")]
    assert poll_once(gh, store, ws, review) == [1, 2]
    assert poll_once(gh, store, ws, review) == []  # nothing changed
    gh.pulls = [pull(1, "a2"), pull(2, "b1")]  # someone pushed to PR #1
    assert poll_once(gh, store, ws, review) == [1]


def test_prs_opening_and_closing_are_logged(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()
    review = recording_reviewer(store)
    gh.pulls = [pull(1, "a1")]
    poll_once(gh, store, ws, review)
    gh.pulls = []
    poll_once(gh, store, ws, review)
    assert [e["kind"] for e in store.events_since(EPOCH)] == ["pr_opened", "pr_closed"]


def test_a_review_already_on_github_is_not_repeated(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()
    gh.pulls = [pull(2, "b1")]
    gh.posted = {2: [{"commit_id": "b1", "body": "...\n<sub>pr-review-bot · local model</sub>", "html_url": "u"}]}
    assert poll_once(gh, store, ws, recording_reviewer(store)) == []
    assert store.review_state(2, "b1")["status"] == "posted"


def test_dry_run_reviews_are_redone_once_posting_is_on(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()

    def dry_run(pr):
        rid = store.start_review(pr["number"], pr["head"]["sha"], pr["title"], "m", "test")
        store.finish_review(rid, [], 1.0, posted=False, url=None)

    gh.pulls = [pull(1, "a1")]
    assert poll_once(gh, store, ws, dry_run) == [1]
    assert poll_once(gh, store, ws, dry_run) == []  # dry run again: nothing new to do
    assert poll_once(gh, store, ws, recording_reviewer(store), posting=True) == [1]
    assert poll_once(gh, store, ws, recording_reviewer(store), posting=True) == []


def test_new_only_leaves_the_prs_already_open_alone(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()
    review = recording_reviewer(store)
    gh.pulls = [pull(1, "a1"), pull(2, "b1")]
    assert poll_once(gh, store, ws, review, new_only=True) == []  # open before the watcher started
    gh.pulls = [pull(1, "a1"), pull(2, "b2"), pull(3, "c1")]  # a new commit on #2 and a new PR #3
    assert poll_once(gh, store, ws, review, new_only=True) == [2, 3]
    assert poll_once(gh, store, ws, review, new_only=True) == []
    # The PRs found at the start are logged once in total, not one "is open" line each.
    assert [e["kind"] for e in store.events_since(EPOCH)] == ["watcher_baseline", "pr_opened"]


def test_failed_reviews_are_retried_a_limited_number_of_times(tmp_path):
    store, gh, ws = Store(tmp_path / "t.sqlite"), FakeGitHub(), WatchState()

    def failing(pr):
        rid = store.start_review(pr["number"], pr["head"]["sha"], pr["title"], "m", "test")
        store.fail_review(rid, "Ollama is not running")
        raise RuntimeError("Ollama is not running")

    gh.pulls = [pull(1, "a1")]
    for _ in range(MAX_ATTEMPTS + 2):
        assert poll_once(gh, store, ws, failing) == []
    assert store.review_state(1, "a1") == {"status": "failed", "attempts": MAX_ATTEMPTS}
