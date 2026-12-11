"""subprocess-mocked tests for HelmClient.upgrade_install + HelmClient.history.

Covers exit-code mapping (HelmExecutionError exit=5, HelmTimeoutError exit=6),
32 KB stderr truncation, REVISION:\\s*(\\d+) parsing, helm history JSON parsing,
and subprocess argv contract. Uses pytest-mock's ``mocker`` fixture.

Patch targets: ``aws_eks_helm_deploy.helm.client.subprocess.Popen`` for the long-running
helm process (``_run_helm``, via ``_patch_helm``) and
``aws_eks_helm_deploy.helm.client.subprocess.run`` for chart-resolution subcommands.
"""

from __future__ import annotations

import pathlib
import subprocess
from subprocess import CompletedProcess
from types import SimpleNamespace
from typing import Any

import pytest

from aws_eks_helm_deploy.errors import ChartResolutionError, HelmExecutionError, HelmTimeoutError
from aws_eks_helm_deploy.helm.client import (
    STDERR_MAX_BYTES,
    TRUNCATION_MARKER,
    HelmClient,
    HelmRevision,
)

_PATCH_TARGET = "aws_eks_helm_deploy.helm.client.subprocess.run"
_POPEN_TARGET = "aws_eks_helm_deploy.helm.client.subprocess.Popen"


class _FakeProc:
    """Stand-in for ``subprocess.Popen`` driven by a script of communicate() outcomes."""

    def __init__(self, outcomes: list[Any], returncode: int = 0) -> None:
        self._outcomes = list(outcomes)
        self.returncode = returncode
        self.events: list[str] = []
        self.communicate_timeouts: list[float | None] = []

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        self.events.append("communicate")
        self.communicate_timeouts.append(timeout)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[no-any-return]

    def terminate(self) -> None:
        self.events.append("terminate")

    def kill(self) -> None:
        self.events.append("kill")


def _patch_helm(
    mocker: Any,
    *,
    return_value: CompletedProcess[str] | None = None,
    side_effect: BaseException | None = None,
) -> Any:
    """Patch ``subprocess.Popen`` for ``_run_helm``; returns the Popen mock.

    ``return_value`` makes communicate() succeed with that result. A ``side_effect`` of
    ``TimeoutExpired`` makes the first communicate() time out and the post-terminate one
    return the exception's partial stderr; any other exception is raised by Popen().
    """
    if return_value is not None:
        proc = _FakeProc([(return_value.stdout, return_value.stderr)], return_value.returncode)
        return mocker.patch(_POPEN_TARGET, return_value=proc)
    if isinstance(side_effect, subprocess.TimeoutExpired):
        raw = side_effect.stderr
        err = raw.decode() if isinstance(raw, bytes) else (raw or "")
        proc = _FakeProc([side_effect, ("", err)], -15)
        return mocker.patch(_POPEN_TARGET, return_value=proc)
    return mocker.patch(_POPEN_TARGET, side_effect=side_effect)


def _client() -> HelmClient:
    return HelmClient(kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"))


def _stub_chart(source_path: str = "/charts/minimal") -> Any:
    """Duck-typed substitute for ResolvedChart (lands in Plan 03-03)."""
    return SimpleNamespace(
        name="minimal",
        version="0.1.0",
        source_path=pathlib.Path(source_path),
    )


# ---------------------------------------------------------------------------
# upgrade_install — happy path + revision parsing
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_returns_helm_result_with_revision(mocker: Any) -> None:
    """Happy path: returncode=0 parses REVISION from stdout into HelmResult."""
    stdout = (
        'Release "r" has been upgraded. Happy Helming!\n'
        "NAME: r\n"
        "NAMESPACE: default\n"
        "REVISION: 3\n"
        "STATUS: deployed"
    )
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=""),
    )
    result = _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert result.returncode == 0
    assert result.revision == 3
    assert "Release" in result.stdout
    assert result.stderr == ""


@pytest.mark.unit
def test_upgrade_install_revision_none_when_not_in_stdout(mocker: Any) -> None:
    """If stdout has no REVISION: line, HelmResult.revision is None."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=0, stdout="some output without REVISION line", stderr=""
        ),
    )
    result = _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert result.revision is None


# ---------------------------------------------------------------------------
# upgrade_install — non-zero returncode
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_non_zero_returncode_raises_helm_execution_error(mocker: Any) -> None:
    """returncode=1 raises HelmExecutionError with exit_code=5 and message details."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr="Error: UPGRADE FAILED: template error",
        ),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert exc_info.value.exit_code == 5
    assert "returned 1" in str(exc_info.value)
    assert "template error" in str(exc_info.value)


@pytest.mark.unit
def test_upgrade_install_returncode_2_also_raises(mocker: Any) -> None:
    """Any non-zero returncode raises HelmExecutionError (covers the branch broadly)."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=2, stdout="", stderr="Error: bad"),
    )
    with pytest.raises(HelmExecutionError):
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")


# ---------------------------------------------------------------------------
# upgrade_install — timeout
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_timeout_raises_helm_timeout_error(mocker: Any) -> None:
    """subprocess.TimeoutExpired maps to HelmTimeoutError with exit_code=6."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert exc_info.value.exit_code == 6
    assert "timed out after 1260s" in str(exc_info.value)


