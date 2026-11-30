#!/usr/bin/env python3
"""
Standalone fixer runner - processes auto-issuez issues and creates fix PRs.
Can be run manually or as a cron job.
"""

import os
import sys
import asyncio
import logging
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
    load_dotenv(Path(__file__).parent.parent / "auto-issuez" / ".env")
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).parent.parent / "auto-issuez"))

from bug_hunter.models import BugHuntState, CodeIssue, Severity, IssueStatus
from bug_hunter.config import BugHunterConfig
from bug_hunter.github_client import GitHubClient
from bug_hunter.auto_fix import AutoFixer

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


async def run_fixer(state_file: Path = Path("../auto-issuez/.bug_hunt_state.json")):
    """Run the fixer on all open issues in the state file."""
    
    if not state_file.exists():
        logger.error(f"State file not found: {state_file}")
        return
    
    config = BugHunterConfig.from_env()
    github_client = GitHubClient(config.github_token)
    
    auto_fixer = AutoFixer(github_client, {
        "auto_fix_enabled": config.auto_fix_enabled,
        "max_fixes_per_pr": config.max_fixes_per_pr,
        "auto_fix_require_review": config.auto_fix_require_review,
    })
    
    state = BugHuntState.load(state_file)
    
    total_prs = 0
    total_fixed = 0
    
    for repo_name, repo_state in state.repos.items():
        repo_config = next((r for r in config.repos if r.full_name == repo_name), None)
        if not repo_config:
            repo_config = type('RepoConfig', (), {
                'owner': repo_name.split('/')[0],
                'name': repo_name.split('/')[1],
                'enabled': True
            })()
        
        if not repo_config.enabled:
            continue
        
        try:
            repo = github_client.get_repo(repo_config.owner, repo_config.name)
        except Exception as e:
            logger.error(f"Failed to get repo {repo_name}: {e}")
            continue
        
        # Collect auto-fixable issues
        fixable_issues = []
        for fp, gh_issue in repo_state.known_issues.items():
            if gh_issue.state != IssueStatus.OPEN:
                continue
            
            # Parse source_location_key
            parts = gh_issue.source_location_key.split(':')
            if len(parts) < 3:
                continue
            
            file_path = parts[0]
            line_number = int(parts[1]) if parts[1].isdigit() else 0
            rule_id = ':'.join(parts[2:])
            
            labels = gh_issue.labels
            tool = next((l for l in labels if l not in [
                'bug','automated','critical','high','medium','low','fixed',
                'security','performance','style','documentation','duplicate'
            ]), 'unknown')
            
            severity = next((l for l in labels if l in ['critical','high','medium','low']), 'medium')
            
            code_issue = CodeIssue(
                file_path=file_path,
                line_number=line_number,
                column=0,
                rule_id=rule_id,
                message='',
                severity=Severity(severity),
                tool=tool,
                code_snippet='',
                suggested_fix=None,
                confidence=1.0
            )
            
            if auto_fixer.can_auto_fix(code_issue):
                fixable_issues.append(code_issue)
        
        if fixable_issues:
            logger.info(f"Found {len(fixable_issues)} auto-fixable issues in {repo_name}")
            
            # Group by tool and create PRs
            from collections import defaultdict
            by_tool = defaultdict(list)
            for issue in fixable_issues:
                by_tool[issue.tool].append(issue)
            
            for tool, issues in by_tool.items():
                result = auto_fixer.create_fix_pr(repo, issues)
                if result.success:
                    total_prs += 1
                    total_fixed += len(issues)
                    logger.info(f"Created auto-fix PR #{result.pr_number}: {result.pr_url}")
                else:
                    logger.warning(f"Auto-fix failed for {repo_name} ({tool}): {result.error}")
    
    logger.info(f"Fixer complete: {total_prs} PRs created, {total_fixed} issues fixed")
    return total_prs, total_fixed


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run auto-fixer on bug hunt issues")
    parser.add_argument("--state-file", default="../auto-issuez/.bug_hunt_state.json", help="Path to bug hunt state file")
    args = parser.parse_args()
    
    asyncio.run(run_fixer(Path(args.state_file)))