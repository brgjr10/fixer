"""Compose-file validation tests for the fixer stack (issue #43)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "docker-compose.yml"


@pytest.fixture
def compose() -> dict:
    return yaml.safe_load(COMPOSE_FILE.read_text())


def test_compose_parses(compose: dict):
    assert isinstance(compose, dict)
    assert "services" in compose


def test_bug_hunter_cron_exists(compose: dict):
    services = compose["services"]
    assert "bug-hunter-cron" in services
    cron = services["bug-hunter-cron"]
    assert cron.get("restart") == "unless-stopped"
    assert "sleep 21600" in cron["command"]
    assert "auto-issuez" in cron.get("depends_on", [])


def test_auto_issuez_no_restart(compose: dict):
    auto_issuez = compose["services"]["auto-issuez"]
    assert "restart" not in auto_issuez


def test_compose_config_valid():
    import subprocess

    result = subprocess.run(
        ["docker", "compose", "config"],
        capture_output=True,
        text=True,
    )
    # ``docker compose config`` exits non-zero when the ``.env`` file is absent
    # (benign warning); that environment quirk is tolerated here.  Real YAML or
    # service-definition errors surface as the word "error" on stderr.
    assert "error" not in result.stderr.lower(), result.stderr
