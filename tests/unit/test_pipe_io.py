"""Unit tests for aws_eks_helm_deploy.pipe_io."""

from __future__ import annotations

import io

import pytest

from aws_eks_helm_deploy.pipe_io import PipeIO


@pytest.mark.unit
def test_success_prints_green_check_line() -> None:
    stream = io.StringIO()
    PipeIO(stream).success("deploy succeeded")
    assert stream.getvalue() == "\033[32m✔ deploy succeeded\033[0m\n"


@pytest.mark.unit
def test_fail_prints_red_cross_line() -> None:
    stream = io.StringIO()
    PipeIO(stream).fail("CLUSTER_NAME is required")
    assert stream.getvalue() == "\033[31m✖ CLUSTER_NAME is required\033[0m\n"


@pytest.mark.unit
def test_fail_does_not_exit() -> None:
    """Regression: the toolkit's fail() called sys.exit(1) and hid the typed exit code."""
    PipeIO(io.StringIO()).fail("boom")  # must return normally, not raise SystemExit


@pytest.mark.unit
def test_default_stream_is_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    PipeIO().success("hello")
    assert capsys.readouterr().out == "\033[32m✔ hello\033[0m\n"
