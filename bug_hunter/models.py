"""Data models for bug hunter."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


class Severity(str, Enum):
    """Issue severity levels."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class IssueStatus(str, Enum):
    """Issue status."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    FIXED = "fixed"
    WONT_FIX = "wont_fix"
    DUPLICATE = "duplicate"


@dataclass
class CodeIssue:
    """Represents a code issue found during analysis."""

    id: str
    file_path: str
    line_number: int
    column: int
    severity: Severity
    message: str
    rule_id: str | None = None
    tool: str = ""
    status: IssueStatus = IssueStatus.OPEN
    fix_available: bool = False
    fixed_code: str | None = None
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "id": self.id,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "column": self.column,
            "severity": self.severity.value,
            "message": self.message,
            "rule_id": self.rule_id,
            "tool": self.tool,
            "status": self.status.value,
            "fix_available": self.fix_available,
            "fixed_code": self.fixed_code,
            "context": self.context,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodeIssue:
        """Create from dictionary, tolerating missing optional fields."""
        file_path = data.get("file_path", "")
        line_number = data.get("line_number", 0)
        rule_id = data.get("rule_id")
        issue_id = data.get("id") or f"{file_path}:{line_number}:{rule_id}"
        return cls(
            id=issue_id,
            file_path=file_path,
            line_number=line_number,
            column=data.get("column", 0),
            severity=Severity(data.get("severity", "info")),
            message=data.get("message", ""),
            rule_id=rule_id,
            tool=data.get("tool", ""),
            status=IssueStatus(data.get("status", "open")),
            fix_available=data.get("fix_available", False),
            fixed_code=data.get("fixed_code"),
            context=data.get("context") or {},
        )


@dataclass
class GitHubIssue:
    """Represents a GitHub issue/PR."""

    number: int
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    state: str = "open"
    html_url: str = ""
    assignees: list[str] = field(default_factory=list)
    repository: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "title": self.title,
            "body": self.body,
            "labels": self.labels,
            "state": self.state,
            "html_url": self.html_url,
            "assignees": self.assignees,
            "repository": self.repository,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GitHubIssue:
        """Create from dictionary, accepting ``url`` or ``html_url``."""
        html_url = data.get("html_url") or data.get("url") or ""
        return cls(
            number=data.get("number", 0),
            title=data.get("title", ""),
            body=data.get("body", ""),
            labels=data.get("labels") or [],
            state=data.get("state", "open"),
            html_url=html_url,
            assignees=data.get("assignees") or [],
            repository=data.get("repository"),
        )


@dataclass
class RepoState:
    """State of a single repository."""

    path: str
    name: str
    last_scan: datetime | None = None
    issues: list[CodeIssue] = field(default_factory=list)
    open_prs: list[GitHubIssue] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "last_scan": self.last_scan.isoformat() if self.last_scan else None,
            "issues": [i.to_dict() for i in self.issues],
            "open_prs": [p.to_dict() for p in self.open_prs],
            "config": self.config,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoState:
        return cls(
            path=data.get("path", ""),
            name=data.get("name") or data.get("repository") or "",
            last_scan=datetime.fromisoformat(data["last_scan"]) if data.get("last_scan") else None,
            issues=[CodeIssue.from_dict(i) for i in data.get("issues", [])],
            open_prs=[GitHubIssue.from_dict(p) for p in data.get("open_prs", [])],
            config=data.get("config", {}),
        )


@dataclass
class BugHuntState:
    """Global bug hunt state."""

    repos: list[RepoState] = field(default_factory=list)
    last_run: datetime | None = None
    total_issues: int = 0
    fixed_issues: int = 0
    config_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "repos": [r.to_dict() for r in self.repos],
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "total_issues": self.total_issues,
            "fixed_issues": self.fixed_issues,
            "config_version": self.config_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BugHuntState:
        return cls(
            repos=[RepoState.from_dict(r) for r in data.get("repos", [])],
            last_run=datetime.fromisoformat(data["last_run"]) if data.get("last_run") else None,
            total_issues=data.get("total_issues", 0),
            fixed_issues=data.get("fixed_issues", 0),
            config_version=data.get("config_version", 1),
        )

    def save(self, path: Path | str) -> None:
        """Save state to JSON file."""
        import json

        Path(path).write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def load(cls, path: Path | str) -> BugHuntState:
        """Load state from JSON file."""
        import json

        data = json.loads(Path(path).read_text())
        return cls.from_dict(data)