@pytest.mark.unit
def test_upgrade_install_timeout_includes_partial_stderr_when_present(mocker: Any) -> None:
    """When TimeoutExpired.stderr has bytes, they appear in the HelmTimeoutError message."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(
            cmd=["helm"],
            timeout=60,
            output=None,
            stderr=b"partial error log line",
        ),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "60s")
    assert "partial error log line" in str(exc_info.value)


@pytest.mark.unit
def test_upgrade_install_timeout_with_none_stderr_does_not_crash(mocker: Any) -> None:
    """TimeoutExpired with stderr=None raises HelmTimeoutError without secondary exception."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600, stderr=None),
    )
    with pytest.raises(HelmTimeoutError):
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")


# ---------------------------------------------------------------------------
# upgrade_install — 32 KB stderr truncation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_truncates_stderr_when_over_32kb(mocker: Any) -> None:
    """stderr > 32 KB is truncated to last 32 KB with TRUNCATION_MARKER prefix."""
    big_stderr = "x" * (33 * 1024)
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[],
            returncode=0,
            stdout="OK\nREVISION: 1",
            stderr=big_stderr,
        ),
    )
    result = _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert result.stderr.startswith(TRUNCATION_MARKER)
    assert len(result.stderr) <= STDERR_MAX_BYTES + len(TRUNCATION_MARKER)


@pytest.mark.unit
def test_upgrade_install_does_not_truncate_when_stderr_under_32kb(mocker: Any) -> None:
    """Short stderr is returned unchanged (no TRUNCATION_MARKER)."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=0, stdout="OK\nREVISION: 2", stderr="short"
        ),
    )
    result = _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert result.stderr == "short"


@pytest.mark.unit
def test_upgrade_install_truncates_stderr_on_error_path_too(mocker: Any) -> None:
    """Truncation applies on failure path too (returncode=1 with big stderr)."""
    big_stderr = "y" * (33 * 1024)
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=big_stderr),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert TRUNCATION_MARKER in str(exc_info.value)


# ---------------------------------------------------------------------------
# upgrade_install — subprocess argv contract
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_invokes_popen_with_correct_argv(mocker: Any) -> None:
    """Popen is called with the exact argv, pipes, text mode and outer deadline."""
    mock_run = _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="REVISION: 1", stderr=""),
    )
    _client().upgrade_install("rel", _stub_chart(), "ns", ["v.yaml"], ["k=v"], 5, "300s")
    expected_argv = [
        "helm",
        "upgrade",
        "rel",
        "/charts/minimal",
        "--install",
        "--namespace",
        "ns",
        "--kubeconfig",
        "/tmp/test-kubeconfig.yaml",
        "--timeout",
        "300s",
        "--values",
        "v.yaml",
        "--set-string",
        "k=v",
        "--history-max",
        "5",
    ]
    assert mock_run.call_args.args[0] == expected_argv
    assert mock_run.call_args.kwargs["text"] is True
    assert mock_run.call_args.kwargs["stdout"] == subprocess.PIPE
    assert mock_run.call_args.kwargs["stderr"] == subprocess.PIPE
    assert mock_run.return_value.communicate_timeouts == [2 * 300 + 60]


@pytest.mark.unit
def test_upgrade_install_passes_env_os_environ_copy(
    mocker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """subprocess.run receives env=os.environ.copy() including test-injected vars."""
    monkeypatch.setenv("MY_TEST_VAR", "testvalue42")
    mock_run = _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="REVISION: 1", stderr=""),
    )
    _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    env_passed = mock_run.call_args.kwargs["env"]
    assert isinstance(env_passed, dict)
    assert "MY_TEST_VAR" in env_passed
    assert env_passed["MY_TEST_VAR"] == "testvalue42"


# ---------------------------------------------------------------------------
# history method
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_history_parses_json_into_helm_revision_list(mocker: Any) -> None:
    """helm history -o json is parsed into a list[HelmRevision]."""
    json_stdout = (
        '[{"revision": 1, "status": "superseded", "chart": "minimal-0.1.0", '
        '"description": "Install", "updated": "2026-01-01T00:00:00Z", "app_version": ""},'
        ' {"revision": 2, "status": "deployed", "chart": "minimal-0.1.0", '
        '"description": "Upgrade", "updated": "2026-01-02T00:00:00Z", "app_version": ""}]'
    )
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=json_stdout, stderr=""),
    )
    result = _client().history("rel", "ns", "600s")
    assert len(result) == 2
    assert result[0].revision == 1
    assert result[0].status == "superseded"
    assert result[1].status == "deployed"


@pytest.mark.unit
def test_history_invokes_correct_argv(mocker: Any) -> None:
    """helm history is called with the exact argv."""
    mock_run = _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="[]", stderr=""),
    )
    _client().history("rel", "ns", "600s")
    expected_argv = [
        "helm",
        "history",
        "rel",
        "-n",
        "ns",
        "-o",
        "json",
        "--kubeconfig",
        "/tmp/test-kubeconfig.yaml",
    ]
    assert mock_run.call_args.args[0] == expected_argv


@pytest.mark.unit
def test_history_non_zero_returncode_raises_helm_execution_error(mocker: Any) -> None:
    """returncode=1 from helm history raises HelmExecutionError with exit_code=5."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: release: not found"
        ),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().history("rel", "ns", "600s")
    assert exc_info.value.exit_code == 5


