#!/usr/bin/env python3
"""
Auto-fixer for issues created by auto-issuez.
Reads from .bug_hunt_state.json, finds auto-fixable issues, and creates PRs with fixes.
"""

import json
import os
import sys
import time
import logging
import subprocess
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from datetime import datetime
from github import Github, GithubException
from github.Repository import Repository

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
    load_dotenv(Path(__file__).parent.parent / "auto-issuez" / ".env")
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).parent.parent / "auto-issuez"))

from bug_hunter.models import CodeIssue, Severity, IssueStatus, GitHubIssue, BugHuntState, RepoState
from bug_hunter.config import BugHunterConfig, RepoConfig
from bug_hunter.auto_fix import AutoFixer, FixResult
from bug_hunter.github_client import GitHubClient

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

STATE_FILE = Path("/data/.bug_hunt_state.json")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
OPENCODE_CMD = "opencode"
MODEL = "groq/openai/gpt-oss-20b"
MAX_TURNS = 5
POLL_INTERVAL = 60


@dataclass
class FixerState:
    issues: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    last_processed: Dict[str, str] = field(default_factory=dict)


def load_state() -> FixerState:
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE) as f:
                data = json.load(f)
            return FixerState(**data)
        except Exception as e:
            logger.warning(f"Failed to load state: {e}")
    return FixerState()


def save_state(state: FixerState):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE, 'w') as f:
        json.dump(state.__dict__, f, indent=2)


def parse_source_location_key(location_key: str) -> tuple:
    """Parse location_key (file_path:line_number:rule_id) into components."""
    parts = location_key.split(":")
    if len(parts) >= 3:
        file_path = parts[0]
        try:
            line_number = int(parts[1])
        except ValueError:
            line_number = 0
        rule_id = ":".join(parts[2:])
        return file_path, line_number, rule_id
    return "", 0, ""


def extract_tool_from_labels(labels: List[str]) -> str:
    """Extract tool name from issue labels."""
    excluded = {"bug", "automated", "critical", "high", "medium", "low", "fixed", 
                "security", "performance", "style", "documentation", "duplicate"}
    for label in labels:
        if label not in excluded:
            return label
    return "unknown"


def extract_message_from_body(body: str) -> str:
    """Extract message from issue body."""
    import re
    match = re.search(r"\*\*Message:\*\*\s*(.+?)(?:\n\n|\*\*Code)", body, re.DOTALL)
    if match:
        return match.group(1).strip()
    return ""


def github_issue_to_code_issue(gh_issue: GitHubIssue, repo_full_name: str) -> Optional[CodeIssue]:
    """Convert GitHubIssue to CodeIssue for auto-fixing."""
    file_path, line_number, rule_id = parse_source_location_key(gh_issue.source_location_key)
    if not file_path:
        return None
    
    tool = extract_tool_from_labels(gh_issue.labels)
    message = extract_message_from_body(gh_issue.body)
    
    severity_str = "medium"
    for label in gh_issue.labels:
        if label in ["critical", "high", "medium", "low"]:
            severity_str = label
            break
    
    return CodeIssue(
        file_path=file_path,
        line_number=line_number,
        column=0,
        rule_id=rule_id,
        message=message,
        severity=Severity(severity_str),
        tool=tool,
        code_snippet="",
        suggested_fix=None,
        confidence=1.0
    )


def get_repo_config(repo_full_name: str, config: BugHunterConfig) -> Optional[RepoConfig]:
    """Get repo config for a repository."""
    for rc in config.repos:
        if rc.full_name == repo_full_name:
            return rc
    return RepoConfig(owner=repo_full_name.split("/")[0], name=repo_full_name.split("/")[1])


def process_fixable_issues(github_client: GitHubClient, config: BugHunterConfig, state: BugHuntState) -> List[FixResult]:
    """Process all open issues that can be auto-fixed."""
    auto_fixer = AutoFixer(github_client, {
        "auto_fix_enabled": config.auto_fix_enabled,
        "max_fixes_per_pr": config.max_fixes_per_pr,
        "auto_fix_require_review": config.auto_fix_require_review,
    })
    
    results = []
    
    for repo_name, repo_state in state.repos.items():
        repo_config = get_repo_config(repo_name, config)
        if not repo_config.enabled:
            continue
            
        try:
            repo = github_client.get_repo(repo_config.owner, repo_config.name)
        except GithubException as e:
            logger.error(f"Failed to get repo {repo_name}: {e}")
            continue
        
        # Collect auto-fixable issues
        fixable_issues = []
        for fp, gh_issue in repo_state.known_issues.items():
            if gh_issue.state != IssueStatus.OPEN:
                continue
            
            code_issue = github_issue_to_code_issue(gh_issue, repo_name)
            if code_issue and auto_fixer.can_auto_fix(code_issue):
                fixable_issues.append(code_issue)
        
        if fixable_issues:
            logger.info(f"Found {len(fixable_issues)} auto-fixable issues in {repo_name}")
            result = auto_fixer.create_fix_pr(repo, fixable_issues)
            results.append(result)
            
            if result.success:
                logger.info(f"Created auto-fix PR: {result.pr_url}")
            else:
                logger.warning(f"Auto-fix failed for {repo_name}: {result.error}")
    
    return results


