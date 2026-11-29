#!/usr/bin/env python3
"""
Minimal replacement for sortie worker.
Polls issues.json, runs opencode on open issues, updates status.
"""

import json
import subprocess
import time
import os
import sys
import urllib.request
import json as _json
from datetime import datetime
from pathlib import Path

ISSUES_FILE = Path("/frontend/issues.json")
OPENCODE_CMD = "opencode"
MODEL = "groq/openai/gpt-oss-20b"
MAX_TURNS = 5
POLL_INTERVAL = 15  # seconds
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "brgjr10/fixer")

SYSTEM_PROMPT = """You are a senior software engineer. Resolve the issue.

IMPORTANT: Available tools are limited to file operations (read, write, edit, glob, grep, bash).
Do NOT call any tool named "search" — it is not available.
Use `glob` and `grep` for searching code, `read`/`write`/`edit` for file changes.

Work on this issue and produce a working fix. Do not edit unrelated files.
"""

def load_issues():
    with open(ISSUES_FILE) as f:
        return json.load(f)

def save_issues(issues):
    with open(ISSUES_FILE, 'w') as f:
        json.dump(issues, f, indent=2)

def fetch_github_issues():
    try:
        headers = {"Accept": "application/vnd.github+json"}
        if GITHUB_TOKEN:
            headers["Authorization"] = f"token {GITHUB_TOKEN}"
        if GITHUB_REPO:
            url = f"https://api.github.com/repos/{GITHUB_REPO}/issues?state=open&per_page=50"
        else:
            url = "https://api.github.com/issues?state=open&per_page=50"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            data = _json.loads(r.read())
    except Exception as e:
        print(f"GitHub fetch error: {e}", flush=True)
        return
    try:
        issues = load_issues()
    except Exception:
        issues = []
    existing = { (i.get("github_id") or i.get("identifier")): i for i in issues }
    for gi in data:
        gid = gi.get("id")
        key = str(gid)
        if key in existing:
            ex = existing[key]
            ex["title"] = gi.get("title", ex.get("title"))
            ex["description"] = gi.get("body") or ex.get("description", "")
            ex["labels"] = [l.get("name") for l in gi.get("labels", [])]
        else:
            issues.append({
                "github_id": gid,
                "identifier": f"{GITHUB_REPO or gi.get('repository',{}).get('full_name','issue')}#{gi.get('number')}",
                "title": gi.get("title", ""),
                "description": gi.get("body") or "",
                "labels": [l.get("name") for l in gi.get("labels", [])],
                "state": "open",
            })
    save_issues(issues)

def build_prompt(issue):
    desc = issue.get('description', '')
    return f"""Resolve {issue['identifier']}: {issue['title']}

{desc if desc else ''}

{SYSTEM_PROMPT}"""

def run_opencode(prompt):
    cmd = [
        OPENCODE_CMD, "run",
        "--format", "json",
        "--standalone",
        "--model", MODEL,
        "--dangerously-skip-permissions",
        "--"
    ]
    env = os.environ.copy()
    env["GROQ_API_KEY"] = os.environ.get("GROQ_API_KEY", "")
    env["OPENAI_BASE_URL"] = "https://api.groq.com/openai/v1"
    env["OPENAI_API_KEY"] = os.environ.get("GROQ_API_KEY", "")
    
    result = subprocess.run(
        cmd, input=prompt.encode(),
        capture_output=True, timeout=300, env=env
    )
    return result.returncode == 0, result.stdout.decode(), result.stderr.decode()

def process_issue(issue):
    print(f"[{datetime.now()}] Processing {issue['identifier']}: {issue['title']}", flush=True)
    issue['state'] = 'in_progress'
    issue['started_at'] = datetime.now().isoformat()
    save_issues(issues)
    
    prompt = build_prompt(issue)
    success, stdout, stderr = run_opencode(prompt)
    
    issue['state'] = 'done' if success else 'failed'
    issue['completed_at'] = datetime.now().isoformat()
    issue['last_result'] = {'success': success, 'stdout': stdout[-2000:], 'stderr': stderr[-2000:]}
    save_issues(issues)
    
    print(f"[{datetime.now()}] {issue['identifier']} -> {issue['state']}", flush=True)
    return success

def main():
    print(f"Worker started. Polling {ISSUES_FILE} every {POLL_INTERVAL}s", flush=True)
    print(f"Model: {MODEL}, Max turns: {MAX_TURNS}", flush=True)
    
    while True:
        try:
            fetch_github_issues()
            global issues
            issues = load_issues()
            
            open_issues = [i for i in issues if i.get('state') == 'open']
            for issue in open_issues:
                process_issue(issue)
                time.sleep(2)  # brief pause between issues
            
            time.sleep(POLL_INTERVAL)
            
        except KeyboardInterrupt:
            print("\nWorker stopped.", flush=True)
            break
        except Exception as e:
            print(f"Error: {e}", flush=True)
            time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    main()