@pytest.mark.unit
def test_history_empty_list(mocker: Any) -> None:
    """stdout=[] returns an empty list without error."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="[]", stderr=""),
    )
    result = _client().history("rel", "ns", "600s")
    assert result == []


@pytest.mark.unit
def test_history_returns_helm_revision_instances(mocker: Any) -> None:
    """Each item in the returned list is a HelmRevision frozen dataclass instance."""
    json_stdout = (
        '[{"revision": 5, "status": "deployed", "chart": "app-1.2.3",'
        ' "description": "Upgrade complete", "updated": "2026-01-01T00:00:00Z",'
        ' "app_version": "1.0"}]'
    )
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=json_stdout, stderr=""),
    )
    result = _client().history("rel", "default", "600s")
    assert len(result) == 1
    assert isinstance(result[0], HelmRevision)
    assert result[0].revision == 5
    assert result[0].chart == "app-1.2.3"
    assert result[0].description == "Upgrade complete"


# ---------------------------------------------------------------------------
# repo_add — new method (Plan 04-06)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_repo_add_happy_path(mocker: Any) -> None:
    """repo_add happy path: subprocess.run returns 0, no exception raised."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    env = {"HELM_REPOSITORY_CONFIG": "/tmp/repos.yaml", "MARKER": "x"}
    _client().repo_add("bitnami", "https://charts.bitnami.com/bitnami", env)
    assert mock_run.call_count == 1
    assert mock_run.call_args.args[0] == [
        "helm",
        "repo",
        "add",
        "bitnami",
        "https://charts.bitnami.com/bitnami",
    ]
    assert mock_run.call_args.kwargs["env"] == env
    assert mock_run.call_args.kwargs["check"] is False
    assert mock_run.call_args.kwargs["timeout"] == 60


@pytest.mark.unit
def test_repo_add_non_zero_returncode_raises_chart_resolution_error(mocker: Any) -> None:
    """repo_add non-zero returncode raises ChartResolutionError (exit_code=4)."""
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: unauthorized"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_add("bitnami", "https://charts.bitnami.com/bitnami", {})
    assert exc_info.value.exit_code == 4
    assert "helm repo add bitnami returned 1" in str(exc_info.value)
    assert "unauthorized" in str(exc_info.value)


@pytest.mark.unit
def test_repo_add_timeout_raises_chart_resolution_error(mocker: Any) -> None:
    """repo_add TimeoutExpired raises ChartResolutionError with timeout info."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=60),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_add("bitnami", "https://charts.bitnami.com/bitnami", {})
    assert exc_info.value.exit_code == 4
    assert "60" in str(exc_info.value)


@pytest.mark.unit
def test_repo_add_timeout_with_stderr_includes_partial_stderr(mocker: Any) -> None:
    """repo_add TimeoutExpired with stderr bytes surfaces them in the error message."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(
            cmd=["helm"], timeout=60, output=None, stderr=b"partial output here"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_add("bitnami", "https://charts.bitnami.com/bitnami", {})
    assert "partial output here" in str(exc_info.value)


# ---------------------------------------------------------------------------
# repo_update — new method (Plan 04-06)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_repo_update_happy_path(mocker: Any) -> None:
    """repo_update happy path: subprocess.run returns 0, no exception raised."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    env = {"HELM_REPOSITORY_CACHE": "/tmp/cache", "MARKER": "y"}
    _client().repo_update("bitnami", env)
    assert mock_run.call_count == 1
    assert mock_run.call_args.args[0] == ["helm", "repo", "update", "bitnami"]
    assert mock_run.call_args.kwargs["env"] == env
    assert mock_run.call_args.kwargs["check"] is False
    assert mock_run.call_args.kwargs["timeout"] == 120


@pytest.mark.unit
def test_repo_update_non_zero_returncode_raises_chart_resolution_error(mocker: Any) -> None:
    """repo_update non-zero returncode raises ChartResolutionError (exit_code=4)."""
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: no repositories"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_update("bitnami", {})
    assert exc_info.value.exit_code == 4
    assert "helm repo update bitnami returned 1" in str(exc_info.value)


@pytest.mark.unit
def test_repo_update_timeout_raises_chart_resolution_error(mocker: Any) -> None:
    """repo_update TimeoutExpired raises ChartResolutionError."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=120),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_update("bitnami", {})
    assert exc_info.value.exit_code == 4
    assert "120" in str(exc_info.value)


@pytest.mark.unit
def test_repo_update_timeout_with_stderr_bytes(mocker: Any) -> None:
    """repo_update TimeoutExpired with stderr bytes includes them in the error."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(
            cmd=["helm"], timeout=120, output=None, stderr=b"network timeout partial"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().repo_update("bitnami", {})
    assert "network timeout partial" in str(exc_info.value)


# ---------------------------------------------------------------------------
# pull_repo — new method (Plan 04-06)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pull_repo_happy_path_with_version(mocker: Any) -> None:
    """pull_repo happy path with version: subprocess.run returns 0, no exception."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    env = {"HELM_REPOSITORY_CONFIG": "/tmp/repos.yaml", "MARKER": "z"}
    dest = pathlib.Path("/tmp/dest")
    untar_dir = pathlib.Path("/tmp/unpacked")
    _client().pull_repo("bitnami/redis", dest, untar_dir, "18.5.0", env)
    assert mock_run.call_count == 1
    assert mock_run.call_args.args[0] == [
        "helm",
        "pull",
        "bitnami/redis",
        "--destination",
        "/tmp/dest",
        "--untar",
        "--untardir",
        "/tmp/unpacked",
        "--version",
        "18.5.0",
    ]
    assert mock_run.call_args.kwargs["env"] == env
    assert mock_run.call_args.kwargs["check"] is False
    assert mock_run.call_args.kwargs["timeout"] == 600


