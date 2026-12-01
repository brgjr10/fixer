"""GitHub client for creating PRs and issues."""

from __future__ import annotations

import base64
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests


logger = logging.getLogger(__name__)


@dataclass
class GitHubClient:
    """Client for GitHub API operations."""

    token: str
    owner: str
    repo: str
    api_base: str = "https://api.github.com"
    max_retries: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    timeout: int = 30

    def __post_init__(self):
        self.headers = {
            "Authorization": f"token {self.token}",
            "Accept": "application/vnd.github.v3+json",
        }

    def _request(self, method: str, endpoint: str, **kwargs) -> dict[str, Any]:
        """Make a GitHub API request with retry logic and rate limiting handling."""
        url = f"{self.api_base}{endpoint}"

        # Set default timeout if not provided
        if "timeout" not in kwargs:
            kwargs["timeout"] = self.timeout

        last_exception = None

        for attempt in range(self.max_retries + 1):
            try:
                response = requests.request(method, url, headers=self.headers, **kwargs)

                # Handle rate limiting
                if response.status_code == 403:
                    # Check if it's a rate limit error
                    if "X-RateLimit-Remaining" in response.headers:
                        remaining = int(response.headers.get("X-RateLimit-Remaining", 0))
                        if remaining == 0:
                            reset_time = int(response.headers.get("X-RateLimit-Reset", 0))
                            wait_time = max(reset_time - int(time.time()), 0) + 1
                            wait_time = min(wait_time, self.max_delay)
                            if attempt < self.max_retries:
                                logger.warning(f"Rate limited, waiting {wait_time}s before retry")
                                time.sleep(wait_time)
                                continue

                response.raise_for_status()
                return response.json() if response.content else {}

            except requests.HTTPError as e:
                last_exception = e
                if e.response.status_code >= 500:
                    # Server error, retry
                    if attempt < self.max_retries:
                        delay = min(self.base_delay * (2 ** attempt), self.max_delay)
                        logger.warning(f"Server error {e.response.status_code}, retrying in {delay}s")
                        time.sleep(delay)
                        continue
                elif e.response.status_code == 403 and "rate limit" in str(e).lower():
                    # Rate limit
                    if attempt < self.max_retries:
                        reset_time = int(e.response.headers.get("X-RateLimit-Reset", 0))
                        wait_time = max(reset_time - int(time.time()), 0) + 1
                        wait_time = min(wait_time, self.max_delay)
                        logger.warning(f"Rate limited, waiting {wait_time}s before retry")
                        time.sleep(wait_time)
                        continue
                # Don't retry client errors (4xx except rate limit)
                raise
            except (requests.Timeout, requests.ConnectionError) as e:
                last_exception = e
                if attempt < self.max_retries:
                    delay = min(self.base_delay * (2 ** attempt), self.max_delay)
                    logger.warning(f"Request failed ({type(e).__name__}), retrying in {delay}s")
                    time.sleep(delay)
                    continue
            except Exception as e:
                last_exception = e
                if attempt < self.max_retries:
                    delay = min(self.base_delay * (2 ** attempt), self.max_delay)
                    logger.warning(f"Request failed ({type(e).__name__}), retrying in {delay}s")
                    time.sleep(delay)
                    continue

        # All retries exhausted
        raise last_exception

    def get_default_branch(self) -> str:
        """Get the default branch of the repository from GitHub API."""
        repo_info = self._request("GET", f"/repos/{self.owner}/{self.repo}")
        return repo_info.get("default_branch", "main")

    def create_branch(self, branch_name: str, base_branch: str = "main") -> dict[str, Any]:
        """Create a new branch from base branch."""
        base_ref = self._request("GET", f"/repos/{self.owner}/{self.repo}/git/ref/heads/{base_branch}")
        base_sha = base_ref["object"]["sha"]

        return self._request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/git/refs",
            json={"ref": f"refs/heads/{branch_name}", "sha": base_sha},
        )

    def get_file_content(self, path: str, branch: str = "main") -> dict[str, Any] | None:
        """Get file content from repository."""
        try:
            return self._request("GET", f"/repos/{self.owner}/{self.repo}/contents/{path}", params={"ref": branch})
        except requests.HTTPError as e:
            if e.response.status_code == 404:
                return None
            raise

    def update_file(
        self,
        path: str,
        content: str,
        message: str,
        branch: str,
        sha: str | None = None,
    ) -> dict[str, Any]:
        """Update or create a file."""
        data = {
            "message": message,
            "content": base64.b64encode(content.encode()).decode(),
            "branch": branch,
        }
        if sha:
            data["sha"] = sha

        return self._request("PUT", f"/repos/{self.owner}/{self.repo}/contents/{path}", json=data)

    def create_pull_request(
        self,
        title: str,
        body: str,
        head: str,
        base: str = "main",
        labels: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a pull request."""
        data = {
            "title": title,
            "body": body,
            "head": head,
            "base": base,
        }
        if labels:
            data["labels"] = labels

        return self._request("POST", f"/repos/{self.owner}/{self.repo}/pulls", json=data)

    def add_labels_to_pr(self, pr_number: int, labels: list[str]) -> dict[str, Any]:
        """Add labels to a PR."""
        return self._request(
            "POST",
            f"/repos/{self.owner}/{self.repo}/issues/{pr_number}/labels",
            json={"labels": labels},
        )

    def list_pull_requests(
        self,
        state: str = "open",
        head: str | None = None,
        base: str | None = None,
        per_page: int = 100,
    ) -> list[dict[str, Any]]:
        """List pull requests with optional filters."""
        params = {"state": state, "per_page": per_page}
        if head:
            params["head"] = head
        if base:
            params["base"] = base

        results = []
        page = 1
        while True:
            params["page"] = page
            prs = self._request("GET", f"/repos/{self.owner}/{self.repo}/pulls", params=params)
            if not prs:
                break
            results.extend(prs)
            if len(prs) < per_page:
                break
            page += 1
        return results

    def find_existing_fixer_pr(self, branch_prefix: str, issue_ids: list[str], base_branch: str = "main") -> dict[str, Any] | None:
        """Find an existing open PR from the fixer for the same issues.

        Args:
            branch_prefix: The branch prefix used by the fixer (e.g., "fixer/")
            issue_ids: List of issue IDs that would be fixed in the PR
            base_branch: The base branch to filter PRs by

        Returns:
            Existing PR dict if found, None otherwise
        """
        try:
            # List all open PRs from the fixer (branch starts with prefix)
            all_prs = self.list_pull_requests(state="open", base=base_branch)

            for pr in all_prs:
                head_ref = pr.get("head", {}).get("ref", "")
                if head_ref.startswith(branch_prefix):
                    # Check if this PR addresses the same issues
                    # We can match by looking at the PR body for issue IDs
                    pr_body = pr.get("body", "")
                    # Check if all issue IDs are mentioned in the PR body
                    matches = all(issue_id in pr_body for issue_id in issue_ids)
                    if matches and issue_ids:
                        return pr
            return None
        except Exception as e:
            logger.warning(f"Failed to check for existing PRs: {e}")
            return None

    def create_pr_for_fixes(
        self,
        branch_name: str,
        fixes: list[dict[str, Any]],
        base_branch: str = "main",
    ) -> dict[str, Any]:
        """Create a PR with automated fixes."""
        title = f"Auto-fix: {len(fixes)} issues from linters"
        body = self._generate_pr_body(fixes)

        return self.create_pull_request(
            title=title,
            body=body,
            head=branch_name,
            base=base_branch,
            labels=["automated", "bugfix"],
        )

    def _generate_pr_body(self, fixes: list[dict[str, Any]]) -> str:
        """Generate PR body from fixes."""
        lines = [
            "## Automated Bug Fixes",
            "",
            "This PR contains automated fixes from the following linters:",
            "",
        ]

        by_tool: dict[str, list] = {}
        for fix in fixes:
            tool = fix.get("tool", "unknown")
            by_tool.setdefault(tool, []).append(fix)

        for tool, tool_fixes in by_tool.items():
            lines.append(f"### {tool} ({len(tool_fixes)} fixes)")
            for fix in tool_fixes[:10]:
                lines.append(f"- `{fix.get('file', '?')}`:{fix.get('line', '?')} - {fix.get('message', '')}")
            if len(tool_fixes) > 10:
                lines.append(f"- ... and {len(tool_fixes) - 10} more")
            lines.append("")

        lines.extend([
            "",
            "---",
            "*This PR was created automatically by Bug Hunter.*",
        ])

        return "\n".join(lines)

    @classmethod
    def from_env(cls, repo: str | None = None) -> GitHubClient | None:
        """Create client from environment variables."""
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        owner = os.environ.get("GITHUB_OWNER")

        if not token or not owner:
            return None

        if repo is None:
            repo = os.environ.get("GITHUB_REPO", "")

        return cls(token=token, owner=owner, repo=repo)
