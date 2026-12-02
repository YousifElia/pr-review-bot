"""RAG over the repository: index the code once, then fetch related code for every review.

Indexing (python -m prbot index):
  - walk the Python files of the local copy of the repo (data/repo, the main branch)
  - cut each file into chunks with Python's ast module: every function, every method, and every
    class header (the class line, docstring and attributes, without the methods)
  - embed every chunk with qwen3-embedding: 1,024 numbers that capture what the code means
  - store text, line range, names and vectors in data/index.sqlite, next to an FTS5 full-text
    index for keyword search

Retrieval for one changed file (Retriever.context_for), in priority order:
  1. the code around the change: the whole function or method each hunk sits in. A diff shows
     only 3 lines of context, so docstrings and the rest of the logic are usually hidden.
  2. definitions of the functions and classes the changed lines use, and code that calls the
     changed function (exact name lookup)
  3. chunks with similar meaning (cosine similarity, brute force over all vectors with numpy)
  4. chunks that share rare words with the change (SQLite FTS5, ranked by BM25)
  Lists 2-4 are merged with reciprocal rank fusion, then added until the token budget is used.
"""

from __future__ import annotations

import ast
import builtins
import keyword
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import numpy as np

from .diff import FileDiff

CHARS_PER_TOKEN = 3.5
# Room for related code in each review prompt (the window is 8,192 tokens). 800 tokens of focused
# context beat 2,000 tokens of everything-related in bakeoff/results/rag-2026-12-01_2222.md.
CONTEXT_TOKENS = 800
RRF_K = 60  # the usual constant for reciprocal rank fusion
EMBED_TASK = ("Given a code change from a pull request, retrieve the code it calls, "
              "the code that calls it, and code it depends on")

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
NOT_NAMES = set(keyword.kwlist) | set(dir(builtins)) | {"self", "cls", "args", "kwargs"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    kind TEXT NOT NULL,          -- function, method, class
    name TEXT NOT NULL,          -- should_strip_auth
    qualname TEXT NOT NULL,      -- SessionRedirectMixin.should_strip_auth
    text TEXT NOT NULL,
    vector BLOB NOT NULL         -- float32, length 1, so a dot product is the cosine similarity
);
-- tokenchars '_' keeps identifiers such as merge_setting whole
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(qualname, text, tokenize = "unicode61 tokenchars '_'");
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass
class Chunk:
    path: str
    start: int
    end: int
    kind: str
    name: str
    qualname: str
    text: str
    id: int | None = None


def _first_line(node: ast.AST) -> int:
    """Where a definition starts, counting its decorators."""
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def chunk_source(path: str, source: str) -> list[Chunk]:
    """Functions, methods and class headers of one Python file."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()

    def text(start: int, end: int) -> str:
        return "\n".join(lines[start - 1:end])

    chunks = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = _first_line(node)
            chunks.append(Chunk(path, start, node.end_lineno, "function", node.name, node.name,
                                text(start, node.end_lineno)))
        elif isinstance(node, ast.ClassDef):
            methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            start = _first_line(node)
            header_end = min(_first_line(m) for m in methods) - 1 if methods else node.end_lineno
            chunks.append(Chunk(path, start, header_end, "class", node.name, node.name, text(start, header_end).rstrip()))
            for m in methods:
                m_start = _first_line(m)
                chunks.append(Chunk(path, m_start, m.end_lineno, "method", m.name, f"{node.name}.{m.name}",
                                    text(m_start, m.end_lineno)))
    return chunks


def identifiers(text: str) -> list[str]:
    """Names in some code, minus keywords, builtins and comments, in order of appearance."""
    seen: dict[str, None] = {}
    for line in text.splitlines():
        code = line.split("#", 1)[0]
        for word in IDENTIFIER.findall(code):
            if len(word) >= 3 and word not in NOT_NAMES:
                seen.setdefault(word, None)
    return list(seen)


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[int]:
    """Reciprocal rank fusion: each list gives 1/(k + rank) to its items; sum and sort.
    Something ranked high by any one method rises, without comparing incompatible scores."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores, key=lambda item: scores[item], reverse=True)


