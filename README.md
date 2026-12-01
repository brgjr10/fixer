# Fixer Stack

Complete automatic issue fixing stack: **auto-issuez** (detection) → **fixer-backend** (fixing) → **frontend** (dashboard).

## Architecture

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────┐
│  auto-issuez    │────▶│  fixer-backend   │────▶│  frontend   │
│  (scanner)      │     │  (fixer service) │     │  (dashboard)│
└─────────────────┘     └──────────────────┘     └─────────────┘
        │                       │                       │
        ▼                       ▼                       ▼
   .bug_hunt_state.json    Creates PRs with       Real-time
   GitHub Issues           fixes + dashboard       issue tracking
                           updates
```

### Components

| Component | Role | Port |
|-----------|------|------|
| **auto-issuez** | Scans repos, creates GitHub issues for findings | — |
| **fixer-backend** | Polls state file, applies fixes, creates PRs | 7678 (API) |
| **frontend** | Dashboard showing issues, fix status, history | 3000 (dev) / 80 (prod) |

---

## New Features

### PR Deduplication
- Prevents duplicate PRs for the same issue
- Tracks fix attempts per issue in dashboard
- Skips issues already fixed or in-progress

### Default Branch Detection
- Automatically detects `main`, `master`, `develop`, `trunk`
- Uses GitHub API to find repository default branch
- Falls back gracefully if API unavailable

### Resilience Improvements
- Exponential backoff on GitHub API rate limits
- Retry logic for transient network failures
- Circuit breaker for persistent errors
- Graceful degradation when Groq/opencode unavailable

---

## Docker Compose Stack

Run all three services together:

```bash
# From fixer directory
docker compose up -d
```

### Services

```yaml
services:
  auto-issuez:
    build: ../auto-issuez
    volumes:
      - ../auto-issuez:/app
      - ./data:/data
    environment:
      - GH_PAT=${GH_PAT}
      - GITHUB_TOKEN=${GITHUB_TOKEN}
    profiles: ["scan"]

  fixer-backend:
    build: .
    ports:
      - "7678:7678"
    volumes:
      - ../auto-issuez/.bug_hunt_state.json:/app/.bug_hunt_state.json:ro
      - ./data:/app/data
    environment:
      - GH_PAT=${GH_PAT}
      - GITHUB_TOKEN=${GITHUB_TOKEN}
      - GROQ_API_KEY=${GROQ_API_KEY}
      - FIXER_POLL_INTERVAL=300
    depends_on:
      - auto-issuez

  frontend:
    build: ./frontend
    ports:
      - "3000:3000"
    environment:
      - VITE_API_URL=http://localhost:7678
    depends_on:
      - fixer-backend
```

### Access Points

| Service | URL |
|---------|-----|
| Frontend Dashboard | http://localhost:3000 |
| Backend API | http://localhost:7678 |
| API Docs | http://localhost:7678/docs |

---

## GitHub Actions Workflows

### Available Workflows

| Workflow | File | Purpose |
|----------|------|---------|
| **scan-and-fix** | `.github/workflows/scan-and-fix.yml` | Full scan + auto-fix on schedule/PR |
| **fixer-continuous** | `.github/workflows/fixer-continuous.yml` | Background fixer service |
| **dashboard-deploy** | `.github/workflows/dashboard-deploy.yml` | Deploy frontend to GitHub Pages |

### Enable/Disable Workflows

**Enable a workflow:**
```bash
# Rename from .disabled to .yml
mv .github/workflows/fixer-continuous.yml.disabled .github/workflows/fixer-continuous.yml
git add .github/workflows/fixer-continuous.yml
git commit -m "Enable continuous fixer workflow"
git push
```

**Disable a workflow:**
```bash
# Rename from .yml to .disabled
mv .github/workflows/fixer-continuous.yml .github/workflows/fixer-continuous.yml.disabled
git add .github/workflows/fixer-continuous.yml.disabled
git rm .github/workflows/fixer-continuous.yml
git commit -m "Disable continuous fixer workflow"
git push
```

### Workflow Triggers

```yaml
# scan-and-fix: Runs on schedule (daily 2 AM UTC) + on PR to main
on:
  schedule:
    - cron: '0 2 * * *'
  pull_request:
    branches: [main, master]

# fixer-continuous: Runs every 5 minutes as background job
on:
  schedule:
    - cron: '*/5 * * * *'
  workflow_dispatch:  # Manual trigger
```

---

## Environment Variables

### Required (All Services)

| Variable | Description | Services |
|----------|-------------|----------|
| `GH_PAT` | GitHub Classic PAT with `repo` scope | All |
| `GITHUB_TOKEN` | Alternative: GitHub token (single repo) | All |

### Backend Only

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GROQ_API_KEY` | For AI fixes | — | Groq API key for opencode |
| `FIXER_POLL_INTERVAL` | No | 300 | Seconds between state file polls |
| `FIXER_MAX_RETRIES` | No | 3 | Max retry attempts for failed fixes |
| `FIXER_BACKOFF_BASE` | No | 2 | Exponential backoff base (seconds) |
| `DEFAULT_BRANCH_OVERRIDE` | No | auto | Force specific default branch |

### Frontend Only

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `VITE_API_URL` | No | http://localhost:7678 | Backend API endpoint |
| `VITE_WS_URL` | No | ws://localhost:7678 | WebSocket for real-time updates |

### Auto-Issuez Only

| Variable | Required | Description |
|----------|----------|-------------|
| `AUTO_ISSUEZ_REPOS` | Yes | Comma-separated list of repos (owner/repo) |
| `AUTO_ISSUEZ_TOOLS` | No | Tools to run (ruff,eslint,golangci-lint,clippy) |
| `AUTO_ISSUEZ_SEVERITY_THRESHOLD` | No | Minimum severity (low/medium/high/critical) |

---

## Complete `.env.example`

```bash
# GitHub (required)
GH_PAT=ghp_xxxxxxxxxxxx
# GITHUB_TOKEN=gho_xxxxxxxxxxxx  # Alternative for single repo

# Groq for AI fixes (optional but recommended)
GROQ_API_KEY=gsk_xxxxxxxxxxxx

# Fixer Backend
FIXER_POLL_INTERVAL=300
FIXER_MAX_RETRIES=3
FIXER_BACKOFF_BASE=2
DEFAULT_BRANCH_OVERRIDE=  # Leave empty for auto-detect

# Frontend
VITE_API_URL=http://localhost:7678
VITE_WS_URL=ws://localhost:7678

# Auto-Issuez
AUTO_ISSUEZ_REPOS=owner/repo1,owner/repo2
AUTO_ISSUEZ_TOOLS=ruff,eslint,golangci-lint,clippy
AUTO_ISSUEZ_SEVERITY_THRESHOLD=medium
```

---

## Quick Start (Full Stack)

```bash
# 1. Clone all repos
git clone https://github.com/brgjr10/auto-issuez
git clone https://github.com/brgjr10/fixer

# 2. Configure environment
cd fixer
cp .env.example .env
# Edit .env with your keys

# 3. Start full stack
docker compose up -d

# 4. Access dashboard
open http://localhost:3000
```

---

## Standalone Usage

### Fixer Backend Only
```bash
pip install -r requirements.txt
pip install -e ../auto-issuez
python run_fixer.py --state-file ../auto-issuez/.bug_hunt_state.json
```

### Frontend Only (Development)
```bash
cd frontend
npm install
npm run dev  # http://localhost:5173
```

### Auto-Issuez Only
```bash
cd ../auto-issuez
pip install -e .
auto-issuez scan --repos owner/repo --output .bug_hunt_state.json
```

---

## License

MIT
