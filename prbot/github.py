"""A tiny GitHub REST client: only the calls the bot needs, as plain HTTP requests (DECISIONS.md D8).

Errors show GitHub's message and the path, never the request headers, because they hold the token.
"""

from __future__ import annotations

import base64

import httpx

API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # the HTTP status, e.g. 404 for a file that doesn't exist


class GitHub:
    def __init__(self, repo: str, token: str = ""):
        self.repo = repo
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "pr-review-bot"}
        if token:  # public repos can be read without one
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(base_url=API, headers=headers, timeout=30)

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        r = self._http.request(method, path, **kwargs)
        if r.status_code >= 400:
            raise GitHubError(f"GitHub {method} {path} -> HTTP {r.status_code}: {r.text[:500]}", r.status_code)
        return r

    # Pull requests -------------------------------------------------------------------------
    def pull(self, number: int) -> dict:
        return self._send("GET", f"/repos/{self.repo}/pulls/{number}").json()

    def pull_diff(self, number: int) -> str:
        """The PR's unified diff, as `git diff` would print it."""
        r = self._send("GET", f"/repos/{self.repo}/pulls/{number}",
                       headers={"Accept": "application/vnd.github.diff"})
        return r.text

    def open_pulls(self) -> list[dict]:
        return self._send("GET", f"/repos/{self.repo}/pulls", params={"state": "open", "per_page": 100}).json()

    def open_pulls_if_changed(self, etag: str | None) -> tuple[list[dict] | None, str | None]:
        """Open PRs, or None if nothing changed since `etag`.

        GitHub tags every answer with an ETag. Sending it back as If-None-Match gets
        "304 Not Modified" when nothing changed, and 304s don't count against the rate limit.
        """
        headers = {"If-None-Match": etag} if etag else {}
        r = self._http.get(f"/repos/{self.repo}/pulls", params={"state": "open", "per_page": 100}, headers=headers)
        if r.status_code == 304:
            return None, etag
        if r.status_code >= 400:
            raise GitHubError(f"GitHub GET /repos/{self.repo}/pulls -> HTTP {r.status_code}: {r.text[:500]}",
                              r.status_code)
        return r.json(), r.headers.get("etag")

    def reviews(self, number: int) -> list[dict]:
        """Reviews already posted on a PR (by anyone)."""
        return self._send("GET", f"/repos/{self.repo}/pulls/{number}/reviews", params={"per_page": 100}).json()

    def create_pull(self, title: str, body: str, head: str, base: str) -> dict:
        payload = {"title": title, "body": body, "head": head, "base": base}
        return self._send("POST", f"/repos/{self.repo}/pulls", json=payload).json()

    def create_review(self, number: int, commit_id: str, body: str, comments: list[dict]) -> dict:
        """Post one review holding every inline comment: one notification instead of one per comment.

        `commit_id` pins the review to the commit we actually reviewed, so the line numbers
        stay right even if someone pushes while the model is working.
        """
        payload = {"commit_id": commit_id, "event": "COMMENT", "body": body, "comments": comments}
        return self._send("POST", f"/repos/{self.repo}/pulls/{number}/reviews", json=payload).json()

    # Branches and files: planting demo bugs now, applying approved fixes in Phase 3 ------------
    def repo_info(self) -> dict:
        return self._send("GET", f"/repos/{self.repo}").json()

    def branch_sha(self, branch: str) -> str:
        return self._send("GET", f"/repos/{self.repo}/git/ref/heads/{branch}").json()["object"]["sha"]

    def branch_exists(self, branch: str) -> bool:
        return self._http.get(f"/repos/{self.repo}/git/ref/heads/{branch}").status_code == 200

    def create_branch(self, name: str, from_sha: str) -> None:
        self._send("POST", f"/repos/{self.repo}/git/refs", json={"ref": f"refs/heads/{name}", "sha": from_sha})

    def get_file(self, path: str, ref: str) -> tuple[str, str]:
        """(text, blob_sha) of one file on a branch."""
        data = self._send("GET", f"/repos/{self.repo}/contents/{path}", params={"ref": ref}).json()
        return base64.b64decode(data["content"]).decode("utf-8"), data["sha"]

    def put_file(self, path: str, branch: str, text: str, blob_sha: str, message: str) -> dict:
        """Commit a new version of one file to a branch."""
        payload = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            "sha": blob_sha,
            "branch": branch,
        }
        return self._send("PUT", f"/repos/{self.repo}/contents/{path}", json=payload).json()
