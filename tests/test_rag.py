import hashlib

import numpy as np

from prbot.diff import parse_diff
from prbot.rag import CodeIndex, Retriever, chunk_source, identifiers, rrf

SOURCE = '''import os


def top(a):
    """Top-level function."""
    return a


class Box:
    """A box."""

    size = 3

    @property
    def area(self):
        return self.size ** 2

    def grow(self, n):
        self.size += n
'''

# PR that changes Box.grow (line 19 of SOURCE).
DIFF = """\
diff --git a/src/pkg/box.py b/src/pkg/box.py
index 1111111..2222222 100644
--- a/src/pkg/box.py
+++ b/src/pkg/box.py
@@ -16,4 +16,4 @@ class Box:
         return self.size ** 2

     def grow(self, n):
-        self.size += n
+        self.size = top(n)
"""


def fake_embed(texts, query=False):
    """Bag-of-words vectors: texts sharing words point the same way. Enough to test the plumbing."""
    matrix = np.zeros((len(texts), 64), dtype=np.float32)
    for row, text in enumerate(texts):
        for word in identifiers(text):
            matrix[row, int(hashlib.md5(word.encode()).hexdigest(), 16) % 64] += 1
    return matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9, None)


def build_index(tmp_path) -> CodeIndex:
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "box.py").write_text(SOURCE, encoding="utf-8")
    index = CodeIndex(tmp_path / "index.sqlite", fake_embed)
    assert index.build(repo, "abc123") == (1, 4)
    return index


def test_chunks_are_functions_methods_and_class_headers():
    chunks = [(c.qualname, c.kind, c.start, c.end) for c in chunk_source("box.py", SOURCE)]
    assert chunks == [("top", "function", 4, 6), ("Box", "class", 9, 13),
                      ("Box.area", "method", 14, 16), ("Box.grow", "method", 18, 19)]


def test_reciprocal_rank_fusion_rewards_agreement():
    assert rrf([[1, 2, 3], [3, 1], [3]]) == [3, 1, 2]


def test_lookups_by_line_name_and_keyword(tmp_path):
    index = build_index(tmp_path)
    assert index.enclosing("src/pkg/box.py", 16).qualname == "Box.area"
    assert index.enclosing("src/pkg/box.py", 11).qualname == "Box"
    assert [c.qualname for c in index.get(index.by_name(["top"]))] == ["top"]
    assert index.get(index.keyword_search(["grow"]))[0].qualname == "Box.grow"
    assert index.indexed_commit() == "abc123"


def test_context_starts_with_the_changed_method_and_includes_what_it_calls(tmp_path):
    retriever = Retriever(build_index(tmp_path))
    context, names = retriever.context_for(parse_diff(DIFF)[0])
    assert names[0] == "Box.grow"  # the method the change sits in comes first
    assert "top" in names  # the diff now calls top(), so its definition is included
    assert context.startswith("### src/pkg/box.py, lines 18-19: Box.grow")


def test_context_respects_the_token_budget(tmp_path):
    context, names = Retriever(build_index(tmp_path), budget_tokens=20).context_for(parse_diff(DIFF)[0])
    assert names == ["Box.grow"]  # only the changed method fits
