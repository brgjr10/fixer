"""End-to-end tests for the PR-creation flow in :mod:`worker`.

``worker.process_repo_fixes`` clones a repository, runs the real
:class:`~bug_hunter.auto_fix.AutoFixer` against it, and -- when a tool
actually rewrote files -- creates a branch, commits the fixed files and opens
a pull request through :class:`~bug_hunter.github_client.GitHubClient`.

These tests keep the *real* auto-fixer (ruff) and the *real* git clone step
(redirected to a local sample repo) but replace the GitHub API client with a
recording fake.  That lets us assert, deterministically and without touching
GitHub, that the fixes are applied **and** that a PR "would be created" with
the expected branch, commits and fix metadata.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import worker
from bug_hunter.config import RepoConfig
from bug_hunter.models import CodeIssue, IssueStatus, RepoState, Severity

from conftest import requires_tool

_REAL_RUN = subprocess.run


class FakeGitHubClient:
    """Records the GitHub API calls the worker makes."""

    instances: list["FakeGitHubClient"] = []

    #: When set, ``find_existing_fixer_pr`` returns this dict (dedup path).
    existing_pr: dict | None = None

    def __init__(self, token=None, owner=None, repo=None, **kwargs):
        self.token = token
        self.owner = owner
        self.repo = repo
        self.created_branches: list[tuple[str, str]] = []
        self.updated_files: list[dict] = []
        self.prs_created: list[dict] = []
        FakeGitHubClient.instances.append(self)

    def find_existing_fixer_pr(self, branch_prefix, issue_ids, base_branch="main"):
        return FakeGitHubClient.existing_pr

    def create_branch(self, branch_name, base_branch="main"):
        self.created_branches.append((branch_name, base_branch))
        return {"ref": f"refs/heads/{branch_name}"}

    def get_file_content(self, path, branch="main"):
        return None

    def update_file(self, path, content, message, branch, sha=None):
        self.updated_files.append(
            {"path": path, "content": content, "message": message, "branch": branch, "sha": sha}
        )
        return {"content": {"sha": "deadbeef"}}

    def create_pr_for_fixes(self, branch_name, fixes, base_branch="main"):
        pr = {"number": 42, "html_url": "https://github.com/test/sample/pull/42"}
        self.prs_created.append({"branch": branch_name, "fixes": fixes, "base": base_branch})
        return pr


@pytest.fixture(autouse=True)
def _reset_fake():
    FakeGitHubClient.instances = []
    FakeGitHubClient.existing_pr = None
    yield
    FakeGitHubClient.instances = []
    FakeGitHubClient.existing_pr = None


def _patch_clone(monkeypatch, sample_repo: Path):
    """Redirect ``git clone`` to copy *sample_repo* instead of hitting GitHub."""

    def fake_run(args, *a, **kw):
        if isinstance(args, (list, tuple)) and list(args[:2]) == ["git", "clone"]:
            dest = Path(args[-1])
            import shutil

            shutil.copytree(sample_repo, dest)
            return subprocess.CompletedProcess(args, 0, b"", b"")
        return _REAL_RUN(args, *a, **kw)

    monkeypatch.setattr(worker.subprocess, "run", fake_run)


def _ruff_issue() -> CodeIssue:
    return CodeIssue(
        id="ruff:sample.py:1",
        file_path="sample.py",
        line_number=1,
        column=0,
        severity=Severity.MEDIUM,
        message="unused import",
        rule_id="F401",
        tool="ruff",
        status=IssueStatus.OPEN,
        fix_available=True,
    )


def _repo_config() -> RepoConfig:
    return RepoConfig(path="test/sample", name="sample", default_branch="main", branch_prefix="fixer/")


@requires_tool("ruff")
def test_process_repo_fixes_creates_pr(sample_ruff_repo: Path, monkeypatch):
    _patch_clone(monkeypatch, sample_ruff_repo)
    monkeypatch.setattr(worker, "GitHubClient", FakeGitHubClient)

    repo_state = RepoState(path="test/sample", name="sample", issues=[_ruff_issue()])
    fixer_state = worker.FixerState()

    results = worker.process_repo_fixes(_repo_config(), repo_state, "tok", fixer_state)

    # The fixer ran and reported a successful ruff fix.
    assert len(results) == 1
    assert results[0].success is True
    assert results[0].issues_fixed == 1
    assert "sample.py" in results[0].modified_files

    # A branch was created from the default branch.
    fake = FakeGitHubClient.instances[-1]
    assert len(fake.created_branches) == 1
    branch_name, base = fake.created_branches[0]
    assert branch_name.startswith("fixer/")
    assert base == "main"

    # The fixed file was committed to the branch with the corrected content.
    assert len(fake.updated_files) == 1
    committed = fake.updated_files[0]
    assert committed["path"] == "sample.py"
    assert committed["branch"] == branch_name
    assert "import os" not in committed["content"]

    # A PR was created carrying the fix metadata.
    assert len(fake.prs_created) == 1
    pr = fake.prs_created[0]
    assert pr["branch"] == branch_name
    assert pr["base"] == "main"
    assert pr["fixes"][0]["tool"] == "ruff"
    assert pr["fixes"][0]["issue_id"] == "ruff:sample.py:1"

    # The issue is now tracked as fixed so it will not be re-processed.
    assert "ruff:sample.py:1" in fixer_state.fixed_issue_ids


@requires_tool("ruff")
def test_process_repo_fixes_skips_when_pr_exists(sample_ruff_repo: Path, monkeypatch):
    _patch_clone(monkeypatch, sample_ruff_repo)
    monkeypatch.setattr(worker, "GitHubClient", FakeGitHubClient)
    FakeGitHubClient.existing_pr = {"number": 7, "html_url": "https://github.com/test/sample/pull/7"}

    repo_state = RepoState(path="test/sample", name="sample", issues=[_ruff_issue()])
    fixer_state = worker.FixerState()

    results = worker.process_repo_fixes(_repo_config(), repo_state, "tok", fixer_state)

    # The fix still ran ...
    assert results and results[0].success is True

    # ... but no new branch or PR was created because one already exists.
    fake = FakeGitHubClient.instances[-1]
    assert fake.created_branches == []
    assert fake.prs_created == []

    # The issue is marked fixed so it is not retried.
    assert "ruff:sample.py:1" in fixer_state.fixed_issue_ids


@requires_tool("ruff")
def test_process_repo_fixes_no_new_issues(sample_ruff_repo: Path, monkeypatch):
    _patch_clone(monkeypatch, sample_ruff_repo)
    monkeypatch.setattr(worker, "GitHubClient", FakeGitHubClient)

    issue = _ruff_issue()
    repo_state = RepoState(path="test/sample", name="sample", issues=[issue])
    fixer_state = worker.FixerState()
    fixer_state.fixed_issue_ids.add(issue.id)  # already handled previously

    results = worker.process_repo_fixes(_repo_config(), repo_state, "tok", fixer_state)

    assert results == []
    # No GitHub client interaction at all.
    assert FakeGitHubClient.instances == []
