"""Functions to build training examples from, taken from installed packages other than the eval repo.

The eval set changes `requests`, so no requests code may reach the training data (PLAN.md, Phase 6
item 3). Three guards:
  1. pip (which vendors requests) and every vendored folder are never read;
  2. files that import requests are skipped;
  3. a function whose code overlaps a function of requests' own source (the clone in data/repo) is
     dropped, in case a library copied a helper from it.
"""

from __future__ import annotations

import ast
import hashlib
import io
import random
import re
import textwrap
import tokenize
import warnings
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE_PACKAGES = ROOT / ".venv" / "Lib" / "site-packages"
EVAL_CODE = ROOT / "data" / "repo" / "src" / "requests"  # read only to recognise look-alikes

# Package folder -> how often it's drawn. HTTP clients and servers, TLS, auth, file handling and
# escaping are closest to the eval (an HTTP client) and to the security bugs the bot misses most
# (3 of 10 explained), so they're drawn more often. Not listed, so never read: pip (vendors
# requests), httpx2/httpcore2 (copies of httpx/httpcore), compiled or generated packages
# (numpy, pandas, PIL, playwright) and data-only ones (certifi, tzdata).
PACKAGES = {
    "httpx": 3, "httpcore": 3, "h11": 3, "starlette": 3, "uvicorn": 3,
    "python_multipart": 2, "truststore": 2, "fastapi": 2, "anyio": 2, "huggingface_hub": 2,
    "fsspec": 2, "filelock": 2, "dotenv": 2, "markupsafe": 2, "jinja2": 2, "yaml": 2, "idna": 2,
    "packaging": 2,
    "gradio_client": 1, "gradio": 1, "tomlkit": 1, "markdown_it": 1, "mdurl": 1, "dateutil": 1,
    "click": 1, "typer": 1, "rich": 1, "pygments": 1, "_pytest": 1, "pluggy": 1, "tqdm": 1,
    "semantic_version": 1, "shellingham": 1, "colorama": 1, "iniconfig": 1, "pytz": 1,
    "pydantic": 1, "unidiff": 1, "pydub": 1,
}
SKIP_PARTS = {"tests", "test", "testing", "_vendor", "vendor", "vendored", "examples", "benchmarks",
              "lexers", "styles", "templates", "requests"}
IMPORTS_REQUESTS = re.compile(r"^\s*(import\s+requests\b|from\s+requests\b)", re.MULTILINE)

# A function that mentions one of these gets a security bug more often than other functions.
SECURITY_HINTS = (
    "auth", "password", "passwd", "credential", "token", "secret", "netrc", "cookie", "session",
    "proxy", "proxies", "redirect", "https", "tls", "ssl", "cert", "verify", "trust",
    "nonce", "random", "hashlib", "hmac", "digest", "signature", "sign(",
    "escape", "sanitiz", "quote(", "csrf", "origin", "cors", "permission", "chmod", "symlink",
    "subprocess", "os.system", "shell=", "eval(", "exec(", "pickle", "yaml.load", "os.path", "pathlib",
    "max_", "limit",
)

MIN_LINES, MAX_LINES = 6, 60  # the def line to the last line
MAX_LINE_LENGTH = 160  # longer lines are usually generated code or data tables
SHINGLE = 6  # tokens per shingle when comparing with requests' code
COPY_OVERLAP = 0.4  # share of the smaller function's shingles found in a requests function
MIN_SHINGLES = 12  # smaller requests functions (`def close(self): pass`) match too much ordinary code to count
LOGIC_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Compare, ast.BoolOp, ast.Try, ast.IfExp,
               ast.comprehension, ast.Subscript, ast.BinOp, ast.AugAssign, ast.With, ast.AsyncWith)


