"""Make sure no GitHub token sits anywhere it could be committed or shared.

Scans every file in the project except .env (where the token belongs), .venv, .git and data/.
Prints file paths only, never the token. Exit code 1 if anything is wrong.
Run it before every commit:

    .venv\\Scripts\\python scripts\\check_secrets.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", ".git", "data", "__pycache__", ".pytest_cache"}
# Fine-grained tokens (github_pat_...) and classic/OAuth/app tokens (ghp_, gho_, ghu_, ghs_, ghr_)
TOKEN = re.compile(r"github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{30,}")


def files_with_tokens() -> list[Path]:
    found = []
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(folder) / name
            if path == ROOT / ".env":
                continue
            try:
                if TOKEN.search(path.read_text(encoding="utf-8", errors="ignore")):
                    found.append(path.relative_to(ROOT))
            except OSError:
                continue
    return found


def git_ok(*args: str) -> bool:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True).returncode == 0


def main() -> None:
    env = ROOT / ".env"
    has_token = env.exists() and bool(TOKEN.search(env.read_text(encoding="utf-8", errors="ignore")))
    ignored = git_ok("check-ignore", "-q", ".env")
    tracked = git_ok("ls-files", "--error-unmatch", ".env")
    leaks = files_with_tokens()

    print(f".env holds a token:   {has_token}")
    print(f".env ignored by git:  {ignored}")
    print(f".env tracked by git:  {tracked}")
    for path in leaks:
        print(f"TOKEN FOUND in {path}: remove it, then revoke the token on GitHub and make a new one")
    ok = ignored and not tracked and not leaks
    print("No token exposed in the project." if ok else "Problem found, see above.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