@pytest.mark.unit
def test_pull_repo_happy_path_without_version(mocker: Any) -> None:
    """pull_repo without version: no --version flag in argv."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    dest = pathlib.Path("/tmp/dest")
    untar_dir = pathlib.Path("/tmp/unpacked")
    _client().pull_repo("bitnami/redis", dest, untar_dir, None, {})
    argv = mock_run.call_args.args[0]
    assert "--version" not in argv
    assert argv == [
        "helm",
        "pull",
        "bitnami/redis",
        "--destination",
        "/tmp/dest",
        "--untar",
        "--untardir",
        "/tmp/unpacked",
    ]


@pytest.mark.unit
def test_pull_repo_non_zero_returncode_raises_chart_resolution_error(mocker: Any) -> None:
    """pull_repo non-zero returncode raises ChartResolutionError (exit_code=4)."""
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: chart not found"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().pull_repo(
            "bitnami/redis", pathlib.Path("/tmp/dest"), pathlib.Path("/tmp/up"), "18.5.0", {}
        )
    assert exc_info.value.exit_code == 4
    assert "helm pull bitnami/redis returned 1" in str(exc_info.value)
    assert "chart not found" in str(exc_info.value)


@pytest.mark.unit
def test_pull_repo_timeout_raises_chart_resolution_error(mocker: Any) -> None:
    """pull_repo TimeoutExpired raises ChartResolutionError."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().pull_repo(
            "bitnami/redis", pathlib.Path("/tmp/dest"), pathlib.Path("/tmp/up"), None, {}
        )
    assert exc_info.value.exit_code == 4
    assert "600" in str(exc_info.value)


# ---------------------------------------------------------------------------
# registry_login — new method (Plan 04-07)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_login_happy_path_password_via_input_not_argv(mocker: Any) -> None:
    """registry_login passes password via input=, NEVER in argv (R4).

    Verifies:
    - subprocess.run receives input="hunter2"
    - argv does NOT contain "hunter2" anywhere
    - timeout=60
    """
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="Login Succeeded", stderr=""),
    )
    env = {"HELM_REGISTRY_CONFIG": "/tmp/reg.json", "DOCKER_CONFIG": "/tmp/docker"}
    _client().registry_login("127.0.0.1:5555", "alice", "hunter2", env)
    assert mock_run.call_count == 1
    # Password must appear in input=, NOT in argv
    assert mock_run.call_args.kwargs["input"] == "hunter2"
    assert "hunter2" not in mock_run.call_args.args[0]  # argv does not contain password
    # Timeout and env passthrough
    assert mock_run.call_args.kwargs["timeout"] == 60
    assert mock_run.call_args.kwargs["env"] == env


@pytest.mark.unit
def test_registry_login_argv_contains_password_stdin_flag(mocker: Any) -> None:
    """registry_login argv includes --password-stdin (not --password <value>)."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    _client().registry_login("ghcr.io", "bob", "s3cr3t", {})
    argv = mock_run.call_args.args[0]
    assert "--password-stdin" in argv
    # Negative: the literal form '--password' followed by value must NOT appear
    # (--password-stdin is OK, but '--password' with a space + value is forbidden)
    assert "s3cr3t" not in argv


@pytest.mark.unit
def test_registry_login_non_zero_returncode_raises_chart_resolution_error(mocker: Any) -> None:
    """registry_login non-zero returncode raises ChartResolutionError (exit_code=4)."""
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: unauthorized"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().registry_login("ghcr.io", "alice", "bad-pass", {})
    assert exc_info.value.exit_code == 4
    assert "registry login ghcr.io returned 1" in str(exc_info.value)
    assert "unauthorized" in str(exc_info.value)


@pytest.mark.unit
def test_registry_login_timeout_raises_chart_resolution_error(mocker: Any) -> None:
    """registry_login TimeoutExpired raises ChartResolutionError."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=60),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().registry_login("ghcr.io", "alice", "pass", {})
    assert exc_info.value.exit_code == 4
    assert "60" in str(exc_info.value)


# ---------------------------------------------------------------------------
# pull_oci — new method (Plan 04-07)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pull_oci_returns_stdout(mocker: Any) -> None:
    """pull_oci returns helm's stdout so callers can read the pulled digest."""
    out = "Pulled: h/r/c:1\nDigest: sha256:" + "ab" * 32 + "\n"
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout=out, stderr=""),
    )
    got = _client().pull_oci("h/r/c", pathlib.Path("/d"), pathlib.Path("/u"), "1", {})
    assert got == out


