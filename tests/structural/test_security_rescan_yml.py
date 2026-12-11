"""Structural tests for .github/workflows/security-rescan.yml (Phase 6 / SEC-07).

Asserts: daily cron trigger, workflow_dispatch, no id-token:write, matrix over derived
tags, SARIF upload step, issue-creator script invoked, Trivy action SHA-pinned,
bootstrap-graceful probe step, ubuntu-24.04 runner, minimal permissions block.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

SECURITY_RESCAN_YML_PATH = (
    pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "security-rescan.yml"
)

# Shape-only pin check (Pitfall #5 / #101 recurrence fix): assert every `uses:`
# is pinned to a full 40-char lowercase-hex commit SHA, never a specific SHA
# value — hardcoding the value guarantees the test breaks on exactly the
# Dependabot bump it exists to permit. See test_workflow_digest_pins.py for
# the repo-wide version of this same shape check.
SHA_PIN_PATTERN: re.Pattern[str] = re.compile(r"@[0-9a-f]{40}(?:\s|$)")

EXPECTED_CRON = "17 6 * * *"

# ---------------------------------------------------------------------------
# Module-level fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    """Load security-rescan.yml once and share across all tests in this module."""
    return yaml.safe_load(SECURITY_RESCAN_YML_PATH.read_text())  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _get_on_block(workflow: dict[str, Any]) -> dict[str, Any]:
    """Return the ``on:`` trigger block, handling PyYAML's YAML-1.1 bool coercion.

    PyYAML may parse bare ``on:`` as the boolean ``True`` (YAML 1.1 compat).
    """
    if "on" in workflow:
        value = workflow["on"]
    else:
        raw: dict[Any, Any] = dict(workflow)
        value = None
        for key in raw:
            if key is True:
                value = raw[key]
                break
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {item: {} for item in value}
    if isinstance(value, str):
        return {value: {}}
    return {}


def _all_steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten all steps from all jobs in the workflow into a single list."""
    steps: list[dict[str, Any]] = []
    jobs: dict[str, Any] = workflow.get("jobs", {})
    for job_def in jobs.values():
        for step in job_def.get("steps", []):
            steps.append(step)
    return steps


