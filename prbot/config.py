"""Settings, read from .env in the project folder (see .env.example).

The token never appears in a printout: the dataclass leaves it out of its repr, so even a
traceback or a debug print of Settings can't show it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"  # git-ignored: the SQLite databases and the local copy of the demo repo
DB_PATH = DATA_DIR / "prbot.sqlite"
INDEX_PATH = DATA_DIR / "index.sqlite"  # the code index for RAG
REPO_DIR = DATA_DIR / "repo"  # local copy of the repo's main branch, for indexing


@dataclass(frozen=True)
class Settings:
    github_repo: str  # "owner/name"
    ollama_url: str
    model: str
    num_ctx: int
    embed_model: str
    github_token: str = field(repr=False)


def load_settings(require_github: bool = True) -> Settings:
    load_dotenv(ROOT / ".env")
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPO", "").strip()
    if require_github and not (token and repo):
        raise SystemExit("Set GITHUB_TOKEN and GITHUB_REPO in .env first (see .env.example).")
    return Settings(
        github_repo=repo,
        ollama_url=os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/"),
        model=os.getenv("REVIEW_MODEL", "qwen3.5:4b"),  # bake-off leader so far (DECISIONS.md D4)
        num_ctx=int(os.getenv("REVIEW_NUM_CTX", "8192")),
        embed_model=os.getenv("EMBED_MODEL", "qwen3-embedding:0.6b"),
        github_token=token,
    )