class OllamaEmbedder:
    """Turns text into unit-length vectors with an Ollama embedding model."""

    def __init__(self, url: str, model: str):
        self.model = model
        self._http = httpx.Client(base_url=url, timeout=httpx.Timeout(600.0, connect=10.0))

    def __call__(self, texts: list[str], query: bool = False) -> np.ndarray:
        if query:  # Qwen3-Embedding works best when a query says what it is looking for
            texts = [f"Instruct: {EMBED_TASK}\nQuery: {t}" for t in texts]
        vectors = []
        for i in range(0, len(texts), 32):
            r = self._http.post("/api/embed", json={"model": self.model, "input": [t[:6000] for t in texts[i:i + 32]]})
            if r.status_code >= 400:
                raise RuntimeError(f"Ollama embed HTTP {r.status_code}: {r.text[:300]}")
            vectors.extend(r.json()["embeddings"])
        matrix = np.asarray(vectors, dtype=np.float32)
        return matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9, None)


class CodeIndex:
    def __init__(self, path: Path, embed: Callable[..., np.ndarray]):
        self.path = Path(path)
        self.embed = embed
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)
        self._matrix: tuple[np.ndarray, np.ndarray] | None = None  # (ids, vectors), loaded on first search

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # Building ------------------------------------------------------------------------------
    def build(self, repo_dir: Path, commit: str, folders: tuple[str, ...] = ("src",)) -> tuple[int, int]:
        """(Re)index every Python file under the given folders. Returns (files, chunks)."""
        repo_dir = Path(repo_dir)
        files = sorted(f for folder in folders for f in (repo_dir / folder).rglob("*.py"))
        chunks = []
        for f in files:
            chunks += chunk_source(f.relative_to(repo_dir).as_posix(), f.read_text(encoding="utf-8", errors="replace"))
        vectors = self.embed([f"{c.path} {c.qualname}\n{c.text}" for c in chunks])
        with self._connect() as db:
            db.execute("DELETE FROM chunks")
            db.execute("DELETE FROM chunks_fts")
            for c, v in zip(chunks, vectors):
                cur = db.execute(
                    "INSERT INTO chunks (path, start_line, end_line, kind, name, qualname, text, vector) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (c.path, c.start, c.end, c.kind, c.name, c.qualname, c.text, v.astype(np.float32).tobytes()))
                db.execute("INSERT INTO chunks_fts (rowid, qualname, text) VALUES (?, ?, ?)",
                           (cur.lastrowid, c.qualname, c.text))
            db.execute("INSERT INTO meta (key, value) VALUES ('commit', ?) "
                       "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (commit,))
        self._matrix = None
        return len(files), len(chunks)

    def indexed_commit(self) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'commit'").fetchone()
        return row["value"] if row else None

    def count(self) -> int:
        with self._connect() as db:
            return db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    # Looking things up -----------------------------------------------------------------------
    @staticmethod
    def _chunk(row: sqlite3.Row) -> Chunk:
        return Chunk(row["path"], row["start_line"], row["end_line"], row["kind"], row["name"],
                     row["qualname"], row["text"], row["id"])

    def get(self, ids: list[int]) -> list[Chunk]:
        if not ids:
            return []
        with self._connect() as db:
            rows = db.execute(f"SELECT * FROM chunks WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
        by_id = {r["id"]: self._chunk(r) for r in rows}
        return [by_id[i] for i in ids if i in by_id]

    def enclosing(self, path: str, line: int) -> Chunk | None:
        """The smallest chunk of this file that contains the line (a method beats its class)."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM chunks WHERE path = ? AND start_line <= ? AND end_line >= ? "
                             "ORDER BY end_line - start_line LIMIT 1", (path, line, line)).fetchone()
        return self._chunk(row) if row else None

    def by_name(self, names: list[str]) -> list[int]:
        """Definitions of these names."""
        if not names:
            return []
        with self._connect() as db:
            rows = db.execute(f"SELECT id FROM chunks WHERE name IN ({','.join('?' * len(names))})", names).fetchall()
        return [r["id"] for r in rows]

    def keyword_search(self, words: list[str], k: int = 8) -> list[int]:
        """Chunks containing any of the words, best BM25 score first (rare words weigh more)."""
        if not words:
            return []
        query = " OR ".join(f'"{w}"' for w in words[:30])
        with self._connect() as db:
            rows = db.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
                              (query, k)).fetchall()
        return [r["rowid"] for r in rows]

    def vector_search(self, query_vector: np.ndarray, k: int = 8) -> list[int]:
        """Nearest chunks by cosine similarity. A few hundred vectors: one matrix product, no index."""
        if self._matrix is None:
            with self._connect() as db:
                rows = db.execute("SELECT id, vector FROM chunks ORDER BY id").fetchall()
            if not rows:
                return []
            self._matrix = (np.array([r["id"] for r in rows]),
                            np.stack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows]))
        ids, vectors = self._matrix
        scores = vectors @ query_vector
        return [int(ids[i]) for i in np.argsort(-scores)[:k]]

    def search(self, query: str, k: int = 5) -> list[Chunk]:
        """Hybrid search for the chatbot: by name, by keywords and by meaning, fused."""
        words = identifiers(query) or query.split()
        ranking = rrf([self.by_name(words), self.keyword_search(words), self.vector_search(self.embed([query], query=True)[0])])
        return self.get(ranking[:k])


class Retriever:
    """mode="full": the whole function around each change, plus definitions, callers, similar code
    and keyword matches, fused. mode="focused": only the part of the function around the change,
    plus definitions of what it calls and code that calls it (no similarity or keyword search)."""

    def __init__(self, index: CodeIndex, budget_tokens: int = CONTEXT_TOKENS, mode: str = "focused"):
        self.index = index
        self.budget_tokens = budget_tokens
        self.mode = mode

    def gather(self, fd: FileDiff, k: int = 8) -> tuple[list[tuple[Chunk, int]], list[Chunk]]:
        """([(chunk around a change, old line of the change)], other related chunks in fused order)."""
        # 1. Around the change. The index holds the main branch, so look up old-file line numbers.
        around: list[tuple[Chunk, int]] = []
        for hunk in fd.hunks:
            anchor = None
            for ln in hunk.lines:
                if ln.old_line is not None:
                    anchor = ln.old_line
                if ln.kind != " " and anchor is not None:
                    break
            chunk = self.index.enclosing(fd.path, anchor) if anchor else None
            if chunk and all(c.id != chunk.id for c, _ in around):
                around.append((chunk, anchor))

        # 2-4. Ranked lists, fused.
        changed = "\n".join(ln.text for h in fd.hunks for ln in h.lines if ln.kind != " ")
        words = identifiers(changed)
        definitions = self.index.by_name(words)
        callers = [i for chunk, _ in around for i in self.index.keyword_search([chunk.name], k) if i != chunk.id]
        if self.mode == "focused":
            rankings = [definitions, callers]
        else:
            query = "\n".join([*(h.header for h in fd.hunks), changed])
            meaning = self.index.vector_search(self.index.embed([query], query=True)[0], k)
            rankings = [definitions + callers, meaning, self.index.keyword_search(words, k)]
        skip = {c.id for c, _ in around}
        others = [i for i in rrf(rankings) if i not in skip][:k]
        return around, self.index.get(others)

    def context_for(self, fd: FileDiff) -> tuple[str, list[str]]:
        """Related code as prompt text, within the token budget, plus the names used."""
        around, others = self.gather(fd)
        anchors = {c.id: line for c, line in around}
        blocks: list[str] = []
        names: list[str] = []
        used = 0.0
        for chunk in [c for c, _ in around] + others:
            if chunk.qualname in names:  # e.g. typing @overload stubs share one name; show it once
                continue
            if self.mode == "focused" and chunk.id in anchors:
                chunk = _excerpt(chunk, anchors[chunk.id])
            block = _render(chunk)
            cost = len(block) / CHARS_PER_TOKEN
            if used + cost > self.budget_tokens:
                if chunk.id in anchors and not blocks:  # always show the changed function, trimmed if needed
                    block = _render(chunk, max_chars=int(self.budget_tokens * CHARS_PER_TOKEN))
                    cost = len(block) / CHARS_PER_TOKEN
                else:
                    continue
            blocks.append(block)
            names.append(chunk.qualname)
            used += cost
        return "\n\n".join(blocks), names


def _excerpt(chunk: Chunk, anchor: int, head: int = 12, radius: int = 12) -> Chunk:
    """A long function cut down to its first lines (signature and docstring) plus the lines
    around the change, with '...' where lines were left out."""
    lines = chunk.text.splitlines()
    if len(lines) <= head + 2 * radius + 4:
        return chunk
    at = anchor - chunk.start
    lo, hi = max(head, at - radius), min(len(lines), at + radius + 1)
    kept = lines[:head] + (["    ..."] if lo > head else []) + lines[lo:hi] + (["    ..."] if hi < len(lines) else [])
    return Chunk(chunk.path, chunk.start, chunk.end, chunk.kind, chunk.name, chunk.qualname, "\n".join(kept), chunk.id)


def _render(chunk: Chunk, max_chars: int | None = None) -> str:
    text = chunk.text
    if max_chars and len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n    ..."
    return f"### {chunk.path}, lines {chunk.start}-{chunk.end}: {chunk.qualname}\n```python\n{text}\n```"
