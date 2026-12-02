#!/usr/bin/env python3
"""
Fixer worker — watches for new GitHub issues and attempts auto-fixes.

Modes:
  • Service (default): long-running loop, 15 min poll
  • One-shot (--once): single pass then exit

State persisted to /data/.fixer_state.json (mount at runtime).
"""
import os
import json
import time
import logging
import subprocess
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional
from pathlib import Path

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("fixer")

GITHUB_API = "https://api.github.com"
STATE_PATH = Path(os.getenv("FIXER_STATE_PATH", "/data/.fixer_state.json"))
POLL_SECONDS = int(os.getenv("FIXER_POLL_SECONDS", "900"))  # 15 min


@dataclass
class FixHistoryEntry:
    """Record of a single fix attempt."""
    issue_id: str
    tool: str
    status: str  # "success" | "failed" | "skipped"
    pr_url: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    error: Optional[str] = None


@dataclass
class FixerState:
    """Persisted state for the fixer worker."""
    processed_issue_ids: list[str] = field(default_factory=list)
    fixed_issue_ids: list[str] = field(default_factory=list)
    last_processed: Optional[str] = None
    fix_history: list[FixHistoryEntry] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "processed_issue_ids": self.processed_issue_ids,
            "fixed_issue_ids": self.fixed_issue_ids,
            "last_processed": self.last_processed,
            "fix_history": [asdict(entry) for entry in self.fix_history],
        }

    @classmethod
    def from_json(cls, data: dict) -> "FixerState":
        fix_history = []
        for entry in data.get("fix_history", []):
            fix_history.append(FixHistoryEntry(**entry))
        return cls(
            processed_issue_ids=data.get("processed_issue_ids", []),
            fixed_issue_ids=data.get("fixed_issue_ids", []),
            last_processed=data.get("last_processed"),
            fix_history=fix_history,
        )


def load_state() -> FixerState:
    if STATE_PATH.exists():
        try:
            with STATE_PATH.open() as f:
                return FixerState.from_json(json.load(f))
        except Exception as e:
            log.warning("Failed to load state: %s", e)
    return FixerState()


def save_state(state: FixerState) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(state.to_json(), f, indent=2)
    tmp.replace(STATE_PATH)


def gh_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def get_accessible_repos(token: str) -> list[str]:
    """Fetch all repositories accessible to the authenticated token (owner/repo format)."""
    repos = []
    page = 1
    per_page = 100

    while True:
        url = f"{GITHUB_API}/user/repos"
        params = {
            "per_page": per_page,
            "page": page,
            "sort": "updated",
            "direction": "desc",
            "affiliation": "owner,collaborator,organization_member"
        }
        r = requests.get(url, headers=gh_headers(token), params=params, timeout=30)
        r.raise_for_status()
        data = r.json()

        if not data:
            break

        for repo in data:
            full_name = repo.get("full_name")
            if full_name:
                repos.append(full_name)

        if len(data) < per_page:
            break
        page += 1

    log.info(f"Fetched {len(repos)} accessible repositories from GitHub API")
    return repos


def get_repo_issues(owner: str, repo: str, token: str, state: str = "open") -> list[dict]:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/issues"
    params = {"state": state, "per_page": 100, "sort": "updated", "direction": "desc"}
    r = requests.get(url, headers=gh_headers(token), params=params, timeout=30)
    r.raise_for_status()
    return [i for i in r.json() if "pull_request" not in i]  # exclude PRs


def get_issue_labels(owner: str, repo: str, number: int, token: str) -> list[str]:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/issues/{number}/labels"
    r = requests.get(url, headers=gh_headers(token), timeout=30)
    r.raise_for_status()
    return [l["name"] for l in r.json()]


def add_label(owner: str, repo: str, number: int, label: str, token: str) -> None:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/issues/{number}/labels"
    r = requests.post(url, headers=gh_headers(token), json={"labels": [label]}, timeout=30)
    r.raise_for_status()


def remove_label(owner: str, repo: str, number: int, label: str, token: str) -> None:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/issues/{number}/labels/{label}"
    r = requests.delete(url, headers=gh_headers(token), timeout=30)
    if r.status_code != 404:
        r.raise_for_status()


def create_branch(owner: str, repo: str, branch: str, token: str) -> bool:
    """Create a new branch from default branch."""
    # Get default branch
    url = f"{GITHUB_API}/repos/{owner}/{repo}"
    r = requests.get(url, headers=gh_headers(token), timeout=30)
    r.raise_for_status()
    default_branch = r.json()["default_branch"]

    # Get SHA of default branch
    url = f"{GITHUB_API}/repos/{owner}/{repo}/git/ref/heads/{default_branch}"
    r = requests.get(url, headers=gh_headers(token), timeout=30)
    r.raise_for_status()
    sha = r.json()["object"]["sha"]

    # Create new branch
    url = f"{GITHUB_API}/repos/{owner}/{repo}/git/refs"
    r = requests.post(url, headers=gh_headers(token), json={
        "ref": f"refs/heads/{branch}",
        "sha": sha
    }, timeout=30)
    if r.status_code == 422:
        return False  # branch exists
    r.raise_for_status()
    return True


