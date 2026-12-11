"""Structural tests for `.release-please-config.json` schema (Phase 6 / CI-02 / CONTEXT D1)."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / ".release-please-config.json"
MANIFEST_PATH = REPO_ROOT / ".release-please-manifest.json"
REQUIRED_KEYS: frozenset[str] = frozenset({"$schema", "packages"})
REQUIRED_PACKAGE_KEYS: frozenset[str] = frozenset(
    {"release-type", "package-name", "extra-files", "include-component-in-tag", "include-v-in-tag"}
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    """Load .release-please-config.json once for the module."""
    return json.loads(CONFIG_PATH.read_text())  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def package(config: dict[str, Any]) -> dict[str, Any]:
    """The root ('.') package block of the manifest config."""
    return config["packages"]["."]  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_config_exists() -> None:
    """`.release-please-config.json` must exist at the repo root."""
    assert CONFIG_PATH.is_file(), f"Expected {CONFIG_PATH} to exist"


def test_manifest_exists() -> None:
    """`.release-please-manifest.json` must exist at the repo root."""
    assert MANIFEST_PATH.is_file(), f"Expected {MANIFEST_PATH} to exist"


def test_release_please_config_is_valid_json() -> None:
    """`.release-please-config.json` must be parseable as JSON."""
    json.loads(CONFIG_PATH.read_text())


def test_config_has_required_keys(config: dict[str, Any]) -> None:
    """Config must contain all required top-level keys (D1 contract)."""
    missing = REQUIRED_KEYS - set(config.keys())
    assert not missing, f"Missing required keys in .release-please-config.json: {missing}"


def test_config_declares_root_package(config: dict[str, Any]) -> None:
    """The manifest releaser only releases paths listed under `packages` (#129).

    Without a `packages` block release-please logs "Splitting 0 commits" and
    never opens a release PR. The manifest key must match the config key.
    """
    assert set(config["packages"]) == {"."}
    assert set(json.loads(MANIFEST_PATH.read_text())) == set(config["packages"])


def test_package_has_required_keys(package: dict[str, Any]) -> None:
    """The root package carries the per-package release options (D1)."""
    missing = REQUIRED_PACKAGE_KEYS - set(package)
    assert not missing, f"Missing keys in packages['.']: {missing}"


def test_tag_format_is_v_prefixed_without_component(package: dict[str, Any]) -> None:
    """Tags must stay vX.Y.Z (matches v2.0.0 / v3.0.0 and release.yml's v* trigger)."""
    assert package["include-component-in-tag"] is False
    assert package["include-v-in-tag"] is True


def test_release_type_is_python(package: dict[str, Any]) -> None:
    """release-type must be 'python' so release-please updates pyproject.toml (D1)."""
    assert package["release-type"] == "python"


def test_package_name_is_aws_eks_helm_deploy(package: dict[str, Any]) -> None:
    """package-name must match the distribution name (D1)."""
    assert package["package-name"] == "aws-eks-helm-deploy"


def test_extra_files_lists_pipe_yml(package: dict[str, Any]) -> None:
    """extra-files must include pipe.yml with type=yaml and jsonpath=$.image (D1 + RESEARCH)."""
    extra_files: list[dict[str, str]] = package["extra-files"]
    matching = [
        entry
        for entry in extra_files
        if entry.get("path") == "pipe.yml"
        and entry.get("type") == "yaml"
        and entry.get("jsonpath") == "$.image"
    ]
    assert matching, (
        "extra-files must contain an entry with path='pipe.yml', type='yaml', jsonpath='$.image'."
        f" Found: {extra_files}"
    )


def test_manifest_matches_latest_released_version() -> None:
    """Manifest must track the latest published GitHub release tag (CONTEXT D1).

    The v2.0.0 GA was cut on 2026-06-23; the manifest must move forward from
    2.0.0-rc.0 to 2.0.0 so release-please walks commits since v2.0.0 instead
    of since the pre-release. Bump this assertion in lockstep with each
    final-release tag publish.
    """
    manifest: dict[str, str] = json.loads(MANIFEST_PATH.read_text())
    assert manifest["."] == "3.0.0", f"Expected manifest['.'] == '3.0.0', got {manifest['.']!r}"
