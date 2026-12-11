"""Unit tests for the scrubbed subprocess environment and its use by helm and cosign calls."""

from __future__ import annotations

import os
import pathlib
from subprocess import CompletedProcess
from typing import Any

import pytest
from pydantic import SecretStr

from aws_eks_helm_deploy.chart.oci import OciChart
from aws_eks_helm_deploy.helm.client import HelmClient
from aws_eks_helm_deploy.settings import Settings
from aws_eks_helm_deploy.subprocess_env import _secret_setting_vars, scrubbed_environ

_SECRETS: dict[str, str] = {
    "AWS_ACCESS_KEY_ID": "AKIAEXAMPLEKEY",
    "AWS_SECRET_ACCESS_KEY": "aws-secret-value",
    "AWS_SESSION_TOKEN": "aws-session-value",
    "AWS_WEB_IDENTITY_TOKEN_FILE": "/var/run/token",
    "AWS_PROFILE": "prod",
    "BITBUCKET_STEP_OIDC_TOKEN": "oidc-jwt-value",
    "BITBUCKET_TOKEN": "bb-token-value",
    "REGISTRY_USERNAME": "registry-user-value",
    "REGISTRY_PASSWORD": "registry-pass-value",
}
_KEPT: dict[str, str] = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/home/pipe",
    "HELM_DEBUG": "1",
    "HELM_REGISTRY_CONFIG": "/tmp/x/config.json",
}


@pytest.fixture
def secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {**_SECRETS, **_KEPT}.items():
        monkeypatch.setenv(key, value)


def _assert_scrubbed(env: dict[str, str]) -> None:
    assert not [k for k in env if k.startswith("AWS_")]
    for key in ("BITBUCKET_STEP_OIDC_TOKEN", "BITBUCKET_TOKEN", "REGISTRY_PASSWORD"):
        assert key not in env
    assert "REGISTRY_USERNAME" not in env
    assert not set(_SECRETS.values()) & set(env.values())
    assert "PATH" in env


@pytest.mark.unit
def test_scrubbed_environ_removes_secrets_and_keeps_the_rest(secret_env: None) -> None:
    env = scrubbed_environ()
    _assert_scrubbed(env)
    for key, value in _KEPT.items():
        assert env[key] == value


@pytest.mark.unit
def test_scrubbed_environ_accepts_explicit_base_and_does_not_mutate_it() -> None:
    base = {"PATH": "/bin", "AWS_REGION": "eu-central-1", "HELM_REGISTRY_CONFIG": "/c"}
    assert scrubbed_environ(base) == {"PATH": "/bin", "HELM_REGISTRY_CONFIG": "/c"}
    assert "AWS_REGION" in base


@pytest.mark.unit
def test_secret_vars_are_derived_from_settings() -> None:
    names = _secret_setting_vars()
    expected = {
        f.alias
        for f in Settings.model_fields.values()
        if "SecretStr" in repr(f.annotation) and f.alias
    }
    assert names == expected
    assert {
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "REGISTRY_PASSWORD",
        "BITBUCKET_TOKEN",
    } <= names
    assert "AWS_ACCESS_KEY_ID" not in names


# ---------------------------------------------------------------------------
# helm client call paths
# ---------------------------------------------------------------------------

_HELM_RUN = "aws_eks_helm_deploy.helm.client.subprocess.run"


def _client() -> HelmClient:
    return HelmClient(kubeconfig_path=pathlib.Path("/tmp/test-kubeconfig.yaml"))


def _ok(stdout: str = "") -> CompletedProcess[str]:
    return CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


@pytest.mark.unit
def test_run_helm_env_is_scrubbed(secret_env: None, mocker: Any) -> None:
    mock_popen = mocker.patch("aws_eks_helm_deploy.helm.client.subprocess.Popen")
    mock_popen.return_value.communicate.return_value = ("[]", "")
    mock_popen.return_value.returncode = 0
    _client().history("rel", "default", "30s")
    _assert_scrubbed(mock_popen.call_args.kwargs["env"])


