from prbot.diff import parse_diff, render


def test_only_python_files_by_default(sample_diff):
    assert [f.path for f in parse_diff(sample_diff)] == ["src/pkg/util.py"]


def test_other_extensions_when_asked(sample_diff):
    assert [f.path for f in parse_diff(sample_diff, extensions=(".md",))] == ["README.md"]
    assert len(parse_diff(sample_diff, extensions=())) == 2


def test_new_file_line_numbers_and_commentable_lines(sample_diff):
    fd = parse_diff(sample_diff)[0]
    assert fd.commentable_lines == [10, 11, 12, 13, 14, 15]
    assert fd.added_lines == [11, 12]
    assert fd.hunks[0].header == "def merge(a, b):"


def test_render_numbers_kept_lines_and_marks_removed_ones(sample_diff):
    lines = render(parse_diff(sample_diff)[0]).splitlines()
    assert lines[0] == "@@ def merge(a, b):"
    assert "      - |     out.update(a)" in lines
    assert "   11 + |     out = a" in lines
    assert "   15   |     return out" in lines
