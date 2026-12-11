"""Structural tests for .github/workflows/dependabot-auto-merge.yml.

The job approves Dependabot PRs and enables GitHub auto-merge. It must not wait
for CI with ``gh pr checks --watch``: that command also waits for the job's own
check run, so the job deadlocks until its timeout and the PR never merges.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

AUTO_MERGE_YML_PATH = (
    pathlib.Path(__file__).resolve().parents[2]
    / ".github"
    / "workflows"
    / "dependabot-auto-merge.yml"
)


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    """Load dependabot-auto-merge.yml once for all tests in this module."""
    return yaml.safe_load(AUTO_MERGE_YML_PATH.read_text())  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def job(workflow: dict[str, Any]) -> dict[str, Any]:
    """Return the auto-merge job."""
    return workflow["jobs"]["auto-merge"]  # type: ignore[no-any-return]


def _run_scripts(job: dict[str, Any]) -> list[str]:
    return [step["run"] for step in job["steps"] if "run" in step]


def test_job_runs_only_for_dependabot(job: dict[str, Any]) -> None:
    assert job["if"] == "github.actor == 'dependabot[bot]'"


def test_job_does_not_wait_for_its_own_check_run(job: dict[str, Any]) -> None:
    for script in _run_scripts(job):
        assert "--watch" not in script, (
            "gh pr checks --watch also waits for this job's own check run and "
            "deadlocks; GitHub auto-merge already waits for the required checks"
        )


def test_job_approves_and_enables_squash_auto_merge(job: dict[str, Any]) -> None:
    script = "\n".join(_run_scripts(job))
    assert 'gh pr review --approve "${PR_URL}"' in script
    assert 'gh pr merge --squash --auto "${PR_URL}"' in script


def test_job_has_a_short_timeout(job: dict[str, Any]) -> None:
    assert job["timeout-minutes"] <= 10


def test_job_does_not_check_out_pr_code(job: dict[str, Any]) -> None:
    uses = [step.get("uses", "") for step in job["steps"]]
    assert not any(u.startswith("actions/checkout@") for u in uses)


def test_no_id_token_permission(workflow: dict[str, Any], job: dict[str, Any]) -> None:
    assert "id-token" not in workflow.get("permissions", {})
    assert "id-token" not in job.get("permissions", {})
    assert job["permissions"] == {"contents": "write", "pull-requests": "write"}
