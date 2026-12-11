"""Structural tests for the release chain (#129).

Covers: release-please -> release.yml hand-off (GITHUB_TOKEN tags do not fire
push events), release.yml checkout of the requested tag, the SBOM upload to
the draft release, and the derived major version in docs.yml.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def _load(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text())  # type: ignore[no-any-return]


def _on(workflow: dict[Any, Any]) -> dict[str, Any]:
    """Return the trigger block (PyYAML parses bare `on:` as the key True)."""
    value = workflow["on"] if "on" in workflow else workflow[True]
    assert isinstance(value, dict)
    return value  # type: ignore[no-any-return]


# --- release-please -> release.yml hand-off ---------------------------------


def test_release_yml_is_callable_and_keeps_other_triggers() -> None:
    on_block = _on(_load("release.yml"))
    assert "workflow_call" in on_block, "release.yml must accept workflow_call"
    assert "workflow_dispatch" in on_block, "dispatch re-release must keep working"
    assert on_block["push"]["tags"] == ["v*"], "tag-push trigger must keep working"
    call_tag = on_block["workflow_call"]["inputs"]["tag"]
    assert call_tag["required"] is True
    assert call_tag["type"] == "string"


def test_release_please_exposes_release_outputs() -> None:
    job = _load("release-please.yml")["jobs"]["release-please"]
    assert "release_created" in job["outputs"]
    assert "tag_name" in job["outputs"]
    step_ids = [s.get("id") for s in job["steps"]]
    assert "release" in step_ids, "release-please step needs `id: release` for job outputs"


def test_release_please_calls_release_workflow_when_release_created() -> None:
    jobs = _load("release-please.yml")["jobs"]
    publish = jobs["publish"]
    assert publish["uses"] == "./.github/workflows/release.yml"
    assert "release-please" in publish["needs"]
    assert "release_created" in publish["if"]
    assert "tag_name" in publish["with"]["tag"]


def test_release_please_publish_job_grants_release_permissions() -> None:
    """Caller permissions cap the callee: they must cover every scope release.yml uses."""
    release = _load("release.yml")
    publish_perms = _load("release-please.yml")["jobs"]["publish"]["permissions"]
    for job_name, job in release["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            if level == "write":
                assert publish_perms.get(scope) == "write", (
                    f"publish job must grant {scope}: write required by release.yml job {job_name}"
                )


def test_release_please_top_level_permissions_stay_read_only() -> None:
    assert _load("release-please.yml")["permissions"] == {"contents": "read"}


# --- release.yml checks out the requested tag --------------------------------


def test_release_checkouts_use_requested_tag() -> None:
    jobs = _load("release.yml")["jobs"]
    checkouts = [
        (name, step)
        for name, job in jobs.items()
        for step in job["steps"]
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 3
    for name, step in checkouts:
        ref = str((step.get("with") or {}).get("ref", ""))
        assert "inputs.tag" in ref and "github.ref" in ref, (
            f"job {name}: checkout must use `ref: ${{{{ inputs.tag || github.ref }}}}`; got {ref!r}"
        )


def test_release_tag_resolution_does_not_rely_on_event_name() -> None:
    """With workflow_call, github.event_name/ref_name describe the caller (push to main)."""
    text = (WORKFLOWS / "release.yml").read_text()
    assert "github.event_name" not in text
    assert text.count("TAG_INPUT: ${{ inputs.tag }}") == 2


# --- release.yml attaches SBOMs to the draft release -------------------------


RELEASE_UPDATE_STEP = "Update GitHub Release with supply-chain artifacts"


def _release_update_script() -> str:
    steps = _load("release.yml")["jobs"]["sign-and-attest"]["steps"]
    (step,) = (s for s in steps if s.get("name") == RELEASE_UPDATE_STEP)
    return str(step["run"])


def test_release_yml_uploads_sboms_before_publishing_the_draft() -> None:
    """Immutable releases reject asset uploads once published, so upload to the draft first."""
    script = _release_update_script()
    assert script.index("gh release upload") < script.index('gh release edit "$TAG" --draft=false')


def test_release_yml_leaves_published_immutable_releases_alone() -> None:
    """A re-release of a published immutable release must not fail on the asset upload."""
    script = _release_update_script()
    assert "isImmutable" in script
    assert script.index('"$IS_IMMUTABLE" == "true"') < script.index("gh release upload")


# --- docs.yml derives the major ----------------------------------------------


def test_docs_main_deploy_derives_major_from_manifest() -> None:
    steps = _load("docs.yml")["jobs"]["deploy"]["steps"]
    deploy = [s for s in steps if "mike deploy" in s.get("run", "") and "main" in s.get("if", "")]
    assert len(deploy) == 1
    run = deploy[0]["run"]
    assert ".release-please-manifest.json" in run
    assert not re.search(r"update-aliases\s+v\d", run), "major must not be hard-coded"
    assert 'update-aliases "v${MAJOR}" latest' in run


def test_manifest_major_is_derivable() -> None:
    manifest = json.loads((REPO_ROOT / ".release-please-manifest.json").read_text())
    assert re.fullmatch(r"\d+", manifest["."].split(".")[0])
