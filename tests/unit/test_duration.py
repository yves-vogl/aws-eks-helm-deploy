"""Tests for the Go-duration parser shared by Settings and HelmClient."""

from __future__ import annotations

import pytest

from aws_eks_helm_deploy.duration import parse_duration


@pytest.mark.unit
def test_parse_duration_seconds_only() -> None:
    assert parse_duration("600s") == 600


@pytest.mark.unit
def test_parse_duration_minutes_only() -> None:
    assert parse_duration("10m") == 600


@pytest.mark.unit
def test_parse_duration_hours_only() -> None:
    assert parse_duration("1h") == 3600


@pytest.mark.unit
def test_parse_duration_combined() -> None:
    assert parse_duration("5m30s") == 330


@pytest.mark.unit
def test_parse_duration_hours_minutes() -> None:
    assert parse_duration("1h30m") == 5400


@pytest.mark.unit
def test_parse_duration_invalid_raises_value_error() -> None:
    with pytest.raises(ValueError, match="invalid timeout"):
        parse_duration("garbage")


@pytest.mark.unit
def test_parse_duration_empty_raises_value_error() -> None:
    with pytest.raises(ValueError, match="invalid timeout"):
        parse_duration("")


@pytest.mark.unit
def test_parse_duration_zero_raises_value_error() -> None:
    """A duration that sums to zero seconds is invalid (e.g. "0s")."""
    with pytest.raises(ValueError, match="invalid timeout"):
        parse_duration("0s")


@pytest.mark.unit
def test_parse_duration_rejects_non_ascii_digits() -> None:
    """Unicode digits would pass int() but helm rejects them; the parser must too."""
    with pytest.raises(ValueError, match="invalid timeout"):
        parse_duration("\u0663s")
