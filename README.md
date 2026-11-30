# Fixer

Automatic fixer for issues created by [auto-issuez](https://github.com/brgjr10/auto-issuez). 
Reads from `.bug_hunt_state.json`, finds auto-fixable issues, and creates PRs with fixes using:
- Built-in tool fixers (ruff, eslint, golangci-lint, clippy)
- AI-powered fixes via opencode (Groq API)

## Prerequisites

- Python 3.11+
- GitHub token with `repo` scope (`GH_PAT` or `GITHUB_TOKEN`)
- Groq API key (`GROQ_API_KEY`) - for opencode-based fixes
- opencode binary (optional, for AI fixes)

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
pip install -e ../auto-issuez
```

### 2. Configure Environment

Copy `.env.example` to `.env` and fill in your keys:

```bash
cp .env.example .env
# Edit .env with your GH_PAT and GROQ_API_KEY
```

### 3. Run Fixer (Standalone)

```bash
# Fix all auto-fixable issues in the state file
python run_fixer.py --state-file ../auto-issuez/.bug_hunt_state.json
```

### 4. Run Fixer (Docker)

```bash
docker compose up -d
```

- Frontend dashboard: http://localhost:7678
- Reads issues from `../auto-issuez/.bug_hunt_state.json`

## Integration with auto-issuez

The fixer integrates with auto-issuez in two ways:

### A. Built-in Auto-fix (in auto-issuez workflow)
Auto-issuez's main workflow already runs the auto-fixer for issues found during scanning. It creates PRs for:
- Ruff fixable rules (E, W, F, I, C4, UP, B, SIM, T20)
- ESLint fixable rules
- golangci-lint fixable rules
- Clippy fixable rules

### B. Continuous Fixer Service (this repo)
Runs as a separate service (Docker or standalone) that:
1. Polls `.bug_hunt_state.json` for open issues
2. Applies built-in tool fixes
3. Uses opencode (Groq) for complex fixes requiring code understanding
4. Creates PRs with fixes
5. Updates issue status in the dashboard

## Dashboard

The frontend (`frontend/index.html`) provides a dashboard showing:
- All issues from auto-issuez state file
- Filterable by repo, status, severity, tool
- Auto-fixable issues highlighted
- Fix history per issue
- Repository summary with stats

Access via Docker at http://localhost:7678 or deploy to GitHub Pages.

## Configuration

Environment variables (`.env`):

| Variable | Required | Description |
|----------|----------|-------------|
| `GH_PAT` | Yes | GitHub Classic PAT with `repo` scope |
| `GITHUB_TOKEN` | Alternative | GitHub token (for single-repo) |
| `GROQ_API_KEY` | For AI fixes | Groq API key for opencode |
| `GITHUB_REPO` | No | Specific repo to fix (owner/repo) |

## How It Works

1. **State Loading**: Reads `.bug_hunt_state.json` from auto-issuez
2. **Issue Parsing**: Extracts `file_path`, `line_number`, `rule_id`, `tool`, `severity` from GitHub issue metadata
3. **Fixability Check**: Determines if issue can be auto-fixed by tool or needs AI
4. **Fix Application**: 
   - Tool fixers: Runs ruff/eslint/golangci-lint/clippy --fix on affected files
   - AI fixer: Uses opencode with Groq to generate fix
5. **PR Creation**: Creates PR with fixes, adds `auto-fix` and `needs-review` labels
6. **Status Update**: Tracks fix attempts in dashboard

## License

MIT