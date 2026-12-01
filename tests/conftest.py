"""Shared pytest fixtures for the fixer test-suite.

The tests in this package exercise the auto-fix tooling (ruff / eslint /
clippy) end-to-end against throw-away sample repositories.  A handful of
helpers make sure the real tools are reachable on ``PATH`` and that each
sample repository is a *committed* git repository -- the ``AutoFixer`` relies
on ``git diff --name-only`` to discover which files a tool rewrote, so the
fixtures must start from a clean working tree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Make ``import bug_hunter`` and ``import worker`` work regardless of the
# directory pytest is invoked from.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# ``ruff`` is frequently installed into ``~/.local/bin`` (pip --user) which is
# not always on PATH.  Surface it so the end-to-end ruff tests actually run.
_USER_BIN = Path.home() / ".local" / "bin"
if _USER_BIN.is_dir() and str(_USER_BIN) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = f"{_USER_BIN}{os.pathsep}{os.environ.get('PATH', '')}"


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def init_git_repo(path: Path) -> Path:
    """Initialise *path* as a git repo with a single "init" commit."""
    path.mkdir(parents=True, exist_ok=True)
    _git(["init", "-q"], path)
    _git(["config", "user.email", "tests@fixer.local"], path)
    _git(["config", "user.name", "Fixer Tests"], path)
    _git(["config", "commit.gpgsign", "false"], path)
    return path


def commit_all(path: Path, message: str = "init") -> None:
    _git(["add", "-A"], path)
    _git(["commit", "-q", "-m", message], path)


def tool_available(name: str) -> bool:
    """Return True when *name* can be found on PATH."""
    return shutil.which(name) is not None


def requires_tool(name: str):
    """pytest skip marker for a required command-line tool."""
    return pytest.mark.skipif(
        not tool_available(name), reason=f"{name!r} is not installed on PATH"
    )


# ---------------------------------------------------------------------------
# Sample repositories
# ---------------------------------------------------------------------------

_RUFF_PY = """import os
import sys


def add(a, b):
    return a + b
"""

_ESLINT_CONFIG = """export default [
  {
    rules: {
      "no-unused-vars": "error",
      "semi": ["error", "always"]
    }
  }
];
"""

_ESLINT_JS = """var unused = 1
function add(a, b) {
  var sum = a + b
  return sum
}
"""

_CLIPPY_TOML = """[package]
name = "sample"
version = "0.1.0"
edition = "2021"
"""

_CLIPPY_MAIN = """fn add(a: i32, b: i32) -> i32 {
    return a + b;
}

fn main() {
    println!("{}", add(1, 2));
}
"""


@pytest.fixture
def sample_ruff_repo(tmp_path: Path) -> Path:
    """A committed git repo with a Python file ruff can auto-fix."""
    repo = init_git_repo(tmp_path / "ruff-repo")
    (repo / "sample.py").write_text(_RUFF_PY)
    commit_all(repo)
    return repo


@pytest.fixture
def sample_eslint_repo(tmp_path: Path) -> Path:
    """A committed git repo with a JS file eslint can auto-fix (semicolons)."""
    repo = init_git_repo(tmp_path / "eslint-repo")
    (repo / "eslint.config.mjs").write_text(_ESLINT_CONFIG)
    (repo / "sample.js").write_text(_ESLINT_JS)
    commit_all(repo)
    return repo


@pytest.fixture
def sample_clippy_repo(tmp_path: Path) -> Path:
    """A committed git repo with a Rust file clippy can auto-fix."""
    repo = init_git_repo(tmp_path / "clippy-repo")
    (repo / "Cargo.toml").write_text(_CLIPPY_TOML)
    (repo / "src").mkdir()
    (repo / "src" / "main.rs").write_text(_CLIPPY_MAIN)
    commit_all(repo)
    return repo
