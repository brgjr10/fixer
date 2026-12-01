#!/usr/bin/env python3
"""
Auto-fixer for issues from bug hunt (auto-issuez).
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
from dataclasses import dataclass, field, asdict
from typing import Optional, List, Dict, Any, Set
from datetime import datetime
import uuid
from github import Github, GithubException

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).parent / "auto-issuez"))

from bug_hunter.models import CodeIssue, Severity, IssueStatus, GitHubIssue, BugHuntState, RepoState
from bug_hunter.config import BugHunterConfig, RepoConfig
from bug_hunter.auto_fix import AutoFixer, FixResult
from bug_hunter.github_client import GitHubClient

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Fixer's own state file (separate from bug_hunt_state.json)
STATE_FILE = Path("/data/.fixer_state.json")
# Bug hunt state file (mounted from auto-issuez)
BUG_HUNT_STATE_FILE = Path("/data/.bug_hunt_state.json")

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
# Use whichever API key is available
API_KEY = OPENROUTER_API_KEY if OPENROUTER_API_KEY and OPENROUTER_API_KEY != "your_key_here" else GROQ_API_KEY
# The opencode binary is mounted at /usr/local/bin/opencode (it's actually the 'sortie' binary)
OPENCODE_CMD = "opencode"
MODEL = "openrouter/qwen/qwq-32b:free"
MAX_TURNS = 5
POLL_INTERVAL = 60


@dataclass
class FixerState:
    """Tracks fixer state across runs."""
    issues: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    last_processed: Dict[str, str] = field(default_factory=dict)
    fixed_issue_ids: Set[str] = field(default_factory=set)  # Track issue IDs that have been fixed and PR'd
    pr_cache: Dict[str, int] = field(default_factory=dict)  # Map issue_key -> PR number

    def to_dict(self) -> Dict[str, Any]:
        return {
            "issues": self.issues,
            "last_processed": self.last_processed,
            "fixed_issue_ids": list(self.fixed_issue_ids),
            "pr_cache": self.pr_cache,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FixerState":
        return cls(
            issues=data.get("issues", {}),
            last_processed=data.get("last_processed", {}),
            fixed_issue_ids=set(data.get("fixed_issue_ids", [])),
            pr_cache=data.get("pr_cache", {}),
        )


def load_state() -> FixerState:
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE) as f:
                data = json.load(f)
            return FixerState.from_dict(data)
        except Exception as e:
            logger.warning(f"Failed to load state: {e}")
    return FixerState()


def save_state(state: FixerState):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE, 'w') as f:
        json.dump(state.to_dict(), f, indent=2)


def get_repo_config(repo_full_name: str, config: BugHunterConfig) -> Optional[RepoConfig]:
    """Get repo config for a repository."""
    for rc in config.repos:
        if rc.path == repo_full_name:
            return rc
    return None


def get_default_branch(repo_config: RepoConfig, github_token: str) -> str:
    """Get the default branch for a repository.
    
    Priority:
    1. repo_config.default_branch if set
    2. Fetch from GitHub API
    3. Fall back to "main"
    """
    if repo_config.default_branch:
        return repo_config.default_branch
    
    # Try to fetch from GitHub API
    try:
        owner, repo_name = repo_config.path.split("/")
        client = GitHubClient(
            token=github_token,
            owner=owner,
            repo=repo_name,
            timeout=30,
            max_retries=3
        )
        default_branch = client.get_default_branch()
        logger.info(f"Fetched default branch for {repo_config.path}: {default_branch}")
        return default_branch
    except Exception as e:
        logger.warning(f"Failed to fetch default branch for {repo_config.path}: {e}, falling back to 'main'")
        return "main"


def process_repo_fixes(repo_config: RepoConfig, repo_state: RepoState, github_token: str, fixer_state: FixerState) -> List[FixResult]:
    """Process auto-fixable issues for a single repository."""
    results = []
    
    # Get the default branch for this repo
    default_branch = get_default_branch(repo_config, github_token)
    
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_path = Path(tmpdir)
        logger.info(f"Cloning {repo_config.path}...")
        
        try:
            # Clone repo
            repo_url = f"https://{github_token}@github.com/{repo_config.path}.git"
            clone_path = temp_path / repo_config.name
            result = subprocess.run(
                ["git", "clone", "--depth", "1", repo_url, str(clone_path)],
                capture_output=True, timeout=120
            )
            if result.returncode != 0:
                logger.error(f"Failed to clone {repo_config.path}: {result.stderr.decode()}")
                return results
        except Exception as e:
            logger.error(f"Clone error for {repo_config.path}: {e}")
            return results
        
        # Run auto-fixer on the cloned repo
        logger.info(f"Running auto-fixer on {repo_config.name}...")
        fixer = AutoFixer(clone_path)
        
        # Use bug hunt issues (CodeIssue objects) directly - filter by unique ID
        code_issues = [issue for issue in repo_state.issues if issue.status == IssueStatus.OPEN]
        
        # Log total open issues
        logger.info(f"Found {len(code_issues)} open issues for {repo_config.path}")
        
        # Count issues per tool
        tool_counts = {}
        for issue in code_issues:
            tool_counts[issue.tool] = tool_counts.get(issue.tool, 0) + 1
        logger.info(f"Issues per tool: {tool_counts}")
        
        # Filter out issues already fixed and PR'd (using unique issue ID)
        new_issues = [issue for issue in code_issues if issue.id not in fixer_state.fixed_issue_ids]
        
        # Count new issues per tool
        new_tool_counts = {}
        for issue in new_issues:
            new_tool_counts[issue.tool] = new_tool_counts.get(issue.tool, 0) + 1
        logger.info(f"New issues per tool (not yet fixed): {new_tool_counts}")
        
        if not new_issues:
            logger.info(f"No new issues to fix for {repo_config.path}")
            return results
        
        if new_issues:
            fix_results = fixer.fix_all(new_issues)
            
            # Log fix_all results
            for tool, fix_result in fix_results.items():
                logger.info(f"Fix result for {tool}: success={fix_result.success}, issues_fixed={fix_result.issues_fixed}, errors={fix_result.error}, modified_files={fix_result.modified_files}")
            
            for tool, fix_result in fix_results.items():
                results.append(fix_result)
                if fix_result.success and fix_result.issues_fixed > 0:
                    logger.info(f"Fixed {fix_result.issues_fixed} issues with {tool} in {repo_config.path}")
                    
                    # Create PR for fixes
                    try:
                        owner, repo_name = repo_config.path.split("/")
                        client = GitHubClient(
                            token=github_token, 
                            owner=owner, 
                            repo=repo_name,
                            timeout=30,
                            max_retries=3
                        )
                        
                        # Build fixes list with unique issue IDs
                        fixes_for_pr = []
                        issue_ids_for_pr = []
                        for issue in new_issues:
                            if issue.tool == tool and issue.fix_available:
                                fixes_for_pr.append({
                                    "tool": tool,
                                    "file": issue.file_path,
                                    "line": issue.line_number,
                                    "message": issue.message,
                                    "issue_id": issue.id,  # Include unique ID in PR body
                                })
                                issue_ids_for_pr.append(issue.id)
                        
                        if fixes_for_pr:
                            # Check for existing PR BEFORE creating branch
                            logger.info(f"Checking for existing PR for issue IDs: {issue_ids_for_pr} with branch prefix: {repo_config.branch_prefix}")
                            existing_pr = client.find_existing_fixer_pr(
                                repo_config.branch_prefix, 
                                issue_ids_for_pr,
                                base_branch=default_branch
                            )
                            
                            if existing_pr:
                                logger.info(f"Existing PR found for these issues: #{existing_pr['number']} ({existing_pr.get('html_url', 'no URL')}) - skipping PR creation")
                                # Mark issues as fixed in state
                                for issue_id in issue_ids_for_pr:
                                    fixer_state.fixed_issue_ids.add(issue_id)
                                continue
                            
                            logger.info(f"No existing PR found, proceeding to create branch and PR")
                            
                            # Create branch - handle case where branch already exists
                            branch_name = f"{repo_config.branch_prefix}{uuid.uuid4().hex[:8]}"
                            max_branch_retries = 3
                            for attempt in range(max_branch_retries):
                                try:
                                    client.create_branch(branch_name, default_branch)
                                    logger.info(f"Created branch: {branch_name}")
                                    break
                                except Exception as e:
                                    if "already exists" in str(e).lower() or "reference already exists" in str(e).lower():
                                        logger.warning(f"Branch {branch_name} already exists (attempt {attempt + 1}/{max_branch_retries}), generating new name")
                                        branch_name = f"{repo_config.branch_prefix}{uuid.uuid4().hex[:8]}"
                                        if attempt == max_branch_retries - 1:
                                            logger.error(f"Failed to create unique branch after {max_branch_retries} attempts")
                                            raise
                                    else:
                                        raise
                            
                            # Commit modified files to the branch
                            if fix_result.modified_files:
                                logger.info(f"Committing {len(fix_result.modified_files)} modified files to branch {branch_name}")
                                for file_path in fix_result.modified_files:
                                    try:
                                        # Read the file content from the local clone
                                        full_path = clone_path / file_path
                                        if full_path.exists():
                                            content = full_path.read_text(encoding='utf-8')
                                            logger.info(f"Committing {file_path} ({len(content)} chars)")
                                            
                                            # Get the SHA of the file on the base branch (if it exists)
                                            sha = None
                                            try:
                                                file_info = client.get_file_content(file_path, branch=default_branch)
                                                if file_info:
                                                    sha = file_info.get("sha")
                                            except Exception:
                                                pass  # File doesn't exist on base branch
                                            
                                            client.update_file(
                                                path=file_path,
                                                content=content,
                                                message=f"Auto-fix: {tool} fix for {file_path}",
                                                branch=branch_name,
                                                sha=sha
                                            )
                                        else:
                                            logger.warning(f"File not found in clone: {file_path}")
                                    except Exception as e:
                                        logger.error(f"Failed to commit {file_path}: {e}")
                            
                            pr = client.create_pr_for_fixes(branch_name, fixes_for_pr, default_branch)
                            pr_number = pr.get("number")
                            pr_url = pr.get("html_url")
                            logger.info(f"Created auto-fix PR #{pr_number}: {pr_url}")
                            
                            # Track successfully fixed issue IDs and PR
                            for issue_id in issue_ids_for_pr:
                                fixer_state.fixed_issue_ids.add(issue_id)
                            # Cache PR number by issue key (first issue ID as key)
                            if issue_ids_for_pr:
                                issue_key = f"{repo_config.path}:{issue_ids_for_pr[0]}"
                                fixer_state.pr_cache[issue_key] = pr_number
                    
                    except Exception as e:
                        logger.error(f"Failed to create PR for {repo_config.path}: {e}")
    
    return results


def run_opencode_fix(issue: GitHubIssue, repo_path: Path) -> bool:
    """Use opencode to fix an issue."""
    if not API_KEY:
        logger.error("No API key available for opencode (need GROQ_API_KEY or OPENROUTER_API_KEY)")
        return False
    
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
    env["OPENROUTER_API_KEY"] = API_KEY
    env["OPENAI_BASE_URL"] = "https://openrouter.ai/api/v1"
    env["OPENAI_API_KEY"] = API_KEY
    
    try:
        result = subprocess.run(
            cmd + [prompt],
            capture_output=True, timeout=300, env=env, cwd=repo_path
        )
        if result.returncode != 0:
            logger.error(f"Opencode fix failed (exit {result.returncode}): {result.stderr.decode().strip()}")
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
    logger.info(f"Using API key: {'OPENROUTER' if OPENROUTER_API_KEY and OPENROUTER_API_KEY != 'your_key_here' else 'GROQ' if GROQ_API_KEY else 'NONE'}")
    
    if not GITHUB_TOKEN:
        logger.error("GITHUB_TOKEN not set")
        sys.exit(1)
    
    # Load config from shared volume path
    config = BugHunterConfig.from_file(Path("/data/bug_hunter_config.json"))
    
    fixer_state = load_state()
    
    while True:
        try:
            # Load bug hunt state from the mounted file
            if not BUG_HUNT_STATE_FILE.exists():
                logger.warning(f"{BUG_HUNT_STATE_FILE} not found, waiting...")
                time.sleep(POLL_INTERVAL)
                continue
            
            state = BugHuntState.load(BUG_HUNT_STATE_FILE)
            
            # Process each repo from config
            for repo_config in config.repos:
                if not repo_config.enabled:
                    continue
                
                # Find matching repo_state
                repo_state = next((r for r in state.repos if r.path == repo_config.path), None)
                if not repo_state:
                    logger.warning(f"No state found for {repo_config.path}")
                    continue
                
                # Process auto-fixable issues using built-in tool fixers
                logger.info(f"Processing fixes for {repo_config.path}...")
                try:
                    results = process_repo_fixes(repo_config, repo_state, GITHUB_TOKEN, fixer_state)
                except Exception as e:
                    logger.error(f"Error processing fixes for {repo_config.path}: {e}", exc_info=True)
                    # Continue to next repo instead of stopping
                    continue
                
                # For issues not fixable by tools, try opencode (GitHub issues)
                for gh_issue in repo_state.open_prs:
                    if gh_issue.state != "open":
                        continue
                    
                    issue_key = f"{repo_config.path}:{gh_issue.number}"
                    if issue_key in fixer_state.last_processed:
                        continue
                    
                    # Check if already handled by auto-fixer
                    handled = False
                    for r in results:
                        if r.success and r.issues_fixed > 0:
                            handled = True
                            break
                    
                    if handled:
                        fixer_state.last_processed[issue_key] = datetime.now().isoformat()
                        continue
                    
                    # Try opencode for complex fixes
                    logger.info(f"Attempting opencode fix for {issue_key}")
                    repo_path = Path(f"/tmp/fixer_repos/{repo_config.path.replace('/', '_')}")
                    
                    try:
                        if clone_repo(GITHUB_TOKEN, repo_config.path, repo_path):
                            success = run_opencode_fix(gh_issue, repo_path)
                            fixer_state.last_processed[issue_key] = datetime.now().isoformat()
                            
                            if success:
                                logger.info(f"Opencode fix succeeded for {issue_key}")
                            else:
                                logger.warning(f"Opencode fix failed for {issue_key}")
                        else:
                            logger.error(f"Failed to clone {repo_config.path}")
                    except Exception as e:
                        logger.error(f"Error in opencode fix for {issue_key}: {e}")
                        fixer_state.last_processed[issue_key] = datetime.now().isoformat()
                        # Continue to next issue
                        continue
            
            save_state(fixer_state)
            
        except KeyboardInterrupt:
            logger.info("Worker stopped")
            break
        except Exception as e:
            logger.error(f"Worker error: {e}", exc_info=True)
        
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
