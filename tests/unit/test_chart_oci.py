"""Unit tests for OciChart.resolve() — subprocess mocked via pytest-mock.

Coverage targets:
  - 100% line + 100% branch on chart/oci.py
  - All R4/R5/R6/R7/R8/R13 structural invariants asserted

Subprocess patch strategy:
  - HELM calls: patch ``aws_eks_helm_deploy.helm.client.subprocess.run`` (the helm module's
    subprocess binding — distinct module from oci.py).
  - helm and cosign share the ``subprocess`` module, so cosign tests patch ``subprocess.run``
    once and dispatch on argv[0] (see ``_Runner``).

pytest-mock's ``mocker`` fixture is used throughout.
"""

from __future__ import annotations

import pathlib
import subprocess
from subprocess import CompletedProcess
from typing import Any

import pytest
from pydantic import SecretStr

from aws_eks_helm_deploy.chart.oci import OciChart
from aws_eks_helm_deploy.errors import ChartResolutionError

# Patch targets
_COSIGN_RUN_PATCH = "aws_eks_helm_deploy.chart.oci.subprocess.run"
_HELM_PATCH = "aws_eks_helm_deploy.helm.client.subprocess.run"


def _success(stdout: str = "", stderr: str = "") -> CompletedProcess[str]:
    return CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=stderr)


def _make_chart_dir(tmp_path: pathlib.Path, name: str = "redis", version: str = "0.1.0") -> None:
    """Create a minimal unpacked chart directory structure inside tmp_path/unpacked/."""
    unpack_dir = tmp_path / "unpacked"
    chart_dir = unpack_dir / name
    chart_dir.mkdir(parents=True, exist_ok=True)
    (chart_dir / "Chart.yaml").write_text(f"name: {name}\nversion: {version}\n")


# ---------------------------------------------------------------------------
# Happy path — no auth, no verify
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_happy_path_without_verify(tmp_path: pathlib.Path, mocker: Any) -> None:
    """verify=False: helm pull called, no cosign, no registry_login."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    # Pre-create the unpacked chart dir that helm pull would produce
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", version="0.1.0")
    with chart.resolve() as resolved:
        assert resolved.name == "redis"
        assert resolved.version == "0.1.0"

    # No cosign — only helm pull was called
    assert mock_helm.call_count == 1
    argv = mock_helm.call_args.args[0]
    assert "oci://127.0.0.1:5555/charts/redis" in argv


@pytest.mark.unit
def test_resolve_happy_path_with_registry_creds(tmp_path: pathlib.Path, mocker: Any) -> None:
    """auth: registry_login called once with .get_secret_value() (R13 single unwrap)."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        version="0.1.0",
        registry_username="alice",
        registry_password=SecretStr("hunter2"),
    )
    with chart.resolve() as resolved:
        assert resolved.name == "redis"

    # First call: registry login (input=password); second call: pull_oci
    assert mock_helm.call_count == 2
    login_call = mock_helm.call_args_list[0]
    login_argv = login_call.args[0]
    assert "registry" in login_argv
    assert "login" in login_argv
    assert "--password-stdin" in login_argv
    # Password passed via input=, NOT in argv (R4 + R13)
    assert login_call.kwargs["input"] == "hunter2"
    assert "hunter2" not in login_argv


# ---------------------------------------------------------------------------
# cosign verify — pull first, then verify the pulled digest
# ---------------------------------------------------------------------------

_DIGEST = "sha256:" + "ab" * 32
_PULL_STDOUT = f"Pulled: 127.0.0.1:5555/charts/redis:0.1.0\nDigest: {_DIGEST}\n"
_VERIFY_KW: dict[str, Any] = {
    "verify": True,
    "verify_identity": "alice@example.com",
    "verify_oidc_issuer": "https://accounts.example.com",
}


class _Runner:
    """Dispatches the shared ``subprocess.run`` mock by binary name and records calls."""

    def __init__(self, pull_stdout: str = _PULL_STDOUT, cosign: Any = None) -> None:
        self.pull_stdout = pull_stdout
        self.cosign = cosign if cosign is not None else _success()
        self.calls: list[Any] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> CompletedProcess[str]:
        self.calls.append((argv, kwargs))
        if argv[0] == "cosign":
            if isinstance(self.cosign, BaseException):
                raise self.cosign
            return self.cosign  # type: ignore[no-any-return]
        if "pull" in argv:
            return _success(stdout=self.pull_stdout)
        return _success()

    def of(self, binary: str) -> list[Any]:
        return [c for c in self.calls if c[0][0] == binary]


