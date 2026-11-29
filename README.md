# Fixer

Two-service stack: a static frontend that renders GitHub issues from a JSON file, and a backend worker that runs an agent (opencode) to fix each open issue and push PRs.

## Prerequisites

- Docker + Docker Compose
- A Groq API key (`GROQ_API_KEY`)
- GitHub token with repo/PR scopes (`GITHUB_TOKEN`)
- opencode binary (mounted into backend)

## Setup

1. Clone this repo.
2. Create the data directory and seed issues file:
   ```bash
   mkdir -p data frontend
   cp dashboard.html frontend/index.html
   echo '[]' > data/issues.json
   ```
3. Set environment variables (create `.env`):
   ```bash
   GROQ_API_KEY=your_groq_key
   GITHUB_TOKEN=your_github_token
   ```
4. Ensure `worker.py` paths match your mount (default `/DATA/AppData/sortie`).
5. Place the opencode binary at the path mounted in `docker-compose.yml` (default `/tmp/kilo/sortie-build-opencode/sortie`), or edit the mount.
6. Start:
   ```bash
   docker compose up -d
   ```

## Usage

- Frontend: http://localhost:7678
- Issues are read from `data/issues.json`; the worker processes entries with `state: "open"`.
- Each processed issue is marked `done`/`failed` with results in the same file.

## Notes

- The frontend reads `/data/issues.json` via nginx; keep the data volume mounted.
- The backend requires the opencode binary and valid API keys to function.
