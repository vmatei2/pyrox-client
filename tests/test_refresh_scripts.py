"""Tests for the shell scripts the Refresh Data workflow runs, with curl and flyctl stubbed."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _run(script: str, *args: str, stubs: dict[str, str], tmp_path: Path):
    for name, body in stubs.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        stub.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "HEALTH_URL": "https://api.example.com/api/health",
        "FLY_APP": "example",
        "POLL_SECONDS": "0.1",
        "CALLS": str(tmp_path / "calls"),
    }
    return subprocess.run(
        [str(SCRIPTS / script), *args], env=env, capture_output=True, text=True, timeout=20
    )


@pytest.mark.parametrize(
    ("health", "expected_sha", "ok"),
    [
        ({"status": "ok", "artifact_sha256": "new"}, "new", True),
        # Healthy, but fell back to the previous artifact.
        ({"status": "ok", "artifact_sha256": "old"}, "new", False),
        ({"status": "ok"}, "new", False),
        ({"status": "starting", "artifact_sha256": "new"}, "new", False),
        ({"status": "ok", "artifact_sha256": "old"}, "", True),
        (None, "new", False),
    ],
)
def test_wait_for_api(health: dict | None, expected_sha: str, ok: bool, tmp_path: Path) -> None:
    # curl writes the response to the path after --output, or fails when the API is down.
    curl = "exit 22"
    if health is not None:
        curl = (
            'while [ "$1" != --output ]; do shift; done\n'
            f"echo '{json.dumps(health)}' > \"$2\""
        )

    result = _run("wait_for_api.sh", "1", expected_sha, stubs={"curl": curl}, tmp_path=tmp_path)

    assert (result.returncode == 0) is ok, result.stderr


def test_restart_handles_started_and_stopped_machines(tmp_path: Path) -> None:
    machines = json.dumps([{"id": "a", "state": "started"}, {"id": "b", "state": "stopped"}])
    flyctl = f'[ "$1" = machines ] && echo \'{machines}\' || echo "$@" >> "$CALLS"'

    result = _run("restart_fly_machines.sh", stubs={"flyctl": flyctl}, tmp_path=tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls").read_text().splitlines() == [
        "machine restart a --app example",
        "machine start b --app example",
    ]


@pytest.mark.parametrize("machines", [[], [{"id": "a", "state": "destroying"}]])
def test_restart_fails_when_there_is_nothing_it_can_refresh(machines, tmp_path: Path) -> None:
    flyctl = f"echo '{json.dumps(machines)}'"

    result = _run("restart_fly_machines.sh", stubs={"flyctl": flyctl}, tmp_path=tmp_path)

    assert result.returncode == 1
