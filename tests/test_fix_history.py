"""Tests for fix history tracking in FixerState."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

import worker


def test_fixer_state_fix_history_default():
    """Test that FixerState initializes with empty fix_history."""
    state = worker.FixerState()
    assert state.fix_history == []


def test_fixer_state_fix_history_serialization():
    """Test that fix_history is serialized/deserialized correctly."""
    entry = worker.FixHistoryEntry(
        issue_id="owner/repo#123",
        tool="ruff",
        status="success",
        pr_url="https://github.com/owner/repo/pull/456",
        error=None
    )
    state = worker.FixerState(fix_history=[entry])
    
    # Serialize
    data = state.to_json()
    assert len(data["fix_history"]) == 1
    assert data["fix_history"][0]["issue_id"] == "owner/repo#123"
    assert data["fix_history"][0]["tool"] == "ruff"
    assert data["fix_history"][0]["status"] == "success"
    assert data["fix_history"][0]["pr_url"] == "https://github.com/owner/repo/pull/456"
    assert "timestamp" in data["fix_history"][0]
    
    # Deserialize
    restored = worker.FixerState.from_json(data)
    assert len(restored.fix_history) == 1
    assert restored.fix_history[0].issue_id == "owner/repo#123"
    assert restored.fix_history[0].tool == "ruff"
    assert restored.fix_history[0].status == "success"
    assert restored.fix_history[0].pr_url == "https://github.com/owner/repo/pull/456"
    assert restored.fix_history[0].error is None


def test_fixer_state_fix_history_with_error():
    """Test fix history entry with error."""
    entry = worker.FixHistoryEntry(
        issue_id="owner/repo#456",
        tool="eslint",
        status="failed",
        pr_url=None,
        error="ESLint not installed"
    )
    state = worker.FixerState(fix_history=[entry])
    
    data = state.to_json()
    restored = worker.FixerState.from_json(data)
    assert restored.fix_history[0].status == "failed"
    assert restored.fix_history[0].error == "ESLint not installed"


def test_fixer_state_save_load(tmp_path: Path):
    """Test saving and loading state with fix history."""
    state_path = tmp_path / ".fixer_state.json"
    
    entry1 = worker.FixHistoryEntry(
        issue_id="owner/repo#1",
        tool="ruff",
        status="success",
        pr_url="https://github.com/owner/repo/pull/1"
    )
    entry2 = worker.FixHistoryEntry(
        issue_id="owner/repo#2",
        tool="clippy",
        status="failed",
        error="Cargo not found"
    )
    
    state = worker.FixerState(
        processed_issue_ids=["owner/repo#1", "owner/repo#2"],
        fixed_issue_ids=["owner/repo#1"],
        fix_history=[entry1, entry2]
    )
    
    # Save
    with state_path.open("w") as f:
        json.dump(state.to_json(), f)
    
    # Load
    with state_path.open() as f:
        loaded = worker.FixerState.from_json(json.load(f))
    
    assert loaded.processed_issue_ids == ["owner/repo#1", "owner/repo#2"]
    assert loaded.fixed_issue_ids == ["owner/repo#1"]
    assert len(loaded.fix_history) == 2
    assert loaded.fix_history[0].issue_id == "owner/repo#1"
    assert loaded.fix_history[0].status == "success"
    assert loaded.fix_history[1].issue_id == "owner/repo#2"
    assert loaded.fix_history[1].status == "failed"
    assert loaded.fix_history[1].error == "Cargo not found"


def test_fix_history_timestamp_auto_generated():
    """Test that timestamp is auto-generated if not provided."""
    before = datetime.utcnow().isoformat() + "Z"
    entry = worker.FixHistoryEntry(
        issue_id="owner/repo#1",
        tool="ruff",
        status="success"
    )
    after = datetime.utcnow().isoformat() + "Z"
    
    assert entry.timestamp >= before
    assert entry.timestamp <= after


def test_fix_history_entry_immutability():
    """Test that FixHistoryEntry fields are set correctly."""
    entry = worker.FixHistoryEntry(
        issue_id="owner/repo#1",
        tool="ruff",
        status="success",
        pr_url="https://github.com/owner/repo/pull/1",
        error=None
    )
    
    assert entry.issue_id == "owner/repo#1"
    assert entry.tool == "ruff"
    assert entry.status == "success"
    assert entry.pr_url == "https://github.com/owner/repo/pull/1"
    assert entry.error is None


def test_multiple_fix_history_entries():
    """Test that multiple fix history entries are tracked."""
    state = worker.FixerState()
    
    # Add multiple entries
    state.fix_history.append(worker.FixHistoryEntry(
        issue_id="owner/repo#1",
        tool="ruff",
        status="success",
        pr_url="https://github.com/owner/repo/pull/1"
    ))
    state.fix_history.append(worker.FixHistoryEntry(
        issue_id="owner/repo#2",
        tool="eslint",
        status="failed",
        error="ESLint not found"
    ))
    state.fix_history.append(worker.FixHistoryEntry(
        issue_id="owner/repo#3",
        tool="clippy",
        status="skipped"
    ))
    
    assert len(state.fix_history) == 3
    assert state.fix_history[0].status == "success"
    assert state.fix_history[1].status == "failed"
    assert state.fix_history[2].status == "skipped"
    
    # Serialize and deserialize
    data = state.to_json()
    restored = worker.FixerState.from_json(data)
    assert len(restored.fix_history) == 3
    assert restored.fix_history[0].tool == "ruff"
    assert restored.fix_history[1].tool == "eslint"
    assert restored.fix_history[2].tool == "clippy"


def test_fix_history_status_values():
    """Test valid status values for fix history entries."""
    for status in ["success", "failed", "skipped"]:
        entry = worker.FixHistoryEntry(
            issue_id="owner/repo#1",
            tool="ruff",
            status=status
        )
        assert entry.status == status


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