def _get_rescan_steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the list of steps in the ``rescan`` job."""
    job: dict[str, Any] = workflow.get("jobs", {}).get("rescan", {})
    return list(job.get("steps", []))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_security_rescan_yml_exists() -> None:
    """security-rescan.yml must exist at the expected path."""
    assert SECURITY_RESCAN_YML_PATH.is_file(), (
        f"Expected {SECURITY_RESCAN_YML_PATH} to exist — Task 3 (06-07) creates it"
    )


def test_security_rescan_has_daily_cron(workflow: dict[str, Any]) -> None:
    """on.schedule must contain a daily cron entry (SEC-07)."""
    on_block = _get_on_block(workflow)
    schedule: list[dict[str, str]] = on_block.get("schedule", [])
    assert isinstance(schedule, list) and len(schedule) >= 1, (
        f"Expected 'schedule:' with at least one cron entry; got {schedule!r}"
    )
    cron_expressions = [entry.get("cron", "") for entry in schedule]
    assert EXPECTED_CRON in cron_expressions, (
        f"Expected cron '{EXPECTED_CRON}' in schedule; got {cron_expressions}"
    )


def test_security_rescan_has_workflow_dispatch(workflow: dict[str, Any]) -> None:
    """on.workflow_dispatch must be present for manual triggering."""
    on_block = _get_on_block(workflow)
    assert "workflow_dispatch" in on_block, (
        "Expected 'workflow_dispatch:' trigger in security-rescan.yml for manual runs"
    )


def test_security_rescan_no_id_token_write(workflow: dict[str, Any]) -> None:
    """No permissions block (workflow or job-level) may grant id-token: write (Pitfall #1).

    Scheduled workflows do NOT need OIDC tokens.
    """
    # Workflow-level
    wf_perms: Any = workflow.get("permissions", {})
    if isinstance(wf_perms, dict):
        assert wf_perms.get("id-token") != "write", (
            "Pitfall #1 violation: workflow-level permissions.id-token must not be 'write' "
            "in security-rescan.yml (cron/scheduled workflow)"
        )
    # Per-job level
    jobs: dict[str, Any] = workflow.get("jobs", {})
    for job_name, job_def in jobs.items():
        job_perms: Any = job_def.get("permissions", {})
        if isinstance(job_perms, dict):
            assert job_perms.get("id-token") != "write", (
                f"Pitfall #1 violation: job '{job_name}' permissions.id-token must not be "
                "'write' in security-rescan.yml"
            )


def test_security_rescan_permissions_minimal(workflow: dict[str, Any]) -> None:
    """Workflow-level perms are read-only; write scopes hoisted to the rescan job.

    OpenSSF Scorecard best practice (TokenPermissionsID) — least-privilege
    GITHUB_TOKEN. The rescan job still needs security-events:write (SARIF
    upload) and issues:write (auto-issue creation) at job level only.

    NO id-token present at workflow OR job level (Pitfall #1 guard — checked
    independently by test_security_rescan_no_id_token_anywhere).
    """
    wf_perms: Any = workflow.get("permissions", {})
    assert isinstance(wf_perms, dict), (
        f"Expected workflow-level 'permissions:' to be a dict; got {type(wf_perms).__name__}"
    )
    assert wf_perms == {"contents": "read"}, (
        f"Workflow-level permissions must be {{'contents': 'read'}} only; got {wf_perms!r}"
    )
    job_perms: Any = workflow.get("jobs", {}).get("rescan", {}).get("permissions", {})
    assert job_perms.get("contents") == "read", (
        f"Job 'rescan' must declare permissions.contents:read; got {job_perms.get('contents')!r}"
    )
    assert job_perms.get("security-events") == "write", (
        f"Job 'rescan' must declare permissions.security-events:write for the SARIF upload; "
        f"got {job_perms.get('security-events')!r}"
    )
    assert job_perms.get("issues") == "write", (
        f"Job 'rescan' must declare permissions.issues:write for auto-issue creation; "
        f"got {job_perms.get('issues')!r}"
    )


def test_security_rescan_matrix_is_derived_from_manifest(workflow: dict[str, Any]) -> None:
    """Matrix tags come from a `tags` job that reads the release-please manifest (#129).

    A hard-coded major tag goes stale on every major bump.
    """
    jobs: dict[str, Any] = workflow.get("jobs", {})
    rescan_job: dict[str, Any] = jobs.get("rescan", {})
    needs: Any = rescan_job.get("needs")
    needs_list = [needs] if isinstance(needs, str) else list(needs or [])
    assert "tags" in needs_list, f"rescan must depend on the 'tags' job; got needs={needs!r}"
    tag_matrix: Any = rescan_job.get("strategy", {}).get("matrix", {}).get("tag")
    assert isinstance(tag_matrix, str) and "fromJSON(needs.tags.outputs.matrix)" in tag_matrix, (
        f"matrix.tag must come from fromJSON(needs.tags.outputs.matrix); got {tag_matrix!r}"
    )
    run_text = "\n".join(str(s.get("run", "")) for s in jobs.get("tags", {}).get("steps", []))
    assert ".release-please-manifest.json" in run_text
    assert '"latest"' in run_text, "derived matrix must include the 'latest' tag"
    assert not re.search(r"\[\s*latest\s*,", SECURITY_RESCAN_YML_PATH.read_text()), (
        "no hard-coded tag list may remain in security-rescan.yml"
    )


def test_security_rescan_uploads_sarif(workflow: dict[str, Any]) -> None:
    """At least one step must use github/codeql-action/upload-sarif (SEC-07 Code Scanning)."""
    steps = _all_steps(workflow)
    upload_steps = [s for s in steps if "upload-sarif" in s.get("uses", "")]
    assert len(upload_steps) >= 1, (
        "No upload-sarif step found in security-rescan.yml. "
        "SEC-07 requires SARIF upload to GitHub Code Scanning via codeql-action/upload-sarif."
    )
    # Verify it is pinned to a full-length commit SHA (not a floating tag)
    for step in upload_steps:
        uses: str = step.get("uses", "")
        assert SHA_PIN_PATTERN.search(uses), (
            f"upload-sarif step must be pinned to a 40-char commit SHA; got {uses!r}"
        )


def test_security_rescan_invokes_issue_creator(workflow: dict[str, Any]) -> None:
    """At least one step must invoke scripts/rescan-issue-creator.py (SEC-07 dedup issues)."""
    steps = _all_steps(workflow)
    script_steps = [s for s in steps if "scripts/rescan-issue-creator.py" in s.get("run", "")]
    assert len(script_steps) >= 1, (
        "No step in security-rescan.yml invokes scripts/rescan-issue-creator.py. "
        "SEC-07 requires the dedup-aware issue creator to run after Trivy scan."
    )


def test_security_rescan_trivy_action_pinned(workflow: dict[str, Any]) -> None:
    """aquasecurity/trivy-action step must be pinned to a full commit SHA (not a floating tag)."""
    steps = _all_steps(workflow)
    trivy_steps = [s for s in steps if "aquasecurity/trivy-action" in s.get("uses", "")]
    assert len(trivy_steps) >= 1, "No aquasecurity/trivy-action step found in security-rescan.yml"
    for step in trivy_steps:
        uses: str = step.get("uses", "")
        assert SHA_PIN_PATTERN.search(uses), (
            f"trivy-action must be pinned to a 40-char commit SHA (not a floating tag); "
            f"got {uses!r}"
        )


def test_security_rescan_has_probe_step(workflow: dict[str, Any]) -> None:
    """A step with id: probe must exist (bootstrap-graceful guard — T-06-07-03).

    The probe step skips rescan if the image doesn't exist yet (pre-first-release).
    """
    steps = _get_rescan_steps(workflow)
    probe_step: dict[str, Any] | None = None
    for step in steps:
        if step.get("id") == "probe":
            probe_step = step
            break
    assert probe_step is not None, (
        "Bootstrap-graceful probe step (id: probe) not found in 'rescan' job. "
        "T-06-07-03: rescan must skip gracefully before first release (empty GHCR registry)."
    )
    probe_run: str = probe_step.get("run", "")
    assert "exists=true" in probe_run, (
        "Probe step must set 'exists=true' output when image manifest is found"
    )
    assert "exists=false" in probe_run, (
        "Probe step must set 'exists=false' output when image is absent (bootstrap case)"
    )


def test_security_rescan_runs_on_pinned_ubuntu(workflow: dict[str, Any]) -> None:
    """rescan job must run on ubuntu-24.04 (D4 — NOT ubuntu-latest)."""
    rescan_job: dict[str, Any] = workflow.get("jobs", {}).get("rescan", {})
    runs_on: Any = rescan_job.get("runs-on")
    assert runs_on == "ubuntu-24.04", (
        f"D4 violation: rescan job must use 'ubuntu-24.04' (pinned); got {runs_on!r}. "
        "Do not use 'ubuntu-latest' — the pinned label ensures reproducible runner versions."
    )