def run_opencode_fix(issue: GitHubIssue, repo_path: Path) -> bool:
    """Use opencode to fix an issue."""
    prompt = f"""Resolve issue in {issue.repository}:

Title: {issue.title}

Description:
{issue.body}

File: {issue.source_location_key.split(':')[0]}:{issue.source_location_key.split(':')[1]}
Rule: {issue.source_location_key.split(':')[2] if len(issue.source_location_key.split(':')) > 2 else 'unknown'}

Fix this issue and create a working solution. Do not edit unrelated files.
"""
    
    cmd = [
        OPENCODE_CMD, "run",
        "--format", "json",
        "--standalone",
        "--model", MODEL,
        "--dangerously-skip-permissions"
    ]
    env = os.environ.copy()
    env["GROQ_API_KEY"] = GROQ_API_KEY
    env["OPENAI_BASE_URL"] = "https://api.groq.com/openai/v1"
    env["OPENAI_API_KEY"] = GROQ_API_KEY
    
    try:
        result = subprocess.run(
            cmd, input=prompt.encode(),
            capture_output=True, timeout=300, env=env, cwd=repo_path
        )
        return result.returncode == 0
    except Exception as e:
        logger.error(f"Opencode error: {e}")
        return False


def clone_repo(github_token: str, repo_full_name: str, target_dir: Path) -> bool:
    """Clone repository for fixing."""
    try:
        import shutil
        if target_dir.exists():
            shutil.rmtree(target_dir)
        
        url = f"https://{github_token}@github.com/{repo_full_name}.git"
        result = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(target_dir)],
            capture_output=True, timeout=120
        )
        return result.returncode == 0
    except Exception as e:
        logger.error(f"Clone error: {e}")
        return False


def main():
    logger.info("Starting auto-fixer worker")
    logger.info(f"Polling interval: {POLL_INTERVAL}s")
    
    if not GITHUB_TOKEN:
        logger.error("GITHUB_TOKEN not set")
        sys.exit(1)
    
    config = BugHunterConfig.from_env()
    github_client = GitHubClient(config.github_token)
    
    fixer_state = load_state()
    
    while True:
        try:
            # Load bug hunt state
            if not Path(".bug_hunt_state.json").exists():
                logger.warning(".bug_hunt_state.json not found, waiting...")
                time.sleep(POLL_INTERVAL)
                continue
            
            state = BugHuntState.load(Path(".bug_hunt_state.json"))
            
            # Process auto-fixable issues using built-in tool fixers
            results = process_fixable_issues(github_client, config, state)
            
            # For issues not fixable by tools, try opencode
            for repo_name, repo_state in state.repos.items():
                for fp, gh_issue in repo_state.known_issues.items():
                    if gh_issue.state != IssueStatus.OPEN:
                        continue
                    
                    issue_key = f"{repo_name}:{fp}"
                    if issue_key in fixer_state.last_processed:
                        continue
                    
                    code_issue = github_issue_to_code_issue(gh_issue, repo_name)
                    if not code_issue:
                        continue
                    
                    # Check if already handled by auto-fixer
                    handled = False
                    for r in results:
                        if r.success and code_issue.file_path in (r.files_changed or []):
                            handled = True
                            break
                    
                    if handled:
                        fixer_state.last_processed[issue_key] = datetime.now().isoformat()
                        continue
                    
                    # Try opencode for complex fixes
                    logger.info(f"Attempting opencode fix for {issue_key}")
                    repo_path = Path(f"/tmp/fixer_repos/{repo_name.replace('/', '_')}")
                    
                    if clone_repo(GITHUB_TOKEN, repo_name, repo_path):
                        success = run_opencode_fix(gh_issue, repo_path)
                        fixer_state.last_processed[issue_key] = datetime.now().isoformat()
                        
                        if success:
                            logger.info(f"Opencode fix succeeded for {issue_key}")
                        else:
                            logger.warning(f"Opencode fix failed for {issue_key}")
                    else:
                        logger.error(f"Failed to clone {repo_name}")
            
            save_state(fixer_state)
            
        except KeyboardInterrupt:
            logger.info("Worker stopped")
            break
        except Exception as e:
            logger.error(f"Worker error: {e}", exc_info=True)
        
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()