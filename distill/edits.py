"""Pure helpers for the training data: apply an edit to a function, compare two versions of code,
and build the diff GitHub would show for a change. No model calls here, so all of it is tested."""

from __future__ import annotations

import ast
import builtins
import difflib
import re
import textwrap
import warnings

# git's built-in "python" diff driver: the text after "@@ ... @@" is the nearest def or class line
# above the hunk, without its indentation. GitHub's diffs for the eval PRs show exactly this
# (e.g. "@@ def send(" for a method of a class).
FUNCNAME = re.compile(r"^[ \t]*((class|(async[ \t]+)?def)[ \t].*)$")
FUNCNAME_MAX = 80  # git keeps at most 80 characters of it
LINE_NUMBER = re.compile(r"^\s*\d+ \| ?")  # the "  7 | " prefix of numbered(), if a model copies it back


def numbered(lines: list[str]) -> str:
    """The function as the teacher sees it: a line number, a bar, then the code."""
    width = len(str(len(lines)))
    return "\n".join(f"{i:>{width}} | {line}" for i, line in enumerate(lines, 1))


def code_lines(text: str) -> list[str]:
    """The non-blank lines of a piece of code, stripped, without copied "  7 | " prefixes: for
    comparing code a model copied with the original, ignoring indentation."""
    lines = text.replace("\r\n", "\n").split("\n")
    if any(LINE_NUMBER.match(x) for x in lines) and all(LINE_NUMBER.match(x) or not x.strip() for x in lines):
        lines = [LINE_NUMBER.sub("", x, count=1) for x in lines]
    return [x.strip() for x in lines if x.strip()]


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def replace_lines(lines: list[str], start: int, end: int, new_code: str) -> list[str]:
    """`lines` with lines start..end (1-based, inclusive) replaced by `new_code`.

    The new code is re-indented so its least-indented line lines up with the least-indented line it
    replaces: models often drop or change the indentation of code they copy. Raises ValueError for a
    range outside the function."""
    if not 1 <= start <= end <= len(lines):
        raise ValueError(f"lines {start}-{end} are outside the function (1-{len(lines)})")
    new = new_code.replace("\r\n", "\n").split("\n")
    if any(LINE_NUMBER.match(x) for x in new) and all(LINE_NUMBER.match(x) or not x.strip() for x in new):
        new = [LINE_NUMBER.sub("", x, count=1) for x in new]
    while new and not new[-1].strip():
        new.pop()
    while new and not new[0].strip():
        new.pop(0)
    old = [x for x in lines[start - 1:end] if x.strip()]
    base = min((_indent(x) for x in old), key=len, default="")
    body = textwrap.dedent("\n".join(new)).split("\n") if new else []
    body = [(base + x).rstrip() if x.strip() else "" for x in body]
    return lines[:start - 1] + body + lines[end:]


def _parse(code: str) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse(textwrap.dedent(code))


def _in_order(node: ast.AST):
    """Every node below `node`, depth first in field order: the same order for two trees of the same shape."""
    for child in ast.iter_child_nodes(node):
        yield child
        yield from _in_order(child)


