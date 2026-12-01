"""Main entry point for bug hunter."""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from .auto_fix import AutoFixer
from .config import BugHunterConfig, RepoConfig
from .github_client import GitHubClient
from .models import BugHuntState, CodeIssue, GitHubIssue, RepoState, IssueStatus, Severity


def run_linter(tool: str, repo_path: Path) -> list[CodeIssue]:
    """Run a linter and return issues as CodeIssue objects."""
    issues = []

    if tool == "ruff":
        try:
            result = subprocess.run(
                ["ruff", "check", "--output-format=json", "."],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.stdout:
                import json
                for item in json.loads(result.stdout):
                    issues.append(CodeIssue(
                        id=f"ruff-{uuid.uuid4().hex[:8]}",
                        file_path=item.get("filename", ""),
                        line_number=item.get("location", {}).get("row", 0),
                        column=item.get("location", {}).get("column", 0),
                        severity=Severity.MEDIUM,
                        message=item.get("message", ""),
                        rule_id=item.get("code"),
                        tool="ruff",
                        fix_available=item.get("fix") is not None,
                    ))
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

    elif tool == "eslint":
        try:
            result = subprocess.run(
                ["npx", "eslint", ".", "--format=json"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.stdout:
                import json
                for item in json.loads(result.stdout):
                    for msg in item.get("messages", []):
                        issues.append(CodeIssue(
                            id=f"eslint-{uuid.uuid4().hex[:8]}",
                            file_path=item.get("filePath", "").replace(str(repo_path) + "/", ""),
                            line_number=msg.get("line", 0),
                            column=msg.get("column", 0),
                            severity=Severity.HIGH if msg.get("severity") == 2 else Severity.MEDIUM,
                            message=msg.get("message", ""),
                            rule_id=msg.get("ruleId"),
                            tool="eslint",
                            fix_available=msg.get("fix") is not None,
                        ))
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

    elif tool == "golangci-lint":
        try:
            result = subprocess.run(
                ["golangci-lint", "run", "--out-format=json"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if result.stdout:
                import json
                data = json.loads(result.stdout)
                for item in data.get("Issues", []):
                    issues.append(CodeIssue(
                        id=f"golangci-{uuid.uuid4().hex[:8]}",
                        file_path=item.get("Pos", {}).get("Filename", "").replace(str(repo_path) + "/", ""),
                        line_number=item.get("Pos", {}).get("Line", 0),
                        column=item.get("Pos", {}).get("Column", 0),
                        severity=Severity.MEDIUM,
                        message=item.get("Text", ""),
                        rule_id=item.get("FromLinter"),
                        tool="golangci-lint",
                    ))
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

    elif tool == "clippy":
        try:
            result = subprocess.run(
                ["cargo", "clippy", "--message-format=json", "--", "-D", "warnings"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=180,
            )
            if result.stdout:
                import json
                for line in result.stdout.strip().split("\n"):
                    if line:
                        item = json.loads(line)
                        if item.get("reason") == "compiler-message":
                            msg = item.get("message", {})
                            spans = msg.get("spans", [])
                            if spans:
                                span = spans[0]
                                issues.append(CodeIssue(
                                    id=f"clippy-{uuid.uuid4().hex[:8]}",
                                    file_path=span.get("file_name", "").replace(str(repo_path) + "/", ""),
                                    line_number=span.get("line_start", 0),
                                    column=span.get("column_start", 0),
                                    severity=Severity.HIGH if msg.get("level") == "error" else Severity.MEDIUM,
                                    message=msg.get("message", ""),
                                    rule_id=msg.get("code", {}).get("code") if msg.get("code") else None,
                                    tool="clippy",
                                ))
        except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
            pass

    return issues


def clone_repo(repo_config: RepoConfig, github_token: str, temp_dir: Path) -> Path:
    """Clone a GitHub repository using the token."""
    repo_url = f"https://{github_token}@github.com/{repo_config.path}.git"
    clone_path = temp_dir / repo_config.name

    result = subprocess.run(
        ["git", "clone", "--depth", "1", repo_url, str(clone_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )

    if result.returncode != 0:
        raise RuntimeError(f"Failed to clone {repo_config.path}: {result.stderr}")

    return clone_path


def scan_repo(repo_config: RepoConfig, github_token: str | None, auto_fix: bool, create_pr: bool, default_branch: str) -> RepoState:
    """Scan a single repository for issues."""
    repo_state = RepoState(
        path=repo_config.path,
        name=repo_config.name,
        config={"tools": repo_config.tools, "auto_fix": repo_config.auto_fix, "create_pr": repo_config.create_pr},
    )

    if not github_token:
        print(f"  No GitHub token provided, skipping {repo_config.path}")
        return repo_state

    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        print(f"  Cloning {repo_config.path}...")

        try:
            clone_path = clone_repo(repo_config, github_token, temp_path)
        except RuntimeError as e:
            print(f"  Error: {e}")
            return repo_state

        print(f"  Running linters on {repo_config.name}...")

        all_issues = []
        for tool in repo_config.tools:
            if tool in ("ruff", "eslint", "golangci-lint", "clippy"):
                print(f"    Running {tool}...")
                tool_issues = run_linter(tool, clone_path)
                all_issues.extend(tool_issues)
                print(f"      Found {len(tool_issues)} issues")

        repo_state.issues = all_issues
        repo_state.last_scan = datetime.now()

        if auto_fix and all_issues:
            print(f"  Auto-fixing issues...")
            fixer = AutoFixer(clone_path)
            fix_results = fixer.fix_all(all_issues)

            total_fixed = sum(r.issues_fixed for r in fix_results.values())
            print(f"    Fixed {total_fixed} issues")

            if create_pr and total_fixed > 0 and github_token:
                print(f"  Creating PR...")
                owner, repo_name = repo_config.path.split("/")
                client = GitHubClient(token=github_token, owner=owner, repo=repo_name)

                branch_name = f"{repo_config.branch_prefix}{uuid.uuid4().hex[:8]}"
                try:
                    client.create_branch(branch_name, default_branch)

                    fixes_for_pr = []
                    for tool, result in fix_results.items():
                        if result.success and result.issues_fixed > 0:
                            for issue in all_issues:
                                if issue.tool == tool and issue.fix_available:
                                    fixes_for_pr.append({
                                        "tool": tool,
                                        "file": issue.file_path,
                                        "line": issue.line_number,
                                        "message": issue.message,
                                    })

                    if fixes_for_pr:
                        pr = client.create_pr_for_fixes(branch_name, fixes_for_pr, default_branch)
                        repo_state.open_prs.append(GitHubIssue(
                            number=pr.get("number", 0),
                            title=pr.get("title", ""),
                            body=pr.get("body", ""),
                            labels=pr.get("labels", []),
                            state=pr.get("state", "open"),
                            html_url=pr.get("html_url", ""),
                        ))
                        print(f"    Created PR #{pr.get('number')}: {pr.get('html_url')}")

                except Exception as e:
                    print(f"    Error creating PR: {e}")

    return repo_state


def main():
    parser = argparse.ArgumentParser(description="Bug Hunter - Automated bug detection and fixing")
    parser.add_argument("--config", "-c", default="bug_hunter_config.json", help="Config file path")
    parser.add_argument("--state", "-s", default=".bug_hunt_state.json", help="State file path")
    parser.add_argument("--repo", "-r", help="Repository path to scan (owner/repo)")
    parser.add_argument("--fix", action="store_true", help="Auto-fix issues")
    parser.add_argument("--create-pr", action="store_true", help="Create PR for fixes")
    parser.add_argument("--scan-only", action="store_true", help="Only scan, don't fix or create PRs")
    args = parser.parse_args()

    config = BugHunterConfig.from_file(args.config) if Path(args.config).exists() else BugHunterConfig()

    if args.repo:
        config.repos = [RepoConfig(path=args.repo)]

    state_path = Path(args.state)
    state = BugHuntState.load(state_path) if state_path.exists() else BugHuntState()

    github_token = config.github_token
    auto_fix = not args.scan_only and args.fix
    create_pr = not args.scan_only and args.create_pr

    print(f"Bug Hunter v0.1.0")
    print(f"Config: {args.config}")
    print(f"State: {args.state}")
    print(f"Repos: {len(config.repos)}")
    print(f"GitHub token: {'Set' if github_token else 'Not set'}")
    print(f"Auto-fix: {'Enabled' if auto_fix else 'Disabled'}")
    print(f"Create PR: {'Enabled' if create_pr else 'Disabled'}")
    print(f"Scan only: {'Yes' if args.scan_only else 'No'}")
    print()

    for repo_config in config.repos:
        if not repo_config.enabled:
            print(f"Skipping disabled repo: {repo_config.path}")
            continue

        print(f"Scanning {repo_config.path}...")
        repo_state = scan_repo(
            repo_config=repo_config,
            github_token=github_token,
            auto_fix=auto_fix and repo_config.auto_fix,
            create_pr=create_pr and repo_config.create_pr,
            default_branch=config.default_branch,
        )

        existing_idx = next((i for i, r in enumerate(state.repos) if r.path == repo_config.path), None)
        if existing_idx is not None:
            state.repos[existing_idx] = repo_state
        else:
            state.repos.append(repo_state)

        state.last_run = datetime.now()
        state.total_issues = sum(len(r.issues) for r in state.repos)
        state.fixed_issues = sum(len([i for i in r.issues if i.status == IssueStatus.FIXED]) for r in state.repos)

        state.save(state_path)
        print(f"  Updated state file: {state_path}")
        print()

    print("Done!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