def _setup(tmp_path: pathlib.Path, mocker: Any, runner: _Runner) -> None:
    mocker.patch(_COSIGN_RUN_PATCH, side_effect=runner)
    _make_chart_dir(tmp_path, "redis")
    mocker.patch("aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp", return_value=str(tmp_path))


@pytest.mark.unit
def test_resolve_verifies_pulled_digest_after_pull(tmp_path: pathlib.Path, mocker: Any) -> None:
    """cosign runs after helm pull against ``ref@digest`` with identity and issuer."""
    runner = _Runner()
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", version="0.1.0", **_VERIFY_KW)
    with chart.resolve() as resolved:
        assert resolved.name == "redis"

    assert [c[0][0] for c in runner.calls] == ["helm", "cosign"]
    argv = runner.of("cosign")[0][0]
    assert argv == [
        "cosign",
        "verify",
        "--certificate-identity",
        "alice@example.com",
        "--certificate-oidc-issuer",
        "https://accounts.example.com",
        f"127.0.0.1:5555/charts/redis@{_DIGEST}",
    ]
    assert not any(a.startswith("oci://") for a in argv)


@pytest.mark.unit
def test_resolve_yields_the_pulled_directory_that_was_verified(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """The yielded chart is the unpacked pull; no second pull happens after verification."""
    runner = _Runner()
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with chart.resolve() as resolved:
        assert resolved.source_path == tmp_path / "unpacked" / "redis"

    assert len(runner.of("helm")) == 1
    assert runner.calls[-1][0][0] == "cosign"


@pytest.mark.unit
def test_resolve_cosign_gets_isolated_docker_config(tmp_path: pathlib.Path, mocker: Any) -> None:
    """helm and cosign share one docker-style config under the tempdir."""
    runner = _Runner()
    _setup(tmp_path, mocker, runner)

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        registry_username="alice",
        registry_password=SecretStr("hunter2"),
        **_VERIFY_KW,
    )
    with chart.resolve():
        pass

    docker_dir = str(tmp_path / "docker-config")
    envs = [c[1]["env"] for c in runner.calls]
    assert len(envs) == 3  # login, pull, cosign
    for env in envs:
        assert env["DOCKER_CONFIG"] == docker_dir
        assert env["HELM_REGISTRY_CONFIG"] == f"{docker_dir}/config.json"
    cosign_call = runner.of("cosign")[0]
    assert "hunter2" not in " ".join(cosign_call[0])
    assert "input" not in cosign_call[1]


@pytest.mark.unit
@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "Pulled: x/y:1\n",
        "Digest: sha256:abc\n",
        "Digest: sha256:" + "AB" * 32 + "\n",
        "Digest: sha256:" + "ab" * 33 + "\n",
        "Digest: md5:" + "ab" * 32 + "\n",
        "digest sha256:" + "ab" * 32 + "\n",
        "xDigest: sha256:" + "ab" * 32 + "\n",
        f"Digest: {_DIGEST}\nDigest: sha256:" + "cd" * 32 + "\n",
    ],
)
def test_resolve_fails_closed_on_missing_or_malformed_digest(
    tmp_path: pathlib.Path, mocker: Any, stdout: str
) -> None:
    """No single well-formed digest: ChartResolutionError, cosign never runs, tempdir removed."""
    runner = _Runner(pull_stdout=stdout)
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with pytest.raises(ChartResolutionError, match="Digest"), chart.resolve():
        pytest.fail("chart must not be yielded without a verified digest")

    assert runner.of("cosign") == []
    assert not tmp_path.exists()


@pytest.mark.unit
def test_resolve_repeated_identical_digest_line_is_accepted(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """The same digest printed twice is not ambiguous."""
    runner = _Runner(pull_stdout=_PULL_STDOUT + f"Digest: {_DIGEST}\n")
    _setup(tmp_path, mocker, runner)

    with OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW).resolve():
        pass

    assert runner.of("cosign")[0][0][-1].endswith(f"@{_DIGEST}")


