"""Turn a unified diff into what the reviewer needs.

For each changed file we keep its hunks, the new-file line number of every line, and which
lines GitHub accepts inline comments on (only lines inside a hunk, on the new side).
"""

from __future__ import annotations

from dataclasses import dataclass

from unidiff import PatchSet


@dataclass
class DiffLine:
    kind: str  # "+" added, "-" removed, " " unchanged
    text: str
    new_line: int | None  # line number in the new file; None for removed lines
    old_line: int | None = None  # line number in the old file (main); None for added lines


@dataclass
class Hunk:
    header: str  # the function or class git shows after "@@ ... @@", e.g. "def merge(a, b):"
    lines: list[DiffLine]


@dataclass
class FileDiff:
    path: str
    hunks: list[Hunk]

    @property
    def commentable_lines(self) -> list[int]:
        """New-file lines inside a hunk: the only lines GitHub lets us comment on."""
        return [ln.new_line for h in self.hunks for ln in h.lines if ln.new_line is not None]

    @property
    def added_lines(self) -> list[int]:
        return [ln.new_line for h in self.hunks for ln in h.lines if ln.kind == "+" and ln.new_line is not None]


def parse_diff(diff_text: str, extensions: tuple[str, ...] = (".py",)) -> list[FileDiff]:
    """Added or modified files with the given extensions. Deleted and binary files are skipped.
    Pass extensions=() to keep every file."""
    files = []
    for patched in PatchSet(diff_text):
        if patched.is_removed_file or patched.is_binary_file:
            continue
        if extensions and not patched.path.endswith(extensions):
            continue
        hunks = []
        for hunk in patched:
            lines = []
            for ln in hunk:
                text = ln.value.rstrip("\r\n")
                if ln.is_added:
                    lines.append(DiffLine("+", text, ln.target_line_no))
                elif ln.is_removed:
                    lines.append(DiffLine("-", text, None, ln.source_line_no))
                elif ln.is_context:
                    lines.append(DiffLine(" ", text, ln.target_line_no, ln.source_line_no))
                # "\ No newline at end of file" markers are none of these: skip them
            hunks.append(Hunk(hunk.section_header.strip(), lines))
        if any(h.lines for h in hunks):
            files.append(FileDiff(patched.path, hunks))
    return files


def render(fd: FileDiff) -> str:
    """The text the model sees. Every kept line carries its number, so the model copies
    numbers instead of counting lines (LLMs are bad at counting)."""
    out = []
    for hunk in fd.hunks:
        out.append(f"@@ {hunk.header}".rstrip())
        for ln in hunk.lines:
            if ln.kind == "-":
                out.append(f"      - | {ln.text}")
            else:
                out.append(f"{ln.new_line:>5} {ln.kind} | {ln.text}")
    return "\n".join(out)