@pytest.mark.unit
def test_pull_oci_happy_path_with_version(mocker: Any) -> None:
    """pull_oci happy path with version: subprocess.run returns 0, no exception."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    env = {
        "HELM_REGISTRY_CONFIG": "/tmp/reg.json",
        "DOCKER_CONFIG": "/tmp/docker",
        "MARKER": "oci",
    }
    dest = pathlib.Path("/tmp/dest")
    untar_dir = pathlib.Path("/tmp/unpacked")
    _client().pull_oci("127.0.0.1:5555/charts/redis", dest, untar_dir, "18.5.0", env)
    assert mock_run.call_count == 1
    assert mock_run.call_args.args[0] == [
        "helm",
        "pull",
        "oci://127.0.0.1:5555/charts/redis",
        "--destination",
        "/tmp/dest",
        "--untar",
        "--untardir",
        "/tmp/unpacked",
        "--version",
        "18.5.0",
    ]
    assert mock_run.call_args.kwargs["env"] == env
    assert mock_run.call_args.kwargs["check"] is False
    assert mock_run.call_args.kwargs["timeout"] == 600


@pytest.mark.unit
def test_pull_oci_happy_path_without_version(mocker: Any) -> None:
    """pull_oci without version: no --version flag in argv."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    dest = pathlib.Path("/tmp/dest")
    untar_dir = pathlib.Path("/tmp/unpacked")
    _client().pull_oci("127.0.0.1:5555/charts/redis", dest, untar_dir, None, {})
    argv = mock_run.call_args.args[0]
    assert "--version" not in argv
    assert "oci://127.0.0.1:5555/charts/redis" in argv
    assert "--untar" in argv


@pytest.mark.unit
def test_pull_oci_non_zero_returncode_raises_chart_resolution_error(mocker: Any) -> None:
    """pull_oci non-zero returncode raises ChartResolutionError (exit_code=4)."""
    mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: chart not found in registry"
        ),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().pull_oci(
            "ghcr.io/org/chart",
            pathlib.Path("/tmp/dest"),
            pathlib.Path("/tmp/up"),
            "1.0.0",
            {},
        )
    assert exc_info.value.exit_code == 4
    assert "helm pull oci://ghcr.io/org/chart returned 1" in str(exc_info.value)
    assert "chart not found" in str(exc_info.value)


@pytest.mark.unit
def test_pull_oci_timeout_raises_chart_resolution_error(mocker: Any) -> None:
    """pull_oci TimeoutExpired raises ChartResolutionError."""
    mocker.patch(
        _PATCH_TARGET,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600),
    )
    with pytest.raises(ChartResolutionError) as exc_info:
        _client().pull_oci(
            "ghcr.io/org/chart", pathlib.Path("/tmp/dest"), pathlib.Path("/tmp/up"), None, {}
        )
    assert exc_info.value.exit_code == 4
    assert "600" in str(exc_info.value)


@pytest.mark.unit
def test_pull_oci_env_passthrough(mocker: Any) -> None:
    """pull_oci passes env dict to subprocess.run (env isolation assertion)."""
    mock_run = mocker.patch(
        _PATCH_TARGET,
        return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    )
    env = {
        "HELM_REGISTRY_CONFIG": "/tmp/reg.json",
        "DOCKER_CONFIG": "/tmp/docker",
        "HELM_REPOSITORY_CONFIG": "/tmp/repos.yaml",
        "HELM_REPOSITORY_CACHE": "/tmp/cache",
    }
    _client().pull_oci(
        "127.0.0.1:5555/charts/redis",
        pathlib.Path("/tmp/dest"),
        pathlib.Path("/tmp/up"),
        None,
        env,
    )
    assert mock_run.call_args.kwargs["env"] == env


# ---------------------------------------------------------------------------
# Redactor wiring — SEC-06 / CONTEXT D1 (Plan 05-02)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_install_routes_stdout_and_stderr_through_redactor(mocker: Any) -> None:
    """upgrade_install delegates both stdout and stderr through the injected redactor.

    Uses a tracking redactor (closure) to verify the delegation — proving the wiring,
    not the redactor's correctness (that lives in test_helm_redact.py).
    """
    calls: list[str] = []

    def tracking_redactor(text: str) -> str:
        calls.append(text)
        return text

    raw_stdout = (
        "REVISION: 1\napiVersion: v1\nkind: Secret\nmetadata:\n  name: x\ndata:\n  pw: dGVzdA==\n"
    )
    raw_stderr = "some stderr text\n"
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=raw_stdout, stderr=raw_stderr),
    )
    client = HelmClient(
        kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"),
        redactor=tracking_redactor,
    )
    client.upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    # Redactor must have been called with the raw stdout AND raw stderr at least once each.
    assert raw_stdout in calls, "tracking_redactor was not called with raw stdout"
    assert raw_stderr in calls, "tracking_redactor was not called with raw stderr"


@pytest.mark.unit
def test_history_routes_stdout_and_stderr_through_redactor(mocker: Any) -> None:
    """history delegates stdout through redactor on success and stderr on error path.

    Two sub-cases are verified using the tracking redactor:
    - Happy path: stdout (json.loads path) is passed through the redactor.
    - Error path: stderr is passed through the redactor (via HelmExecutionError).
    """
    stdout_calls: list[str] = []
    stderr_calls: list[str] = []

    def tracking_redactor(text: str) -> str:
        # Distinguish stdout vs stderr by format heuristic: JSON starts with '['
        if text.startswith("[") or text == "":
            stdout_calls.append(text)
        else:
            stderr_calls.append(text)
        return text

    # Sub-case 1: happy path — redactor receives stdout.
    json_stdout = (
        '[{"revision": 1, "status": "deployed", "chart": "app-1.0.0",'
        ' "description": "Install complete", "updated": "2026-01-01T00:00:00Z",'
        ' "app_version": "1.0"}]'
    )
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=json_stdout, stderr=""),
    )
    client = HelmClient(
        kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"),
        redactor=tracking_redactor,
    )
    client.history("rel", "ns", "600s")
    assert json_stdout in stdout_calls, "tracking_redactor was not called with raw stdout"

    # Sub-case 2: error path — redactor receives stderr.
    raw_stderr = "Error: release not found\n"
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=raw_stderr),
    )
    with pytest.raises(HelmExecutionError):
        client.history("rel", "ns", "600s")
    assert raw_stderr in stderr_calls, "tracking_redactor was not called with raw stderr"


