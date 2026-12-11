"""Structural tests for `.release-please-config.json` schema (Phase 6 / CI-02 / CONTEXT D1)."""

from __future__ import annotations

import json
import pathlib
import re
import tomllib
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / ".release-please-config.json"
MANIFEST_PATH = REPO_ROOT / ".release-please-manifest.json"
PIPE_YML = REPO_ROOT / "pipe.yml"
PYPROJECT = REPO_ROOT / "pyproject.toml"
UV_LOCK = REPO_ROOT / "uv.lock"
INIT_PY = REPO_ROOT / "src" / "aws_eks_helm_deploy" / "__init__.py"
# release-please src/updaters/python/python-file-with-version.ts
_PYTHON_UPDATER_PATTERN = re.compile(
    r"(__version__ ?= ?[\"'])[0-9]+\.[0-9]+\.[0-9]+(?:-\w+)?([\"'])"
)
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


def test_extra_files_bumps_pipe_yml_with_the_generic_updater(package: dict[str, Any]) -> None:
    """pipe.yml goes through the generic updater, which rewrites only the annotated version.

    The yaml updater replaces the whole ``$.image`` value with the bare version and
    re-serialises the file, which produced ``image: 3.0.1``.
    """
    extra_files: list[dict[str, str]] = package["extra-files"]
    assert {"type": "generic", "path": "pipe.yml"} in extra_files, f"Found: {extra_files}"


def test_extra_files_bumps_the_project_version_in_uv_lock(package: dict[str, Any]) -> None:
    """uv.lock records the project's own version; CI runs `uv lock --check`.

    release-please's toml parser wraps every value as {start, end, value}, so the
    filter compares ``@.name.value``.
    """
    expected = {
        "type": "toml",
        "path": "uv.lock",
        "jsonpath": "$.package[?(@.name.value=='aws-eks-helm-deploy')].version",
    }
    assert expected in package["extra-files"], f"Found: {package['extra-files']}"


def test_pipe_yml_image_line_is_annotated_for_release_please() -> None:
    """The image line carries the full registry path and the inline version marker."""
    lines = [ln for ln in PIPE_YML.read_text().splitlines() if ln.startswith("image:")]
    assert len(lines) == 1, lines
    assert re.fullmatch(
        r"image: ghcr\.io/yves-vogl/aws-eks-helm-deploy:\d+\.\d+\.\d+ # x-release-please-version",
        lines[0],
    ), lines[0]


def test_releases_are_drafts_with_the_tag_created_up_front(config: dict[str, Any]) -> None:
    """release.yml attaches the SBOMs to a draft, because immutable releases lock assets.

    Without ``force-tag-creation`` GitHub creates the tag only when the draft is published,
    and release.yml could not check out the tag it is called with.
    """
    assert config["draft"] is True
    assert config["force-tag-creation"] is True


def test_init_fallback_is_out_of_reach_of_the_python_updater() -> None:
    """release-please rewrites quoted ``__version__ = "x.y.z"``; the dev fallback must not match."""
    assert not _PYTHON_UPDATER_PATTERN.search(INIT_PY.read_text())


def test_manifest_pyproject_and_pipe_yml_versions_agree() -> None:
    """The manifest, pyproject.toml, uv.lock and the pipe.yml image tag move in lockstep."""
    manifest_version = json.loads(MANIFEST_PATH.read_text())["."]
    pyproject_version = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    image = yaml.safe_load(PIPE_YML.read_text())["image"]
    lock = tomllib.loads(UV_LOCK.read_text())
    (locked_version,) = (
        pkg["version"] for pkg in lock["package"] if pkg["name"] == "aws-eks-helm-deploy"
    )
    assert pyproject_version == manifest_version
    assert locked_version == manifest_version
    assert image == f"ghcr.io/yves-vogl/aws-eks-helm-deploy:{manifest_version}"