@pytest.mark.unit
def test_run_helm_subcommand_env_is_scrubbed(secret_env: None, mocker: Any) -> None:
    mock_run = mocker.patch(_HELM_RUN, return_value=_ok())
    _client().repo_add("bitnami", "https://example.invalid", dict(os.environ))
    env = mock_run.call_args.kwargs["env"]
    _assert_scrubbed(env)
    assert env["HELM_REGISTRY_CONFIG"] == "/tmp/x/config.json"


@pytest.mark.unit
def test_registry_login_env_is_scrubbed(secret_env: None, mocker: Any) -> None:
    mock_run = mocker.patch(_HELM_RUN, return_value=_ok())
    _client().registry_login("ghcr.io", "alice", "pw", dict(os.environ))
    kwargs = mock_run.call_args.kwargs
    _assert_scrubbed(kwargs["env"])
    assert kwargs["input"] == "pw"


# ---------------------------------------------------------------------------
# chart/oci.py: helm login, helm pull and cosign verify
# ---------------------------------------------------------------------------

_DIGEST = "sha256:" + "a" * 64


@pytest.mark.unit
def test_oci_chart_helm_and_cosign_env_is_scrubbed(
    secret_env: None, tmp_path: pathlib.Path, mocker: Any
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def _run(argv: list[str], **kwargs: Any) -> CompletedProcess[str]:
        calls.append((argv, kwargs))
        return _ok(f"Digest: {_DIGEST}\n" if "pull" in argv else "")

    mocker.patch("aws_eks_helm_deploy.chart.oci.subprocess.run", side_effect=_run)
    chart_dir = tmp_path / "unpacked" / "redis"
    chart_dir.mkdir(parents=True)
    (chart_dir / "Chart.yaml").write_text("name: redis\nversion: 0.1.0\n")
    mocker.patch("aws_eks_helm_deploy.chart.oci.tempfile.mkdtemp", return_value=str(tmp_path))

    chart = OciChart(
        reference="127.0.0.1:5555/charts/redis",
        registry_username="alice",
        registry_password=SecretStr("registry-pass-value"),
        verify=True,
        verify_identity="alice@example.com",
        verify_oidc_issuer="https://accounts.example.com",
    )
    with chart.resolve():
        pass

    assert [c[0][0] for c in calls] == ["helm", "helm", "cosign"]
    for _, kwargs in calls:
        env = kwargs["env"]
        _assert_scrubbed(env)
        assert env["DOCKER_CONFIG"] == str(tmp_path / "docker-config")
        assert env["HELM_REGISTRY_CONFIG"] == str(tmp_path / "docker-config" / "config.json")


# ---------------------------------------------------------------------------
# kube overrides and helm-diff output variables
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "name",
    [
        "HELM_KUBEAPISERVER",
        "HELM_KUBETOKEN",
        "HELM_KUBECAFILE",
        "HELM_KUBEINSECURE_SKIP_TLS_VERIFY",
        "HELM_KUBECONTEXT",
        "HELM_KUBEASUSER",
        "HELM_KUBEASGROUPS",
        "HELM_KUBETLS_SERVER_NAME",
        "KUBECONFIG",
        "HELM_DIFF_OUTPUT",
        "HELM_DIFF_COLOR",
    ],
)
def test_scrubbed_environ_drops_kube_overrides_and_diff_format_vars(name: str) -> None:
    assert scrubbed_environ({"PATH": "/bin", name: "x"}) == {"PATH": "/bin"}


@pytest.mark.unit
def test_scrubbed_environ_keeps_other_helm_variables() -> None:
    base = {
        "HELM_CACHE_HOME": "/cache",
        "HELM_CONFIG_HOME": "/config",
        "HELM_DEBUG": "1",
        "HELM_DIFF_THREE_WAY_MERGE": "true",
        "KUBERNETES_SERVICE_HOST": "10.0.0.1",
    }
    assert scrubbed_environ(base) == base
