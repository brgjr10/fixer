"""Configuration for bug hunter."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RepoConfig:
    """Configuration for a single repository."""

    path: str
    name: str | None = None
    enabled: bool = True
    tools: list[str] = field(default_factory=lambda: ["ruff", "eslint", "golangci-lint", "clippy"])
    auto_fix: bool = True
    create_pr: bool = True
    branch_prefix: str = "bugfix/"
    exclude_patterns: list[str] = field(default_factory=list)
    tool_configs: dict[str, dict[str, Any]] = field(default_factory=dict)
    default_branch: str | None = None

    def __post_init__(self):
        if self.name is None:
            self.name = Path(self.path).name


@dataclass
class BugHunterConfig:
    """Global bug hunter configuration."""

    repos: list[RepoConfig] = field(default_factory=list)
    github_token: str | None = None
    github_owner: str | None = None
    default_branch: str = "main"
    max_issues_per_pr: int = 10
    scan_interval_hours: int = 24
    state_file: str = ".bug_hunt_state.json"
    log_level: str = "INFO"

    @classmethod
    def from_file(cls, path: Path | str) -> BugHunterConfig:
        """Load config from YAML/JSON file."""
        import json

        data = json.loads(Path(path).read_text())
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BugHunterConfig:
        import os

        repos = [RepoConfig(**r) for r in data.get("repos", [])]
        github_token = data.get("github_token") or os.getenv("GITHUB_TOKEN") or os.getenv("GH_PAT")
        github_owner = data.get("github_owner") or os.getenv("GITHUB_OWNER")
        return cls(
            repos=repos,
            github_token=github_token,
            github_owner=github_owner,
            default_branch=data.get("default_branch", "main"),
            max_issues_per_pr=data.get("max_issues_per_pr", 10),
            scan_interval_hours=data.get("scan_interval_hours", 24),
            state_file=data.get("state_file", ".bug_hunt_state.json"),
            log_level=data.get("log_level", "INFO"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "repos": [{"path": r.path, "name": r.name, "enabled": r.enabled, "tools": r.tools,
                       "auto_fix": r.auto_fix, "create_pr": r.create_pr,
                       "branch_prefix": r.branch_prefix, "exclude_patterns": r.exclude_patterns,
                       "tool_configs": r.tool_configs, "default_branch": r.default_branch} for r in self.repos],
            "github_token": self.github_token,
            "github_owner": self.github_owner,
            "default_branch": self.default_branch,
            "max_issues_per_pr": self.max_issues_per_pr,
            "scan_interval_hours": self.scan_interval_hours,
            "state_file": self.state_file,
            "log_level": self.log_level,
        }

    def save(self, path: Path | str) -> None:
        """Save config to JSON file."""
        import json

        Path(path).write_text(json.dumps(self.to_dict(), indent=2))
