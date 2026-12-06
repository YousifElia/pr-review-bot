"""Checks a proposed fix must pass besides "the file still parses": it compiles, and every name it
adds exists.

On PR #45 of the demo repo the model "fixed" a finding by importing `caseless_dict` from
`requests.utils`. No such function exists, but the file parsed, so the fix was offered, and after
"apply" it would have broken the PR the first time the code ran (OBSERVATIONS.md).

What's checked, comparing the file before and after the fix:
  - the new file compiles (catches `return` outside a function and the like)
  - no new name is used that the file never defines or imports (and isn't a builtin)
  - each new import exists: modules of this repo are read from GitHub at the PR's commit, standard-
    library modules from this Python's own files; any other package must already be imported by the file

Nothing is run or imported: the files are only parsed (ast, symtable).
"""

from __future__ import annotations

import ast
import builtins
import difflib
import importlib.util
import symtable
import sys
from collections.abc import Callable
from pathlib import Path

ReadFile = Callable[[str], str | None]  # a file of the repo at the PR's commit, or None if there's no such file

MODULE_NAMES = {"__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__", "__path__",
                "__builtins__", "__cached__", "__annotations__", "__dict__", "__module__", "__qualname__"}
KNOWN = set(dir(builtins)) | MODULE_NAMES


def _has_star_import(tree: ast.AST) -> bool:
    return any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree))


def _children(table: symtable.SymbolTable):
    for child in table.get_children():
        yield child
        yield from _children(child)


def _globals(top: symtable.SymbolTable) -> set[str]:
    """The names a module defines at its top level (assigned, imported, def or class)."""
    names = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    for table in _children(top):  # `global x` plus an assignment inside a function defines x as well
        names |= {s.get_name() for s in table.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return names


def module_names(source: str) -> set[str] | None:
    """The top-level names of a module, or None when a star import or a module __getattr__ means
    any name might exist."""
    tree = ast.parse(source)
    if _has_star_import(tree):
        return None
    names = _globals(symtable.symtable(source, "<module>", "exec"))
    return None if "__getattr__" in names else names


def undefined_names(source: str) -> set[str]:
    """Names the code reads that it never defines or imports and that aren't builtins. Empty when a
    star import makes that impossible to tell."""
    if _has_star_import(ast.parse(source)):
        return set()
    top = symtable.symtable(source, "<file>", "exec")
    defined = _globals(top) | KNOWN
    return {s.get_name() for table in [top, *_children(top)] for s in table.get_symbols()
            if s.is_referenced() and s.is_global() and s.get_name() not in defined}


def _imports(source: str) -> set[tuple[int, str, str | None]]:
    """(level, module, name) for `from module import name`; (0, module, None) for `import module`."""
    out: set[tuple[int, str, str | None]] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out |= {(0, a.name, None) for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out |= {(node.level, node.module or "", a.name) for a in node.names}
    return out


def _close(name: str, names: set[str]) -> str:
    """'; names there that look close: ...' like Python's own "Did you mean" hints, or ''."""
    lower = {n.lower(): n for n in sorted(names)}
    close = [lower[m] for m in difflib.get_close_matches(name.lower(), list(lower), n=3, cutoff=0.6)]
    return f"; names there that look close: {', '.join(close)}" if close else ""


def _module_file(read: ReadFile, parts: list[str]) -> tuple[str, str] | None:
    """(path, text) of the repo module at these path parts: a .py file or a package's __init__.py."""
    if not parts:
        return None
    base = "/".join(parts)
    for path in (f"{base}.py", f"{base}/__init__.py"):
        text = read(path)
        if text is not None:
            return path, text
    return None


def _missing_name(read: ReadFile, found: tuple[str, str], parts: list[str], name: str, shown: str) -> str | None:
    mod_path, text = found
    names = module_names(text)
    if names is None or name in names:
        return None
    if mod_path.endswith("__init__.py") and _module_file(read, parts + [name]):
        return None  # `from package import submodule`
    return f"`{name}` doesn't exist in `{shown}` ({mod_path}){_close(name, names)}"


def _repo_root(read: ReadFile, path: str, top: str) -> list[str] | None:
    """Where this repo keeps the package `top`, as path parts, or None if the repo has no such package."""
    folders = path.split("/")[:-1]
    candidates = [folders[: folders.index(top)]] if top in folders else []
    for root in candidates + [[], ["src"]]:
        if _module_file(read, root + [top]):
            return root
    return None


def _stdlib_problem(module: str, name: str | None) -> str | None:
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return f"there's no module `{module}` in Python's standard library"
    if name is None or not (spec.origin or "").endswith(".py"):
        return None  # a module written in C: its names can't be read without importing it
    names = module_names(Path(spec.origin).read_text(encoding="utf-8"))
    if names is None or name in names:
        return None
    if spec.submodule_search_locations is not None and importlib.util.find_spec(f"{module}.{name}"):
        return None
    return f"`{name}` doesn't exist in the standard library's `{module}`{_close(name, names)}"


def _import_problem(read: ReadFile, path: str, level: int, module: str, name: str | None,
                    known_packages: set[str]) -> str | None:
    if level:  # relative: from .module import name
        folders = path.split("/")[:-1]
        if level - 1 > len(folders):
            return f"`from {'.' * level}{module} import ...` goes above the top of the repo"
        parts = folders[: len(folders) - (level - 1)] + (module.split(".") if module else [])
        shown = "." * level + module
    else:
        top = module.split(".")[0]
        if top in sys.stdlib_module_names:
            return _stdlib_problem(module, name)
        root = _repo_root(read, path, top)
        if root is None:
            if top in known_packages:
                return None  # a package the file already uses; its names can't be checked here
            return (f"it imports `{top}`, which isn't in this repo or Python's standard library, "
                    "and the file didn't use it before")
        parts, shown = root + module.split("."), module
    found = _module_file(read, parts)
    if found is None:
        return f"there's no module `{shown}` in the repo (looked for {'/'.join(parts)}.py)"
    return None if name is None else _missing_name(read, found, parts, name, shown)


def problems(old: str, new: str, path: str, read: ReadFile) -> list[str]:
    """Why the fix that turns `old` into `new` (the file at `path`) can't be used; empty if it can."""
    try:
        compile(new, path, "exec", dont_inherit=True)  # compiling doesn't run anything
    except SyntaxError as exc:
        return [f"the file doesn't compile: {exc.msg} (line {exc.lineno})"]
    try:
        old_undefined, old_imports = undefined_names(old), _imports(old)
    except SyntaxError:  # the PR's own version doesn't parse; judge the new file on its own
        old_undefined, old_imports = set(), set()
    found = [f"`{n}` isn't defined or imported anywhere in {path}"
             f"{_close(n, _globals(symtable.symtable(new, '<file>', 'exec')) | set(dir(builtins)))}"
             for n in sorted(undefined_names(new) - old_undefined)]
    known_packages = {m.split(".")[0] for level, m, _ in old_imports if level == 0}
    for level, module, name in sorted(_imports(new) - old_imports, key=repr):
        problem = _import_problem(read, path, level, module, name, known_packages)
        if problem:
            found.append(problem)
    return found
