# Fixer

Simple two-service stack: a static frontend that renders GitHub issues from a JSON file, and a backend worker that runs an agent (opencode) to fix each open issue and push PRs.

## Services

- `frontend` — nginx serving `dashboard.html` + `data/issues.json`
- `backend` — python worker polling `issues.json`, invoking opencode per open issue

## Files

- `docker-compose.yml` — stack definition
- `dashboard.html` — frontend
- `worker.py` — backend agent worker
- `issues.json` — issue data (static file updated by frontend pipeline)

## Run

```bash
docker compose up -d
```

Frontend: http://localhost:7678