@pytest.mark.unit
def test_default_redactor_redacts_secret_in_upgrade_install_stdout(mocker: Any) -> None:
    """Default redact_helm_output scrubs kind: Secret from upgrade_install stdout end-to-end.

    Constructs HelmClient WITHOUT explicit redactor= to prove the default wiring.
    Verifies that the sentinel appears and the raw base64 bytes do not.
    """
    helm_stdout = "apiVersion: v1\nkind: Secret\nmetadata:\n  name: x\ndata:\n  pw: dGVzdA==\n"
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=helm_stdout, stderr=""),
    )
    # No explicit redactor= — default redact_helm_output is used.
    result = HelmClient(kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml")).upgrade_install(
        "r", _stub_chart(), "default", [], [], None, "600s"
    )
    assert "<redacted>" in result.stdout
    assert "dGVzdA==" not in result.stdout


# ---------------------------------------------------------------------------
# diff method — PIPE-02 / SEC-06 (Plan 05-03)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_diff_success_exit_0_returns_redacted_stdout(mocker: Any) -> None:
    """returncode=0 (no diff) returns the redacted stdout string."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="no changes\n", stderr=""),
    )
    result = _client().diff("r", _stub_chart(), "default", [], [], "600s")
    assert result == "no changes\n"


@pytest.mark.unit
def test_diff_failure_exit_1_raises_helm_execution_error(mocker: Any) -> None:
    """returncode=1 is a helm-diff error (no --detailed-exitcode) and must not pass silently."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: failed to render chart"
        ),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().diff("r", _stub_chart(), "default", [], [], "600s")
    assert exc_info.value.exit_code == 5
    assert "returned 1" in str(exc_info.value)


@pytest.mark.unit
def test_diff_failure_exit_2_raises_helm_execution_error(mocker: Any) -> None:
    """returncode=2 (error) raises HelmExecutionError with exit_code=5."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=2, stdout="", stderr="something went wrong"
        ),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().diff("r", _stub_chart(), "default", [], [], "600s")
    assert exc_info.value.exit_code == 5
    assert "returned 2" in str(exc_info.value)


@pytest.mark.unit
def test_diff_routes_stdout_and_stderr_through_redactor(mocker: Any) -> None:
    """diff() routes stdout through the injected redactor (SEC-06 / T-05-01 gate).

    Uses a tracking redactor to verify delegation — proving the wiring, not the
    redactor's correctness (that lives in test_helm_redact.py).
    """
    calls: list[str] = []

    def tracking_redactor(text: str) -> str:
        calls.append(text)
        return text.replace("dGVzdA==", "<redacted>")

    raw_stdout = "apiVersion: v1\nkind: Secret\ndata:\n  pw: dGVzdA==\n"
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout=raw_stdout, stderr=""),
    )
    client = HelmClient(
        kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"),
        redactor=tracking_redactor,
    )
    result = client.diff("r", _stub_chart(), "default", [], [], "600s")
    # Redactor must have been called with the raw stdout
    assert raw_stdout in calls, "tracking_redactor was not called with raw stdout"
    # Returned text must reflect redaction
    assert "<redacted>" in result
    assert "dGVzdA==" not in result


@pytest.mark.unit
def test_diff_timeout_raises_helm_timeout_error(mocker: Any) -> None:
    """subprocess.TimeoutExpired raises HelmTimeoutError with exit_code=6."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().diff("r", _stub_chart(), "default", [], [], "600s")
    assert exc_info.value.exit_code == 6
    assert "timed out after 1260s" in str(exc_info.value)


@pytest.mark.unit
def test_diff_timeout_with_stderr_bytes_includes_partial_stderr(mocker: Any) -> None:
    """diff() TimeoutExpired with stderr bytes surfaces them in HelmTimeoutError message."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(
            cmd=["helm"], timeout=60, output=None, stderr=b"partial diff error output"
        ),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().diff("r", _stub_chart(), "default", [], [], "60s")
    assert "partial diff error output" in str(exc_info.value)


@pytest.mark.unit
def test_diff_timeout_with_none_stderr_does_not_crash(mocker: Any) -> None:
    """diff() TimeoutExpired with stderr=None raises HelmTimeoutError without side effects."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600, stderr=None),
    )
    with pytest.raises(HelmTimeoutError):
        _client().diff("r", _stub_chart(), "default", [], [], "600s")


# ---------------------------------------------------------------------------
# rollback method — PIPE-04 / SEC-06 (Plan 05-05)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_rollback_success_returncode_zero_returns_none(mocker: Any) -> None:
    """rollback happy path: returncode=0 returns None (not stdout)."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=0, stdout="Rollback was a success", stderr=""
        ),
    )
    result = _client().rollback(release="r", revision=2, namespace="ns", timeout="600s")
    assert result is None


@pytest.mark.unit
def test_rollback_failure_raises_helm_execution_error(mocker: Any) -> None:
    """returncode=1 from helm rollback raises HelmExecutionError with exit_code=5."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: release not found"
        ),
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        _client().rollback(release="r", revision=2, namespace="ns", timeout="600s")
    assert exc_info.value.exit_code == 5
    assert "returned 1" in str(exc_info.value)
    assert "release not found" in str(exc_info.value)


