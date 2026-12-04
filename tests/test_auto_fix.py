"""End-to-end tests for :mod:`bug_hunter.auto_fix`.

Each test drives a *real* auto-fixer binary (ruff / eslint / clippy) against a
throw-away sample repository and asserts that:

* the tool reported success,
* the expected number of issues was counted as fixed,
* the file the tool rewrote shows up in ``modified_files``, and
* the on-disk content actually changed in the way the tool intends.

The tests are skipped (not failed) when the underlying tool is unavailable so
the suite stays portable, but in a fully provisioned environment every test
runs against the real tool.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bug_hunter.auto_fix import AutoFixer, FixResult
from bug_hunter.models import CodeIssue, IssueStatus, Severity

from conftest import requires_tool


def _issue(tool: str, file_path: str, line: int = 1, rule: str = "RULE") -> CodeIssue:
    return CodeIssue(
        id=f"{tool}:{file_path}:{line}",
        file_path=file_path,
        line_number=line,
        column=0,
        severity=Severity.MEDIUM,
        message=f"{tool} found a fixable problem",
        rule_id=rule,
        tool=tool,
        status=IssueStatus.OPEN,
        fix_available=True,
    )


# ---------------------------------------------------------------------------
# ruff
# ---------------------------------------------------------------------------

@requires_tool("ruff")
def test_fix_ruff_applies_fixes(sample_ruff_repo: Path):
    fixer = AutoFixer(sample_ruff_repo)
    issues = [_issue("ruff", "sample.py", line=1, rule="F401")]

    result = fixer.fix_ruff(issues)

    assert isinstance(result, FixResult)
    assert result.success is True
    assert result.error is None
    assert result.issues_fixed == 1
    assert "sample.py" in result.modified_files

    # The unused imports must actually be gone from disk.
    fixed = (sample_ruff_repo / "sample.py").read_text()
    assert "import os" not in fixed
    assert "import sys" not in fixed
    assert "def add" in fixed


@requires_tool("ruff")
def test_fix_ruff_reports_remaining_when_unfixable(sample_ruff_repo: Path):
    """ruff exits 1 when only unfixable issues remain -- still a success."""
    fixer = AutoFixer(sample_ruff_repo)
    # A rule that ruff cannot auto-fix keeps the run at exit code 1.
    issues = [_issue("ruff", "sample.py", line=1, rule="E501")]

    result = fixer.fix_ruff(issues)

    assert result.success is True
    assert result.issues_fixed == 1


# ---------------------------------------------------------------------------
# eslint
# ---------------------------------------------------------------------------

@requires_tool("npx")
def test_fix_eslint_applies_fixes(sample_eslint_repo: Path):
    fixer = AutoFixer(sample_eslint_repo)
    issues = [_issue("eslint", "sample.js", line=1, rule="semi")]

    result = fixer.fix_eslint(issues)

    assert result.success is True
    assert result.issues_fixed == 1
    assert "sample.js" in result.modified_files

    fixed = (sample_eslint_repo / "sample.js").read_text()
    # eslint's `semi` rule appends the missing semicolons.
    assert fixed.rstrip().endswith("}")
    assert "var unused = 1;" in fixed
    assert "var sum = a + b;" in fixed


# ---------------------------------------------------------------------------
# clippy
# ---------------------------------------------------------------------------

@requires_tool("cargo")
def test_fix_clippy_applies_fixes(sample_clippy_repo: Path):
    fixer = AutoFixer(sample_clippy_repo)
    issues = [_issue("clippy", "src/main.rs", line=1, rule="clippy::needless_return")]

    result = fixer.fix_clippy(issues)

    assert result.success is True
    assert result.issues_fixed == 1
    assert "src/main.rs" in result.modified_files

    fixed = (sample_clippy_repo / "src" / "main.rs").read_text()
    # clippy rewrites `return a + b;` into the tail expression `a + b`.
    assert "return a + b;" not in fixed
    assert "a + b\n}" in fixed


# ---------------------------------------------------------------------------
# fix_all dispatch
# ---------------------------------------------------------------------------

@requires_tool("ruff")
def test_fix_all_only_runs_applicable_tools(sample_ruff_repo: Path):
    fixer = AutoFixer(sample_ruff_repo)
    issues = [_issue("ruff", "sample.py")]

    results = fixer.fix_all(issues)

    assert set(results) == {"ruff"}
    assert results["ruff"].success is True


@requires_tool("ruff")
def test_fix_all_runs_multiple_tools(tmp_path: Path):
    """fix_all fans out to every tool that has issues in the same repo."""
    from conftest import commit_all, init_git_repo

    repo = init_git_repo(tmp_path / "multi-repo")
    (repo / "sample.py").write_text("import os\n\n\ndef add(a, b):\n    return a + b\n")
    (repo / "eslint.config.mjs").write_text(
        'export default [{ rules: { "semi": ["error", "always"] } }];\n'
    )
    (repo / "sample.js").write_text("var x = 1\n")
    commit_all(repo)

    fixer = AutoFixer(repo)
    issues = [_issue("ruff", "sample.py"), _issue("eslint", "sample.js")]

    results = fixer.fix_all(issues)

    assert set(results) == {"ruff", "eslint"}
    assert all(r.success for r in results.values())
    modified = set(results["ruff"].modified_files) | set(results["eslint"].modified_files)
    assert "sample.py" in modified
    assert "sample.js" in modified


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

def test_fix_empty_issues_is_success(sample_ruff_repo: Path):
    fixer = AutoFixer(sample_ruff_repo)
    for method in (fixer.fix_ruff, fixer.fix_eslint, fixer.fix_clippy, fixer.fix_golangci_lint):
        result = method([])
        assert result.success is True
        assert result.issues_fixed == 0


def test_fix_all_with_no_issues_returns_empty(sample_ruff_repo: Path):
    fixer = AutoFixer(sample_ruff_repo)
    assert fixer.fix_all([]) == {}


def test_fix_ruff_not_installed(sample_ruff_repo: Path, monkeypatch):
    """When the binary is missing the fixer reports a clean failure."""
    monkeypatch.setenv("PATH", "")
    fixer = AutoFixer(sample_ruff_repo)
    result = fixer.fix_ruff([_issue("ruff", "sample.py")])

    assert result.success is False
    assert result.error == "Ruff not installed"


def test_fix_eslint_not_installed(sample_eslint_repo: Path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    fixer = AutoFixer(sample_eslint_repo)
    result = fixer.fix_eslint([_issue("eslint", "sample.js")])

    assert result.success is False
    assert result.error == "ESLint not installed"


def test_fix_clippy_not_installed(sample_clippy_repo: Path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    fixer = AutoFixer(sample_clippy_repo)
    result = fixer.fix_clippy([_issue("clippy", "src/main.rs")])

    assert result.success is False
    assert result.error == "Clippy not installed"


def test_modified_files_empty_when_no_changes(sample_ruff_repo: Path):
    """A clean repo yields no modified files after a no-op fixer run."""
    fixer = AutoFixer(sample_ruff_repo)
    # No issues -> fixer short-circuits before touching git.
    result = fixer.fix_ruff([])
    assert result.modified_files == []
