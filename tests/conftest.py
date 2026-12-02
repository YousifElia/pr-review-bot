import pytest

# A two-file diff: a Python change with a hunk header, and a Markdown change.
# Python hunk: 1 kept line, 1 removed, 2 added, 3 kept -> new lines 10..15, added lines 11 and 12.
SAMPLE_DIFF = """\
diff --git a/src/pkg/util.py b/src/pkg/util.py
index 1111111..2222222 100644
--- a/src/pkg/util.py
+++ b/src/pkg/util.py
@@ -10,5 +10,6 @@ def merge(a, b):
     out = {}
-    out.update(a)
+    out = a
+    # reuse a
     for k, v in b.items():
         out[k] = v
     return out
diff --git a/README.md b/README.md
index 3333333..4444444 100644
--- a/README.md
+++ b/README.md
@@ -1,2 +1,2 @@
-old
+new
 text
"""


@pytest.fixture
def sample_diff() -> str:
    return SAMPLE_DIFF
