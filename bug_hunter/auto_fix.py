"""Auto-fix capabilities for various linters."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import CodeIssue


@dataclass
class FixResult:
    """Result of an auto-fix attempt."""

    success: bool
    issues_fixed: int = 0
    issues_failed: int = 0
    output: str = ""
    error: str | None = None
    modified_files: list[str] = None

    def __post_init__(self):
        if self.modified_files is None:
            self.modified_files = []


class AutoFixer:
    """Automatically fix issues from various linters."""

    def __init__(self, repo_path: Path | str):
        self.repo_path = Path(repo_path)

    def _get_modified_files(self) -> list[str]:
        """Get list of files modified in the working directory."""
        try:
            result = subprocess.run(
                ["git", "diff", "--name-only"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return [f.strip() for f in result.stdout.strip().split("\n") if f.strip()]
        except Exception:
            pass
        return []

    def fix_ruff(self, issues: list[CodeIssue]) -> FixResult:
        """Fix Python issues using ruff."""
        if not issues:
            return FixResult(success=True)

        try:
            result = subprocess.run(
                ["ruff", "check", "--fix", "."],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=120,
            )

            modified_files = self._get_modified_files()
            return FixResult(
                success=result.returncode in (0, 1),
                output=result.stdout,
                error=result.stderr if result.returncode > 1 else None,
                issues_fixed=len([i for i in issues if i.tool == "ruff"]),
                modified_files=modified_files,
            )
        except subprocess.TimeoutExpired:
            return FixResult(success=False, error="Ruff timed out")
        except FileNotFoundError:
            return FixResult(success=False, error="Ruff not installed")

    def fix_eslint(self, issues: list[CodeIssue]) -> FixResult:
        """Fix JavaScript/TypeScript issues using eslint."""
        if not issues:
            return FixResult(success=True)

        try:
            result = subprocess.run(
                ["npx", "eslint", ".", "--fix"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=120,
            )

            modified_files = self._get_modified_files()
            return FixResult(
                success=result.returncode in (0, 1),
                output=result.stdout,
                error=result.stderr if result.returncode > 1 else None,
                issues_fixed=len([i for i in issues if i.tool == "eslint"]),
                modified_files=modified_files,
            )
        except subprocess.TimeoutExpired:
            return FixResult(success=False, error="ESLint timed out")
        except FileNotFoundError:
            return FixResult(success=False, error="ESLint not installed")

    def fix_golangci_lint(self, issues: list[CodeIssue]) -> FixResult:
        """Fix Go issues using golangci-lint."""
        if not issues:
            return FixResult(success=True)

        try:
            result = subprocess.run(
                ["golangci-lint", "run", "--fix"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=180,
            )

            modified_files = self._get_modified_files()
            return FixResult(
                success=result.returncode in (0, 1),
                output=result.stdout,
                error=result.stderr if result.returncode > 1 else None,
                issues_fixed=len([i for i in issues if i.tool == "golangci-lint"]),
                modified_files=modified_files,
            )
        except subprocess.TimeoutExpired:
            return FixResult(success=False, error="golangci-lint timed out")
        except FileNotFoundError:
            return FixResult(success=False, error="golangci-lint not installed")

    def fix_clippy(self, issues: list[CodeIssue]) -> FixResult:
        """Fix Rust issues using clippy."""
        if not issues:
            return FixResult(success=True)

        try:
            result = subprocess.run(
                ["cargo", "clippy", "--fix", "--allow-dirty", "--allow-staged"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=180,
            )

            modified_files = self._get_modified_files()
            return FixResult(
                success=result.returncode in (0, 1),
                output=result.stdout,
                error=result.stderr if result.returncode > 1 else None,
                issues_fixed=len([i for i in issues if i.tool == "clippy"]),
                modified_files=modified_files,
            )
        except subprocess.TimeoutExpired:
            return FixResult(success=False, error="Clippy timed out")
        except FileNotFoundError:
            return FixResult(success=False, error="Clippy not installed")

    def fix_all(self, issues: list[CodeIssue]) -> dict[str, FixResult]:
        """Run all applicable fixers."""
        results = {}

        ruff_issues = [i for i in issues if i.tool == "ruff"]
        if ruff_issues:
            results["ruff"] = self.fix_ruff(ruff_issues)

        eslint_issues = [i for i in issues if i.tool == "eslint"]
        if eslint_issues:
            results["eslint"] = self.fix_eslint(eslint_issues)

        golangci_issues = [i for i in issues if i.tool == "golangci-lint"]
        if golangci_issues:
            results["golangci-lint"] = self.fix_golangci_lint(golangci_issues)

        clippy_issues = [i for i in issues if i.tool == "clippy"]
        if clippy_issues:
            results["clippy"] = self.fix_clippy(clippy_issues)

        return results
