"""Sanity checks for the bake-off diffs: the line numbers the model sees must match the answer key."""

from bakeoff.bakeoff import CASES, render_diff, review_schema


def test_bug_lines_point_at_the_planted_line():
    expected = {"auth-redirect": 125, "backoff-off-by-one": 64, "header-aliasing": 212, "clean-refactor": None}
    for case in CASES:
        _, _, bug_line = render_diff(case)
        assert bug_line == expected[case["id"]], case["id"]


def test_removed_lines_get_no_number_and_cannot_be_commented_on():
    clean = next(c for c in CASES if c["id"] == "clean-refactor")  # 1 kept, 4 removed, 2 added
    text, commentable, _ = render_diff(clean)
    assert commentable == [30, 31, 32]
    assert text.count(" - | ") == 4


def test_schema_only_allows_lines_and_file_from_the_diff():
    case = next(c for c in CASES if c["id"] == "backoff-off-by-one")
    _, commentable, _ = render_diff(case)
    item = review_schema(case["path"], commentable)["properties"]["comments"]["items"]["properties"]
    assert item["line"]["enum"] == commentable
    assert item["file"]["enum"] == [case["path"]]
