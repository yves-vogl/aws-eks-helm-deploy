"""Structural test: every external base image in the Dockerfile is digest-pinned."""

from __future__ import annotations

import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

DOCKERFILE = pathlib.Path(__file__).resolve().parents[2] / "Dockerfile"
ARG_DIGEST = re.compile(r"^ARG\s+(\w+_DIGEST)=sha256:[0-9a-f]{64}\s*$", re.MULTILINE)
FROM_LINE = re.compile(r"^FROM\s+(\S+)(?:\s+AS\s+(\S+))?", re.MULTILINE | re.IGNORECASE)


def test_every_external_from_is_pinned_to_an_arg_digest() -> None:
    """Each FROM of an external image must use `@${..._DIGEST}` backed by a sha256 ARG."""
    text = DOCKERFILE.read_text()
    declared = set(ARG_DIGEST.findall(text))
    stages = {m.group(2) for m in FROM_LINE.finditer(text) if m.group(2)}
    for match in FROM_LINE.finditer(text):
        image = match.group(1)
        if image in stages or image == "scratch":
            continue
        ref = re.search(r"@\$\{(\w+_DIGEST)\}$", image)
        assert ref, f"Dockerfile FROM {image} is not digest-pinned via an ARG"
        assert ref.group(1) in declared, f"{ref.group(1)} has no sha256 ARG declaration"


def test_uv_stage_is_digest_pinned() -> None:
    """The uv source stage must carry the UV_BASE_DIGEST pin."""
    text = DOCKERFILE.read_text()
    assert re.search(
        r"^FROM ghcr\.io/astral-sh/uv:\$\{UV_VERSION\}@\$\{UV_BASE_DIGEST\} AS uv-source",
        text,
        re.MULTILINE,
    )
    assert "UV_BASE_DIGEST" in ARG_DIGEST.findall(text)


def test_no_unused_debian_digest_arg() -> None:
    """DEBIAN_BASE_DIGEST was unused and must not return unreferenced."""
    assert "DEBIAN_BASE_DIGEST" not in DOCKERFILE.read_text()