@pytest.mark.unit
def test_resolve_without_verify_ignores_digest_output(tmp_path: pathlib.Path, mocker: Any) -> None:
    """verify=False: no digest needed, no cosign."""
    runner = _Runner(pull_stdout="")
    _setup(tmp_path, mocker, runner)

    with OciChart(reference="127.0.0.1:5555/charts/redis").resolve() as resolved:
        assert resolved.name == "redis"

    assert runner.of("cosign") == []


@pytest.mark.unit
def test_resolve_cosign_nonzero_exit_raises_and_cleans_tempdir(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """cosign non-zero exit: ChartResolutionError (exit 4), chart not yielded, tempdir removed."""
    runner = _Runner(
        cosign=subprocess.CalledProcessError(
            returncode=1, cmd=["cosign"], stderr="no matching signatures"
        )
    )
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with pytest.raises(ChartResolutionError) as exc_info, chart.resolve():
        pytest.fail("chart must not be yielded after failed verification")

    assert exc_info.value.exit_code == 4
    assert "cosign verify failed" in str(exc_info.value)
    assert "no matching signatures" in str(exc_info.value)
    assert _DIGEST in str(exc_info.value)
    assert not tmp_path.exists()


@pytest.mark.unit
def test_resolve_cosign_nonzero_exit_without_stderr(tmp_path: pathlib.Path, mocker: Any) -> None:
    """cosign failing with empty stderr still raises a typed error."""
    runner = _Runner(
        cosign=subprocess.CalledProcessError(returncode=1, cmd=["cosign"], stderr=None)
    )
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with pytest.raises(ChartResolutionError, match="cosign verify failed"), chart.resolve():
        pass


@pytest.mark.unit
def test_resolve_cosign_launch_failure_raises(tmp_path: pathlib.Path, mocker: Any) -> None:
    """cosign missing or not executable: ChartResolutionError (exit 4), never unverified."""
    runner = _Runner(cosign=FileNotFoundError(2, "No such file or directory: 'cosign'"))
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with pytest.raises(ChartResolutionError) as exc_info, chart.resolve():
        pytest.fail("chart must not be yielded when cosign cannot run")

    assert exc_info.value.exit_code == 4
    assert "cannot run cosign" in str(exc_info.value)
    assert not tmp_path.exists()


@pytest.mark.unit
def test_resolve_cosign_timeout_raises(tmp_path: pathlib.Path, mocker: Any) -> None:
    """cosign TimeoutExpired: ChartResolutionError with the timeout."""
    runner = _Runner(cosign=subprocess.TimeoutExpired(cmd=["cosign"], timeout=120))
    _setup(tmp_path, mocker, runner)

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", **_VERIFY_KW)
    with pytest.raises(ChartResolutionError, match="timed out after 120"), chart.resolve():
        pass


@pytest.mark.unit
@pytest.mark.parametrize(
    ("identity", "issuer"),
    [(None, "https://accounts.example.com"), ("alice@example.com", None), (None, None)],
)
def test_resolve_verify_without_identity_or_issuer_fails_closed(
    tmp_path: pathlib.Path, mocker: Any, identity: str | None, issuer: str | None
) -> None:
    """Direct construction with verify=True but no signer constraint never runs cosign."""
    runner = _Runner()
    _setup(tmp_path, mocker, runner)

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        verify=True,
        verify_identity=identity,
        verify_oidc_issuer=issuer,
    )
    with pytest.raises(ChartResolutionError, match="identity and an OIDC issuer"), chart.resolve():
        pass

    assert runner.of("cosign") == []


# ---------------------------------------------------------------------------
# helm pull failure — cleanup
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_helm_pull_failure_raises_chart_resolution_error(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """helm pull non-zero: ChartResolutionError raised; tempdir cleaned."""
    mocker.patch(
        _HELM_PATCH,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: chart not found"
        ),
    )
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", version="0.1.0")
    with pytest.raises(ChartResolutionError) as exc_info, chart.resolve():
        pass

    assert "chart not found" in str(exc_info.value)
    assert not tmp_path.exists()