def get_file_content(owner: str, repo: str, path: str, ref: str, token: str) -> Optional[dict]:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/contents/{path}"
    r = requests.get(url, headers=gh_headers(token), params={"ref": ref}, timeout=30)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def update_file(owner: str, repo: str, path: str, content: str, message: str, branch: str, token: str, sha: Optional[str] = None) -> bool:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/contents/{path}"
    payload = {
        "message": message,
        "content": content,
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(url, headers=gh_headers(token), json=payload, timeout=30)
    if r.status_code == 409:
        return False
    r.raise_for_status()
    return True


def create_pr(owner: str, repo: str, title: str, body: str, head: str, base: str, token: str) -> Optional[str]:
    url = f"{GITHUB_API}/repos/{owner}/{repo}/pulls"
    r = requests.post(url, headers=gh_headers(token), json={
        "title": title,
        "body": body,
        "head": head,
        "base": base,
    }, timeout=30)
    if r.status_code == 422:
        return None
    r.raise_for_status()
    return r.json()["html_url"]


def run_auto_fix(owner: str, repo: str, issue_number: int, issue_title: str, issue_body: str) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Run the auto-fix tool. Returns (success, tool_name, error_message).
    This is a placeholder - replace with actual auto-fix logic.
    """
    # In a real implementation, this would:
    # 1. Clone the repo
    # 2. Run the auto-fix tool (e.g., a code generator, linter fix, etc.)
    # 3. Commit changes
    # 4. Push branch
    # 5. Create PR

    # For now, simulate a fix attempt
    tool = "auto-fix-bot"
    try:
        # Simulate fix logic - in reality this would do actual work
        log.info(f"Running auto-fix for {owner}/{repo}#{issue_number}")

        # Create a branch
        branch = f"fix/issue-{issue_number}-{int(time.time())}"
        token = os.getenv("GITHUB_TOKEN")
        if not token:
            return False, tool, "No GITHUB_TOKEN"

        if not create_branch(owner, repo, branch, token):
            return False, tool, "Branch creation failed"

        # In a real implementation, make changes here and commit
        # For demo, we'll just create a simple PR
        pr_url = create_pr(
            owner, repo,
            title=f"Fix: {issue_title}",
            body=f"Auto-fix for issue #{issue_number}\n\n{issue_body}",
            head=branch,
            base="main",
            token=token
        )

        if pr_url:
            return True, tool, None
        return False, tool, "PR creation failed"

    except Exception as e:
        return False, tool, str(e)


def process_repo_fixes(owner: str, repo: str, token: str, state: FixerState) -> FixerState:
    """Process auto-fixable issues for a single repo."""
    issues = get_repo_issues(owner, repo, token)
    log.info(f"Found {len(issues)} open issues in {owner}/{repo}")

    for issue in issues:
        issue_id = f"{owner}/{repo}#{issue['number']}"

        # Skip already processed
        if issue_id in state.processed_issue_ids:
            continue

        # Check for auto-fixable label
        labels = get_issue_labels(owner, repo, issue["number"], token)
        if "auto-fixable" not in labels:
            state.processed_issue_ids.append(issue_id)
            continue

        log.info(f"Attempting auto-fix for {issue_id}: {issue['title']}")

        # Attempt fix
        success, tool, error = run_auto_fix(owner, repo, issue["number"], issue["title"], issue["body"] or "")

        # Record fix attempt in history
        fix_entry = FixHistoryEntry(
            issue_id=issue_id,
            tool=tool,
            status="success" if success else "failed",
            pr_url=None,  # Would be set if PR created
            error=error
        )
        state.fix_history.append(fix_entry)

        if success:
            state.fixed_issue_ids.append(issue_id)
            log.info(f"Successfully fixed {issue_id}")
            # Remove auto-fixable label, add fixed label
            remove_label(owner, repo, issue["number"], "auto-fixable", token)
            add_label(owner, repo, issue["number"], "fixed-by-bot", token)
        else:
            log.warning(f"Failed to fix {issue_id}: {error}")
            # Could add a "fix-failed" label here

        state.processed_issue_ids.append(issue_id)
        state.last_processed = datetime.utcnow().isoformat() + "Z"
        save_state(state)

    return state


def main(once: bool = False) -> None:
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        log.error("GITHUB_TOKEN not set")
        return

    # Get repos to watch (from env or auto-discover)
    repos_env = os.getenv("FIXER_REPOS", "").strip()
    if repos_env:
        repos = [r.strip() for r in repos_env.split(",") if r.strip()]
        log.info(f"Watching repos from FIXER_REPOS: {repos}")
    else:
        log.info("FIXER_REPOS not set, discovering all accessible repositories...")
        repos = get_accessible_repos(token)
        if not repos:
            log.error("No accessible repositories found")
            return
        log.info(f"Watching {len(repos)} discovered repos")

    state = load_state()
    log.info(f"Loaded state: {len(state.processed_issue_ids)} processed, {len(state.fixed_issue_ids)} fixed, {len(state.fix_history)} history entries")

    while True:
        for repo_spec in repos:
            try:
                owner, repo = repo_spec.split("/")
                state = process_repo_fixes(owner, repo, token, state)
            except Exception as e:
                log.error(f"Error processing {repo_spec}: {e}")

        if once:
            break

        log.info(f"Sleeping {POLL_SECONDS}s...")
        time.sleep(POLL_SECONDS)

    save_state(state)
    log.info("Done")


if __name__ == "__main__":
    import sys
    main(once="--once" in sys.argv)