@pytest.mark.unit
def test_rollback_timeout_raises_helm_timeout_error(mocker: Any) -> None:
    """subprocess.TimeoutExpired in rollback maps to HelmTimeoutError with exit_code=6."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().rollback(release="r", revision=2, namespace="ns", timeout="600s")
    assert exc_info.value.exit_code == 6
    assert "timed out after 1260s" in str(exc_info.value)


@pytest.mark.unit
def test_rollback_routes_stderr_through_redactor(mocker: Any) -> None:
    """rollback() routes stderr through self._redactor on error path (T-05-01 gate).

    Uses a tracking redactor to verify delegation. Confirms Secret base64 data is
    scrubbed before appearing in the HelmExecutionError message.
    """
    calls: list[str] = []

    def tracking_redactor(text: str) -> str:
        calls.append(text)
        return text.replace("dGVzdA==", "<redacted>")

    raw_stderr = "some error\nkind: Secret\ndata:\n  pw: dGVzdA==\n"
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=raw_stderr),
    )
    client = HelmClient(
        kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"),
        redactor=tracking_redactor,
    )
    with pytest.raises(HelmExecutionError) as exc_info:
        client.rollback(release="r", revision=1, namespace="ns", timeout="600s")
    # Redactor must have been called with the raw stderr
    assert raw_stderr in calls, "tracking_redactor was not called with raw stderr"
    # Error message must contain <redacted>, NOT the raw base64
    assert "<redacted>" in str(exc_info.value)
    assert "dGVzdA==" not in str(exc_info.value)


@pytest.mark.unit
def test_rollback_timeout_with_stderr_bytes_includes_partial_stderr(mocker: Any) -> None:
    """rollback TimeoutExpired with stderr bytes surfaces them in HelmTimeoutError message."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(
            cmd=["helm"], timeout=60, output=None, stderr=b"partial rollback error"
        ),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().rollback(release="r", revision=2, namespace="ns", timeout="60s")
    assert "partial rollback error" in str(exc_info.value)


@pytest.mark.unit
def test_rollback_timeout_with_none_stderr_does_not_crash(mocker: Any) -> None:
    """rollback TimeoutExpired with stderr=None raises HelmTimeoutError without crash."""
    _patch_helm(
        mocker,
        side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=600, stderr=None),
    )
    with pytest.raises(HelmTimeoutError):
        _client().rollback(release="r", revision=2, namespace="ns", timeout="600s")


@pytest.mark.unit
def test_upgrade_install_safe_upgrade_true_argv_contains_description_marker(
    mocker: Any,
) -> None:
    """upgrade_install(safe_upgrade=True) passes helm-v4 canonical flags + description marker.

    Issue #70: argv now contains ``--wait --rollback-on-failure`` (the helm v4 canonical form);
    the deprecated --atomic alias from helm 3.x must NOT appear to avoid the stderr
    deprecation warning emitted by helm v4.2.2 (pkg/cmd/upgrade.go L292
    MarkDeprecated("atomic", "use --rollback-on-failure instead")).
    """
    mock_run = _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="REVISION: 1", stderr=""),
    )
    _client().upgrade_install("rel", _stub_chart(), "ns", [], [], None, "600s", safe_upgrade=True)
    argv_passed = mock_run.call_args.args[0]
    assert "pipe:safe-upgrade" in argv_passed
    assert "--wait" in argv_passed
    assert "--rollback-on-failure" in argv_passed
    assert "--atomic" not in argv_passed


# ---------------------------------------------------------------------------
# history timeout + launch failures (OSError)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_history_passes_parsed_timeout_to_subprocess(mocker: Any) -> None:
    """history() derives the outer deadline from the configured TIMEOUT (2x + 60 s)."""
    mock_run = _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=0, stdout="[]", stderr=""),
    )
    _client().history("rel", "ns", "2m")
    assert mock_run.return_value.communicate_timeouts == [2 * 120 + 60]


@pytest.mark.unit
def test_history_timeout_raises_helm_timeout_error(mocker: Any) -> None:
    """A hung helm history raises HelmTimeoutError (exit_code=6) instead of blocking."""
    _patch_helm(mocker, side_effect=subprocess.TimeoutExpired(cmd=["helm"], timeout=60))
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().history("rel", "ns", "60s")
    assert exc_info.value.exit_code == 6
    assert "helm history timed out after 180s" in str(exc_info.value)


@pytest.mark.unit
@pytest.mark.parametrize("method", ["upgrade", "history", "diff", "rollback"])
def test_os_error_launching_helm_raises_helm_execution_error(mocker: Any, method: str) -> None:
    """A missing helm binary maps to HelmExecutionError (exit 5), not an OSError."""
    _patch_helm(mocker, side_effect=FileNotFoundError(2, "No such file", "helm"))
    client = _client()
    calls = {
        "upgrade": lambda: client.upgrade_install(
            "r", _stub_chart(), "default", [], [], None, "600s"
        ),
        "history": lambda: client.history("r", "default", "600s"),
        "diff": lambda: client.diff("r", _stub_chart(), "default", [], [], "600s"),
        "rollback": lambda: client.rollback("r", 1, "default", "600s"),
    }
    with pytest.raises(HelmExecutionError) as exc_info:
        calls[method]()
    assert exc_info.value.exit_code == 5
    assert f"failed to start helm {method}" in str(exc_info.value)
    assert isinstance(exc_info.value.__cause__, FileNotFoundError)