# ---------------------------------------------------------------------------
# Registry login — with / without creds
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_without_registry_creds_skips_registry_login(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """username=None: registry login is never called."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(reference="127.0.0.1:5555/charts/redis")
    with chart.resolve():
        pass

    # Only helm pull called, not login
    assert mock_helm.call_count == 1
    argv = mock_helm.call_args.args[0]
    assert "registry" not in argv


@pytest.mark.unit
def test_resolve_secret_str_password_unwrapped_at_single_site(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """R13: SecretStr unwrapped exactly once; plaintext not in any argv."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        registry_username="alice",
        registry_password=SecretStr("s3cr3t-password"),
    )
    with chart.resolve():
        pass

    # The plaintext must not appear in any argv (R4 / R13)
    for call in mock_helm.call_args_list:
        for arg in call.args[0]:
            assert "s3cr3t-password" not in str(arg), (
                f"Plaintext password leaked into argv: {call.args[0]}"
            )
    # Password is passed via input= to the login call
    login_call = mock_helm.call_args_list[0]
    assert login_call.kwargs.get("input") == "s3cr3t-password"


# ---------------------------------------------------------------------------
# env isolation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_passes_4_isolated_env_vars(tmp_path: pathlib.Path, mocker: Any) -> None:
    """All helm subprocess calls receive 4 isolated HELM_/DOCKER_ env vars (RESEARCH §5)."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        registry_username="alice",
        registry_password=SecretStr("pass"),
    )
    with chart.resolve():
        pass

    # helm calls: registry_login + pull_oci — both get the 4 env vars
    for call in mock_helm.call_args_list:
        env = call.kwargs["env"]
        assert "HELM_REGISTRY_CONFIG" in env
        assert "DOCKER_CONFIG" in env
        assert "HELM_REPOSITORY_CONFIG" in env
        assert "HELM_REPOSITORY_CACHE" in env
        # All paths should point inside the tmpdir
        assert str(tmp_path) in env["HELM_REGISTRY_CONFIG"]
        assert env["DOCKER_CONFIG"] == str(tmp_path / "docker-config")
        assert env["HELM_REGISTRY_CONFIG"] == str(tmp_path / "docker-config" / "config.json")
        assert str(tmp_path) in env["HELM_REPOSITORY_CONFIG"]
        assert str(tmp_path) in env["HELM_REPOSITORY_CACHE"]


# ---------------------------------------------------------------------------
# Version flag passthrough
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_with_version_passes_version_flag(tmp_path: pathlib.Path, mocker: Any) -> None:
    """--version flag is passed to helm pull when version is set."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", version="18.5.0")
    with chart.resolve():
        pass

    argv = mock_helm.call_args.args[0]
    assert "--version" in argv
    assert "18.5.0" in argv


@pytest.mark.unit
def test_resolve_without_version_omits_version_flag(tmp_path: pathlib.Path, mocker: Any) -> None:
    """No --version flag in helm pull argv when version is None."""
    mock_helm = mocker.patch(_HELM_PATCH, return_value=_success())
    _make_chart_dir(tmp_path, "redis")
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )

    chart = OciChart(reference="127.0.0.1:5555/charts/redis", version=None)
    with chart.resolve():
        pass

    argv = mock_helm.call_args.args[0]
    assert "--version" not in argv


# ---------------------------------------------------------------------------
# R7: single-subdir discovery negative branch
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_resolve_raises_chart_resolution_error_when_no_subdir_after_untar(
    tmp_path: pathlib.Path, mocker: Any
) -> None:
    """R7: zero unpacked subdirs → ChartResolutionError with descriptive message."""
    mocker.patch(_HELM_PATCH, return_value=_success())
    mocker.patch(
        "aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp",
        return_value=str(tmp_path),
    )
    # Create unpack_dir but leave it empty (no chart dir inside)
    (tmp_path / "unpacked").mkdir()

    chart = OciChart(reference="127.0.0.1:5555/charts/redis")
    with pytest.raises(ChartResolutionError) as exc_info, chart.resolve():
        pass

    assert "expected exactly one unpacked chart dir" in str(exc_info.value)
    assert "found 0" in str(exc_info.value)