@dataclass(frozen=True)
class Candidate:
    id: str  # "<path inside site-packages>::<qualified name>"
    package: str
    rel_path: str  # path inside site-packages, e.g. "httpx/_auth.py"
    qualname: str  # e.g. "DigestAuth._build_auth_header"
    start: int  # the def line, 1-based (decorators are above it and stay unchanged)
    end: int  # the function's last line
    security: bool  # mentions credentials, TLS, paths, escaping, limits...


@dataclass
class Stats:
    files: int = 0
    functions: int = 0
    skipped: Counter = field(default_factory=Counter)  # reason -> count
    copies: list[str] = field(default_factory=list)  # "<candidate id> ~ <requests function>"


def code_tokens(code: str) -> list[str]:
    """Tokens without comments, layout or literal values, so two copies of a function match even if
    their strings, numbers or comments differ."""
    string_types = {tokenize.STRING} | {getattr(tokenize, n) for n in
                                        ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END") if hasattr(tokenize, n)}
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(textwrap.dedent(code)).readline):
            if tok.type in skip:
                continue
            out.append("S" if tok.type in string_types else "N" if tok.type == tokenize.NUMBER else tok.string)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        out = re.findall(r"\w+|[^\w\s]", code)
    return out


def shingles(tokens: list[str]) -> set[tuple[str, ...]]:
    return {tuple(tokens[i:i + SHINGLE]) for i in range(max(1, len(tokens) - SHINGLE + 1))}


class CopyIndex:
    """Every function in requests' source, as shingles, to find functions copied from it."""

    def __init__(self, functions: dict[str, set]):
        functions = {name: s for name, s in functions.items() if len(s) >= MIN_SHINGLES}
        self.sizes = {name: len(s) for name, s in functions.items()}
        self.index: dict[tuple, list[str]] = {}
        for name, s in functions.items():
            for sh in s:
                self.index.setdefault(sh, []).append(name)

    @classmethod
    def from_folder(cls, folder: Path) -> "CopyIndex":
        if not folder.is_dir():
            raise SystemExit(f"{folder} is missing: it's needed to keep code like the eval repo's out of the "
                             "training data. Run `python -m prbot index` first (it makes the local copy).")
        functions = {}
        for path in sorted(folder.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    src = "\n".join(lines[node.lineno - 1:node.end_lineno])
                    functions[f"{path.name}::{node.name}@{node.lineno}"] = shingles(code_tokens(src))
        return cls(functions)

    def copied_from(self, s: set) -> tuple[str, float] | None:
        """The requests function this one overlaps most, if the overlap is over COPY_OVERLAP."""
        hits = Counter(name for sh in s for name in self.index.get(sh, ()))
        best = None
        for name, n in hits.items():
            overlap = n / max(1, min(len(s), self.sizes[name]))
            if overlap > COPY_OVERLAP and (best is None or overlap > best[1]):
                best = (name, overlap)
        return best


def _functions(body: list[ast.stmt], prefix: str = ""):
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node, prefix + node.name
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node.body, f"{prefix}{node.name}.")


def _decorator_names(node: ast.AST) -> set[str]:
    names = set()
    for d in node.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        names.add(d.attr if isinstance(d, ast.Attribute) else getattr(d, "id", ""))
    return names


def skip_reason(node: ast.AST, lines: list[str]) -> str | None:
    """Why a function isn't a good place for a planted bug (None: it is)."""
    start, end = node.lineno, node.end_lineno
    if not MIN_LINES <= end - start + 1 <= MAX_LINES:
        return "too short or too long"
    if any(len(lines[i]) > MAX_LINE_LENGTH for i in range(start - 1, end)):
        return "very long lines"
    if _decorator_names(node) & {"overload", "abstractmethod"}:
        return "overload or abstract"
    body = node.body[1:] if (node.body and isinstance(node.body[0], ast.Expr)
                             and isinstance(getattr(node.body[0], "value", None), ast.Constant)) else node.body
    if len(body) < 2:
        return "too little code"
    if sum(isinstance(n, LOGIC_NODES) for n in ast.walk(node)) < 3:
        return "too little logic"
    return None