def _strip_docstrings(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                node.body = node.body[1:] or [ast.Pass()]


def _rename_locals(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
    """Give the function's local names canonical names (_v0, _v1, ... by first appearance), so a
    renamed local variable doesn't count as a change. Parameters, globals and attributes keep their
    names: renaming them changes what callers see, or what the name refers to."""
    a = fn.args
    params = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs} | {x.arg for x in (a.vararg, a.kwarg) if x}
    declared = {n for node in ast.walk(fn) if isinstance(node, (ast.Global, ast.Nonlocal)) for n in node.names}
    names: dict[str, str] = {}
    for node in _in_order(fn):
        bound = None
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound = node.id
        elif isinstance(node, ast.ExceptHandler):
            bound = node.name
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound = node.name
        elif isinstance(node, ast.arg):
            bound = node.arg
        if bound and bound not in params and bound not in declared and bound not in names:
            names[bound] = f"_v{len(names)}"
    for node in _in_order(fn):
        if isinstance(node, ast.Name) and node.id in names:
            node.id = names[node.id]
        elif isinstance(node, ast.ExceptHandler) and node.name in names:
            node.name = names[node.name]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in names:
            node.name = names[node.name]
        elif isinstance(node, ast.arg) and node.arg in names:
            node.arg = names[node.arg]


_NEGATED = {ast.IsNot: ast.Is, ast.NotIn: ast.In}


class _Canonical(ast.NodeTransformer):
    """Write equivalent branches one way, so they compare equal: `if not x: a else: b` and
    `if x is not y: a else: b` become `if x: b else: a` and `if x is y: b else: a` (likewise for
    `a if not x else b`). A teacher once "inverted" a condition by adding `not` and swapping the
    branches, which changes nothing."""

    @staticmethod
    def _positive(test: ast.expr) -> ast.expr | None:
        """The test without its negation, or None if it isn't negated."""
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return test.operand
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and type(test.ops[0]) in _NEGATED:
            return ast.Compare(left=test.left, ops=[_NEGATED[type(test.ops[0])]()], comparators=test.comparators)
        return None

    def _swap(self, node):
        self.generic_visit(node)
        positive = self._positive(node.test)
        if positive is not None and node.orelse:
            node.test, node.body, node.orelse = positive, node.orelse, node.body
        return node

    visit_If = visit_IfExp = _swap


def normalized(code: str, blank_strings: bool = False) -> str:
    """The code's syntax tree as text, without docstrings, comments or layout, with negated if/else
    branches written one way and local names made canonical (for a function). With blank_strings,
    every string's text is blanked too."""
    tree = _parse(code)
    _strip_docstrings(tree)
    tree = _Canonical().visit(tree)  # before renaming: names are numbered in order of appearance
    if tree.body and isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        _rename_locals(tree.body[0])
    if blank_strings:
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                node.value = ""
    return ast.dump(tree)


def equivalent(a: str, b: str) -> bool:
    """True if the two versions differ only in comments, docstrings, layout or local variable names,
    so they behave the same. False if either doesn't parse."""
    try:
        return normalized(a) == normalized(b)
    except SyntaxError:
        return False


def only_strings_differ(a: str, b: str) -> bool:
    """True if the only change is the text inside strings (a reworded message, not a real bug)."""
    try:
        return normalized(a, blank_strings=True) == normalized(b, blank_strings=True)
    except SyntaxError:
        return False


IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _on_self(node: ast.Attribute) -> bool:
    return isinstance(node.value, ast.Name) and node.value.id in ("self", "cls")


def invented_names(file_text: str, new_func: str) -> list[str]:
    """Names in the edited function that appear nowhere in the original file: a bare name that
    isn't a builtin or bound in the function, an attribute read from self/cls, or an attribute set
    on any other object. The first two crash with NameError or AttributeError, and the third sets
    something nothing reads, whatever the comment says happens: teachers wrote `self.sections` for a
    class without one, `LOGGER.debug(...)` in a module without a logger, and `node.with_globals = ...`
    for a node that only has `with_context`, and explained different bugs each time.

    Lenient on purpose: any word in the file counts as known, comments and strings included, and
    attributes read from other objects aren't checked (`os.path.abspath` is fine in a file
    without it)."""
    known = set(IDENTIFIER.findall(file_text)) | set(dir(builtins))
    tree = _parse(new_func)
    bound = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and _on_self(node):
            bound.add(node.attr)  # self.x = ... makes self.x readable afterwards
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            name = node.id
        elif isinstance(node, ast.Attribute) and _on_self(node) and isinstance(node.ctx, ast.Load):
            name = node.attr
        elif isinstance(node, ast.Attribute) and not _on_self(node) and isinstance(node.ctx, ast.Store):
            name = node.attr
        else:
            continue
        if name not in known and name not in bound and name not in found:
            found.append(name)
    return found


def func_header(lines: list[str], first: int) -> str:
    """What git writes after "@@ ... @@" for a hunk whose first line is lines[first] (0-based):
    the nearest def or class line above it."""
    for k in range(first - 1, -1, -1):
        m = FUNCNAME.match(lines[k])
        if m:
            return m.group(1)[:FUNCNAME_MAX].rstrip()
    return ""


def _range(start: int, stop: int) -> str:
    length = stop - start
    if length == 1:
        return str(start + 1)
    if length == 0:
        return f"{start},0"
    return f"{start + 1},{length}"


def git_diff(path: str, old: list[str], new: list[str], context: int = 3) -> str:
    """The unified diff GitHub would send for this change (3 lines of context, git's hunk headers)."""
    out = [f"diff --git a/{path} b/{path}", "index 1111111..2222222 100644", f"--- a/{path}", f"+++ b/{path}"]
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(context):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        header = func_header(old, i1)
        out.append(f"@@ -{_range(i1, i2)} +{_range(j1, j2)} @@" + (f" {header}" if header else ""))
        for tag, a1, a2, b1, b2 in group:
            if tag == "equal":
                out += [" " + x for x in old[a1:a2]]
            else:
                out += ["-" + x for x in old[a1:a2]]
                out += ["+" + x for x in new[b1:b2]]
    return "\n".join(out) + "\n"
