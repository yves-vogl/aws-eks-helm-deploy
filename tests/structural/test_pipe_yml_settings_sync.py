"""Structural test: pipe.yml `variables:` mirrors the Settings model."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
import yaml

from aws_eks_helm_deploy.settings import Settings

pytestmark = pytest.mark.unit

PIPE_YML = pathlib.Path(__file__).resolve().parents[2] / "pipe.yml"
REPO_URL = "https://github.com/yves-vogl/aws-eks-helm-deploy"


def _expected() -> dict[str, Any]:
    """Alias -> expected pipe.yml default ("" for unset optional values)."""
    out: dict[str, Any] = {}
    for field in Settings.model_fields.values():
        assert field.alias is not None
        default = field.get_default(call_default_factory=True)
        out[field.alias] = "" if default is None else default
    return out


def _actual() -> dict[str, Any]:
    data = yaml.safe_load(PIPE_YML.read_text())
    names = [v["name"] for v in data["variables"]]
    assert len(names) == len(set(names)), "duplicate variable in pipe.yml"
    return {v["name"]: v.get("default") for v in data["variables"]}


def test_pipe_yml_variable_names_match_settings() -> None:
    assert set(_actual()) == set(_expected())


def test_pipe_yml_defaults_match_settings() -> None:
    actual = _actual()
    mismatches = {k: (actual.get(k), v) for k, v in _expected().items() if actual.get(k) != v}
    assert not mismatches, (
        f"pipe.yml defaults differ from Settings (actual, expected): {mismatches}"
    )


def test_pipe_yml_repository_is_github() -> None:
    assert yaml.safe_load(PIPE_YML.read_text())["repository"] == REPO_URL