def skip_file(rel: Path) -> bool:
    parts = set(rel.parts[:-1])
    return bool(parts & SKIP_PARTS) or rel.name.startswith("test_") or rel.name == "conftest.py" \
        or "_generated" in rel.name


def find_candidates(site: Path = SITE_PACKAGES, eval_code: Path = EVAL_CODE,
                    packages: dict[str, int] = PACKAGES) -> tuple[list[Candidate], Stats]:
    copies = CopyIndex.from_folder(eval_code)
    stats = Stats()
    seen: set[str] = set()  # the same function shipped twice (e.g. a shim package) counts once
    out = []
    for package in sorted(packages):
        folder = site / package
        if not folder.is_dir():
            stats.skipped["package not installed"] += 1
            continue
        for path in sorted(folder.rglob("*.py")):
            rel = path.relative_to(site)
            if skip_file(rel):
                continue
            try:
                text = path.read_text(encoding="utf-8")
                with warnings.catch_warnings():  # old regexes in some packages warn about escapes
                    warnings.simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(text)
            except (UnicodeDecodeError, SyntaxError, ValueError):
                stats.skipped["file can't be read or parsed"] += 1
                continue
            if IMPORTS_REQUESTS.search(text):
                stats.skipped["file imports requests"] += 1
                continue
            stats.files += 1
            lines = text.splitlines()
            for node, qualname in _functions(tree.body):
                stats.functions += 1
                reason = skip_reason(node, lines)
                if reason:
                    stats.skipped[reason] += 1
                    continue
                src = "\n".join(lines[node.lineno - 1:node.end_lineno])
                tokens = code_tokens(src)
                key = hashlib.sha1(" ".join(tokens).encode()).hexdigest()
                if key in seen:
                    stats.skipped["duplicate"] += 1
                    continue
                seen.add(key)
                cid = f"{rel.as_posix()}::{qualname}"
                copied = copies.copied_from(shingles(tokens))
                if copied:
                    stats.skipped["looks like requests code"] += 1
                    stats.copies.append(f"{cid} ~ {copied[0]} ({copied[1]:.0%})")
                    continue
                out.append(Candidate(id=cid, package=package, rel_path=rel.as_posix(), qualname=qualname,
                                     start=node.lineno, end=node.end_lineno,
                                     security=any(w in src.lower() for w in SECURITY_HINTS)))
    return out, stats


def pick(candidates: list[Candidate], n: int, seed: int = 7, per_file: int = 2,
         weights: dict[str, int] = PACKAGES) -> list[Candidate]:
    """n candidates, drawing packages by weight and at most `per_file` functions per file.
    The draw is prefix-stable: the first k of pick(n) are pick(k) for every k <= n."""
    rng = random.Random(seed)
    by_package: dict[str, list[Candidate]] = {}
    for c in sorted(candidates, key=lambda c: c.id):
        by_package.setdefault(c.package, []).append(c)
    queues = {}
    for package, items in sorted(by_package.items()):
        rng.shuffle(items)
        queues[package] = deque(items)
    taken: Counter = Counter()
    out: list[Candidate] = []
    while len(out) < n and queues:
        names = sorted(queues)
        package = rng.choices(names, [weights.get(p, 1) for p in names])[0]
        queue = queues[package]
        while queue:
            c = queue.popleft()
            if taken[c.rel_path] < per_file:
                taken[c.rel_path] += 1
                out.append(c)
                break
        if not queue:
            del queues[package]
    return out


if __name__ == "__main__":
    found, st = find_candidates()
    print(f"{len(found)} functions from {st.files} files ({st.functions} seen); "
          f"{sum(c.security for c in found)} mention security words")
    for reason, count in st.skipped.most_common():
        print(f"  skipped {count:5}  {reason}")
    for line in st.copies:
        print(f"  dropped, looks like requests code: {line}")
    for package, count in Counter(c.package for c in found).most_common():
        print(f"  {package:18} {count}")
