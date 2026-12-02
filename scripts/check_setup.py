"""Check that this machine is ready: Ollama, the models, .env, and the GitHub token.

Run from the project folder:
    .venv\\Scripts\\python scripts\\check_setup.py

It never prints the token. Write access (posting reviews, committing fixes) is tested in Phase 1.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_MODELS = ["qwen3:8b", "qwen3-embedding:0.6b"]


def ok(msg: str) -> None:
    print(f"  OK   {msg}")


def fix(msg: str) -> None:
    print(f"  FIX  {msg}")


def check_ollama(url: str) -> bool:
    print("Ollama")
    try:
        version = httpx.get(f"{url}/api/version", timeout=5).json().get("version")
    except httpx.HTTPError:
        fix(f"not answering at {url}: start the Ollama app")
        return False
    ok(f"running, version {version}")
    installed = {m["name"] for m in httpx.get(f"{url}/api/tags", timeout=10).json().get("models", [])}
    all_there = True
    for model in REQUIRED_MODELS:
        if model in installed:
            ok(f"model {model}")
        else:
            fix(f"model {model} missing: run  ollama pull {model}")
            all_there = False
    return all_there


def check_github() -> bool:
    print("GitHub")
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPO", "").strip()
    if not token or not repo:
        fix("set both GITHUB_TOKEN and GITHUB_REPO in .env")
        return False
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=15) as gh:
        r = gh.get(f"/repos/{repo}")
        if r.status_code == 401:
            fix("GitHub rejected the token (401): check it was copied completely and hasn't expired")
            return False
        if r.status_code == 404:
            fix(f"can't see {repo}: check GITHUB_REPO and that the token has access to this repo")
            return False
        r.raise_for_status()
        info = r.json()
        visibility = "private" if info["private"] else "public"
        ok(f"repo {info['full_name']} ({visibility}, default branch {info['default_branch']}, {info['size']:,} KB)")
        pulls = gh.get(f"/repos/{repo}/pulls", params={"state": "all", "per_page": 1})
        if pulls.status_code != 200:
            fix(f"token can't read pull requests (HTTP {pulls.status_code}): give it 'Pull requests: Read and write'")
            return False
        ok("token can read pull requests")
        ok(f"GitHub API calls left this hour: {r.headers.get('x-ratelimit-remaining', '?')}")
    return True


def main() -> None:
    load_dotenv(ROOT / ".env")
    url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    results = [check_ollama(url), check_github()]
    print("\nAll set." if all(results) else "\nFix the items marked FIX, then run this again.")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