# ---------------------------------------------------------------------------
# _run_helm lifecycle: helm's own deadline, outer deadline, interruption
# ---------------------------------------------------------------------------


def _calls() -> dict[str, Any]:
    client = _client()
    return {
        "upgrade": lambda: client.upgrade_install(
            "r", _stub_chart(), "default", [], [], None, "600s"
        ),
        "history": lambda: client.history("r", "default", "600s"),
        "diff": lambda: client.diff("r", _stub_chart(), "default", [], [], "600s"),
        "rollback": lambda: client.rollback("r", 1, "default", "600s"),
    }


@pytest.mark.unit
@pytest.mark.parametrize("method", ["upgrade", "history", "diff", "rollback"])
@pytest.mark.parametrize(
    "stderr",
    [
        "Error: UPGRADE FAILED: context deadline exceeded",
        "Error: timed out waiting for the condition",
        "Error: Context Deadline Exceeded",
    ],
)
def test_helms_own_deadline_maps_to_helm_timeout_error(
    mocker: Any, method: str, stderr: str
) -> None:
    """A non-zero helm exit whose stderr shows helm's own deadline is exit 6, not 5."""
    _patch_helm(
        mocker,
        return_value=CompletedProcess(args=[], returncode=1, stdout="", stderr=stderr),
    )
    with pytest.raises(HelmTimeoutError) as exc_info:
        _calls()[method]()
    assert exc_info.value.exit_code == 6
    assert f"helm {method} timed out" in str(exc_info.value)
    assert stderr in str(exc_info.value)


@pytest.mark.unit
def test_outer_deadline_terminates_helm_then_raises_timeout(mocker: Any) -> None:
    """On outer deadline helm gets SIGTERM and a 30 s grace; it is not killed if it exits."""
    proc = _FakeProc(
        [subprocess.TimeoutExpired(cmd=["helm"], timeout=1260), ("", "cancelled by signal")],
        returncode=-15,
    )
    mocker.patch(_POPEN_TARGET, return_value=proc)
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert exc_info.value.exit_code == 6
    assert "helm upgrade timed out after 1260s; last stderr: cancelled by signal" in str(
        exc_info.value
    )
    assert proc.events == ["communicate", "terminate", "communicate"]
    assert proc.communicate_timeouts == [1260, 30]


@pytest.mark.unit
def test_outer_deadline_kills_helm_when_terminate_is_ignored(mocker: Any) -> None:
    """If helm ignores SIGTERM for the grace period it is SIGKILLed."""
    proc = _FakeProc(
        [
            subprocess.TimeoutExpired(cmd=["helm"], timeout=1260),
            subprocess.TimeoutExpired(cmd=["helm"], timeout=30),
            ("", ""),
        ],
        returncode=-9,
    )
    mocker.patch(_POPEN_TARGET, return_value=proc)
    with pytest.raises(HelmTimeoutError) as exc_info:
        _client().history("r", "default", "600s")
    assert "last stderr" not in str(exc_info.value)
    assert proc.events == ["communicate", "terminate", "communicate", "kill", "communicate"]
    assert proc.communicate_timeouts == [1260, 30, None]


@pytest.mark.unit
@pytest.mark.parametrize("exc", [SystemExit(143), KeyboardInterrupt()])
def test_interruption_forwards_sigterm_to_helm_and_reraises(
    mocker: Any, exc: BaseException
) -> None:
    """SystemExit (SIGTERM handler) or Ctrl-C during communicate stops helm, then re-raises."""
    proc = _FakeProc([exc, ("", "")], returncode=-15)
    mocker.patch(_POPEN_TARGET, return_value=proc)
    warn = mocker.patch("aws_eks_helm_deploy.helm.client._log.warning")
    with pytest.raises(type(exc)):
        _client().upgrade_install("r", _stub_chart(), "default", [], [], None, "600s")
    assert proc.events == ["communicate", "terminate", "communicate"]
    warn.assert_called_once()


@pytest.mark.unit
def test_interruption_kills_helm_when_it_ignores_sigterm(mocker: Any) -> None:
    """Interruption escalates to SIGKILL after the grace period, then re-raises."""
    proc = _FakeProc(
        [SystemExit(143), subprocess.TimeoutExpired(cmd=["helm"], timeout=30), ("", "")],
        returncode=-9,
    )
    mocker.patch(_POPEN_TARGET, return_value=proc)
    with pytest.raises(SystemExit):
        _client().diff("r", _stub_chart(), "default", [], [], "600s")
    assert proc.events == ["communicate", "terminate", "communicate", "kill", "communicate"]


@pytest.mark.unit
def test_rollback_argv_includes_timeout_and_wait(mocker: Any) -> None:
    """rollback() passes --timeout always and --wait only when requested."""
    mock_popen = _patch_helm(
        mocker, return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    )
    _client().rollback("r", 2, "ns", "90s", wait=True)
    assert mock_popen.call_args.args[0][8:] == ["--timeout", "90s", "--wait"]
    mock_popen = _patch_helm(
        mocker, return_value=CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    )
    _client().rollback("r", 2, "ns", "90s")
    assert mock_popen.call_args.args[0][8:] == ["--timeout", "90s"]
