"""Unit tests for aws_eks_helm_deploy.actions.upgrade.

Requirements traceability:
    CHART-01: UpgradeAction.run invokes select_chart_source -> chart_source.resolve()
              -> HelmClient.upgrade_install (Phase 4 factory rewire)
    CHART-05: pipe.success emits exact 'Deployed chart ...' format per CONTEXT D7
    PIPE-01:  Full chain (auth -> token -> kubeconfig -> chart -> helm upgrade --install) wired
    PIPE-06:  Every failure mode raises a typed PipeError subclass; cli.py catches PipeError
    HISTORY-01: Settings.history_max with ge=0 validator (closes #17)
    HISTORY-02: settings.history_max flows through to HelmClient.upgrade_install(history_max=...)
    META-01:  INJECT_BITBUCKET_METADATA opt-in; 5 BITBUCKET_* vars; missing-var warn
    META-02:  Settings.inject_bitbucket_metadata default None — None and False both gate off inject
    META-03:  _check_bitbucket_values_yaml emits WARN when values.yaml has bitbucket: and is None
"""

from __future__ import annotations

import contextlib
import pathlib
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture
from structlog.testing import capture_logs

from aws_eks_helm_deploy.actions.upgrade import (
    BITBUCKET_META_VARS,
    BITBUCKET_VALUES_REGEX,
    UpgradeAction,
    _check_bitbucket_values_yaml,
    build_bitbucket_set_args,
)
from aws_eks_helm_deploy.chart import ChartSource
from aws_eks_helm_deploy.chart.base import ResolvedChart
from aws_eks_helm_deploy.eks.cluster import ClusterAccess
from aws_eks_helm_deploy.errors import (
    AuthenticationError,
    ChartResolutionError,
    ClusterAccessError,
    ConfigurationError,
    EksTokenError,
    HelmExecutionError,
    HelmTimeoutError,
    KubeconfigError,
)
from aws_eks_helm_deploy.helm.client import HelmResult
from aws_eks_helm_deploy.settings import Settings

# ---------------------------------------------------------------------------
# Helpers + fixtures
# ---------------------------------------------------------------------------


def _make_settings(**overrides: Any) -> Settings:
    """Construct a Settings with all required env vars pre-set via kwargs."""
    defaults: dict[str, Any] = dict(
        aws_access_key_id="AKIAIOSFODNN7EXAMPLE",
        aws_secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        aws_region="eu-central-1",
        cluster_name="test-cluster",
        chart="/tmp/chart-fixture",
        release_name="test-release",
        namespace="default",
    )
    return Settings(**(defaults | overrides))


def _resolved_chart() -> ResolvedChart:
    return ResolvedChart(
        name="minimal",
        version="0.1.0",
        source_path=pathlib.Path("/tmp/chart-fixture"),
    )


def _make_fake_source(resolved: ResolvedChart) -> Any:
    """Build a fake ChartSource whose .resolve() yields the given ResolvedChart."""
    return MagicMock(spec=ChartSource, resolve=lambda: contextlib.nullcontext(resolved))


def _cluster_access() -> ClusterAccess:
    return ClusterAccess(
        name="test-cluster",
        endpoint="https://test-cluster.example.com",
        ca_data="dGVzdA==",
        region="eu-central-1",
    )


def _helm_result() -> HelmResult:
    return HelmResult(
        stdout="Release 'test-release' has been upgraded. Happy Helming!\nREVISION: 3",
        stderr="",
        returncode=0,
        revision=3,
    )


@contextmanager  # type: ignore[arg-type]
def _kubeconfig_ctx(*_args: Any, **_kwargs: Any):  # type: ignore[no-untyped-def]
    """Fake write_kubeconfig context manager yielding a test Path."""
    yield pathlib.Path("/tmp/test-kubeconfig.yaml")


def _patch_all_happy(mocker: MockerFixture) -> dict[str, MagicMock]:
    """Patch all external dependencies for the happy-path tests.

    Returns a dict of all mock objects keyed by the dependency name.
    """
    fake_strategy = mocker.MagicMock()
    fake_strategy.get_credentials.return_value = mocker.MagicMock(
        to_boto3_kwargs=mocker.MagicMock(return_value={})
    )

    mocks = {
        "select_strategy": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.select_strategy",
            return_value=fake_strategy,
        ),
        "boto3_session": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.boto3.session.Session",
            return_value=mocker.MagicMock(),
        ),
        "get_cluster_access": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.get_cluster_access",
            return_value=_cluster_access(),
        ),
        "generate_eks_token": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.generate_eks_token",
            return_value="k8s-aws-v1.test-token",
        ),
        "write_kubeconfig": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.write_kubeconfig",
            side_effect=_kubeconfig_ctx,
        ),
        "select_chart_source": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.select_chart_source",
            return_value=_make_fake_source(_resolved_chart()),
        ),
        "helm_client_cls": mocker.patch(
            "aws_eks_helm_deploy.actions.upgrade.HelmClient",
        ),
    }
    mocks["helm_client_cls"].return_value.upgrade_install.return_value = _helm_result()
    mocks["strategy"] = fake_strategy
    return mocks


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_returns_0_on_success(mocker: MockerFixture) -> None:
    """UpgradeAction.run returns 0 on success and calls pipe.success with the exact message."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()
    action = UpgradeAction(settings)

    result = action.run(mock_pipe)

    assert result == 0
    mock_pipe.success.assert_called_once_with(
        "Deployed chart minimal (0.1.0) to release test-release"
        " in namespace default on cluster test-cluster"
    )
    _ = mocks  # mocks used for side-effects


@pytest.mark.unit
def test_run_emits_structlog_info_with_all_obs01_fields(mocker: MockerFixture) -> None:
    """UpgradeAction.run emits a structlog info event with all 9 OBS-01 stable fields."""
    _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()
    action = UpgradeAction(settings)

    with capture_logs() as logs:
        action.run(mock_pipe)

    upgrade_logs = [e for e in logs if e.get("event") == "upgrade complete"]
    assert len(upgrade_logs) == 1
    event = upgrade_logs[0]

    assert event["action"] == "upgrade"
    assert event["release"] == "test-release"
    assert event["namespace"] == "default"
    assert event["chart_source"] == "/tmp/chart-fixture"
    assert event["chart_name"] == "minimal"
    assert event["chart_version"] == "0.1.0"
    assert event["cluster"] == "test-cluster"
    assert event["helm_revision"] == 3
    assert isinstance(event["duration_ms"], int)


# ---------------------------------------------------------------------------
# Required-env-var checks
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_raises_configuration_error_when_cluster_name_missing(
    mocker: MockerFixture,
) -> None:
    """run() raises ConfigurationError(exit_code=1) when cluster_name is None."""
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(cluster_name=None)
    action = UpgradeAction(settings)

    with pytest.raises(ConfigurationError) as exc_info:
        action.run(mock_pipe)

    assert exc_info.value.exit_code == 1
    assert "CLUSTER_NAME" in str(exc_info.value)


@pytest.mark.unit
def test_run_raises_configuration_error_when_chart_missing(
    mocker: MockerFixture,
) -> None:
    """run() raises ConfigurationError(exit_code=1) when chart is None."""
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(chart=None)
    action = UpgradeAction(settings)

    with pytest.raises(ConfigurationError) as exc_info:
        action.run(mock_pipe)

    assert exc_info.value.exit_code == 1
    assert "CHART" in str(exc_info.value)


@pytest.mark.unit
def test_run_raises_configuration_error_when_release_name_missing(
    mocker: MockerFixture,
) -> None:
    """run() raises ConfigurationError(exit_code=1) when release_name is None."""
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(release_name=None)
    action = UpgradeAction(settings)

    with pytest.raises(ConfigurationError) as exc_info:
        action.run(mock_pipe)

    assert exc_info.value.exit_code == 1
    assert "RELEASE_NAME" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Error-branch propagation tests (PIPE-06)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_propagates_authentication_error_from_credentials(
    mocker: MockerFixture,
) -> None:
    """AuthenticationError from strategy.get_credentials() propagates through run()."""
    mocks = _patch_all_happy(mocker)
    mocks["strategy"].get_credentials.side_effect = AuthenticationError("STS denied")
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(AuthenticationError):
        action.run(mock_pipe)


@pytest.mark.unit
def test_run_propagates_cluster_access_error(mocker: MockerFixture) -> None:
    """ClusterAccessError from get_cluster_access() propagates through run()."""
    _patch_all_happy(mocker)
    mocker.patch(
        "aws_eks_helm_deploy.actions.upgrade.get_cluster_access",
        side_effect=ClusterAccessError("describe-cluster failed"),
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(ClusterAccessError):
        action.run(mock_pipe)


@pytest.mark.unit
def test_run_propagates_eks_token_error(mocker: MockerFixture) -> None:
    """EksTokenError from generate_eks_token() propagates through run()."""
    _patch_all_happy(mocker)
    mocker.patch(
        "aws_eks_helm_deploy.actions.upgrade.generate_eks_token",
        side_effect=EksTokenError("presign failed"),
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(EksTokenError):
        action.run(mock_pipe)


@pytest.mark.unit
def test_run_propagates_chart_resolution_error(mocker: MockerFixture) -> None:
    """ChartResolutionError from chart_source.resolve() propagates through run()."""
    _patch_all_happy(mocker)

    @contextmanager  # type: ignore[arg-type]
    def _raising_resolve():  # type: ignore[no-untyped-def]
        raise ChartResolutionError("chart not found")
        yield  # pragma: no cover

    mocker.patch(
        "aws_eks_helm_deploy.actions.upgrade.select_chart_source",
        return_value=MagicMock(spec=ChartSource, resolve=_raising_resolve),
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(ChartResolutionError):
        action.run(mock_pipe)


@pytest.mark.unit
def test_run_wraps_oserror_as_kubeconfig_error(mocker: MockerFixture) -> None:
    """OSError from write_kubeconfig raises KubeconfigError(exit_code=7) with __cause__ set."""
    _patch_all_happy(mocker)

    @contextmanager  # type: ignore[arg-type]
    def _raising_ctx(*_args: Any, **_kwargs: Any):  # type: ignore[no-untyped-def]
        raise OSError("disk full")
        yield  # pragma: no cover

    mocker.patch(
        "aws_eks_helm_deploy.actions.upgrade.write_kubeconfig",
        side_effect=_raising_ctx,
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(KubeconfigError) as exc_info:
        action.run(mock_pipe)

    assert exc_info.value.exit_code == 7
    assert isinstance(exc_info.value.__cause__, OSError)
    assert "disk full" in str(exc_info.value.__cause__)


@pytest.mark.unit
def test_run_maps_helm_launch_oserror_to_helm_execution_error(mocker: MockerFixture) -> None:
    """OSError from starting helm is a HelmExecutionError (exit 5), not a KubeconfigError."""
    from aws_eks_helm_deploy.errors import HelmExecutionError
    from aws_eks_helm_deploy.helm.client import HelmClient

    _patch_all_happy(mocker)
    mocker.patch("aws_eks_helm_deploy.actions.upgrade.HelmClient", HelmClient)
    mocker.patch(
        "aws_eks_helm_deploy.helm.client.subprocess.Popen",
        side_effect=FileNotFoundError(2, "No such file", "helm"),
    )

    with pytest.raises(HelmExecutionError) as exc_info:
        UpgradeAction(_make_settings()).run(mocker.MagicMock())

    assert exc_info.value.exit_code == 5


@pytest.mark.unit
def test_upgrade_action_forwards_wait_and_create_namespace(mocker: MockerFixture) -> None:
    """WAIT and CREATE_NAMESPACE reach HelmClient.upgrade_install."""
    mocks = _patch_all_happy(mocker)
    settings = _make_settings(wait=True, create_namespace=True)

    UpgradeAction(settings).run(mocker.MagicMock())

    kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert kwargs["wait"] is True
    assert kwargs["create_namespace"] is True


@pytest.mark.unit
def test_upgrade_action_wait_and_create_namespace_default_false(mocker: MockerFixture) -> None:
    mocks = _patch_all_happy(mocker)

    UpgradeAction(_make_settings()).run(mocker.MagicMock())

    kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert kwargs["wait"] is False
    assert kwargs["create_namespace"] is False


@pytest.mark.unit
def test_run_propagates_helm_execution_error(mocker: MockerFixture) -> None:
    """HelmExecutionError from upgrade_install() propagates through run()."""
    mocks = _patch_all_happy(mocker)
    mocks["helm_client_cls"].return_value.upgrade_install.side_effect = HelmExecutionError(
        "helm returned 1"
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(HelmExecutionError):
        action.run(mock_pipe)


@pytest.mark.unit
def test_run_propagates_helm_timeout_error(mocker: MockerFixture) -> None:
    """HelmTimeoutError from upgrade_install() propagates through run()."""
    mocks = _patch_all_happy(mocker)
    mocks["helm_client_cls"].return_value.upgrade_install.side_effect = HelmTimeoutError(
        "timed out"
    )
    mock_pipe = mocker.MagicMock()
    action = UpgradeAction(_make_settings())

    with pytest.raises(HelmTimeoutError):
        action.run(mock_pipe)


# ---------------------------------------------------------------------------
# Bitbucket metadata injection tests (META-01 + D5)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_inject_false_omits_bitbucket_set_args(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When inject_bitbucket_metadata=False, no bitbucket.* entries appear in set_args."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "42")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=False)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    set_args: list[str] = call_kwargs["set_args"]
    assert not any("bitbucket" in arg for arg in set_args)


@pytest.mark.unit
def test_inject_true_with_all_5_vars_adds_5_set_json_args(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All 5 BITBUCKET_* vars present -> 5 set_json_args entries in documented order.

    Values land on the --set-json pathway (META-01 / Pitfall 4 fix) so curly
    braces in BITBUCKET_STEP_TRIGGERER_UUID don't get parsed as YAML flow-set.
    """
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "99")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "my-repo")
    monkeypatch.setenv("BITBUCKET_COMMIT", "abc123def456")
    monkeypatch.setenv("BITBUCKET_TAG", "v1.2.3")
    monkeypatch.setenv("BITBUCKET_STEP_TRIGGERER_UUID", "{deadbeef-cafe-1234}")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    sja: list[str] = call_kwargs["set_json_args"]
    bb = [a for a in sja if "bitbucket." in a]
    assert len(bb) == 5
    assert bb[0] == 'bitbucket.bitbucket_build_number="99"'
    assert bb[1] == 'bitbucket.bitbucket_repo_slug="my-repo"'
    assert bb[2] == 'bitbucket.bitbucket_commit="abc123def456"'
    assert bb[3] == 'bitbucket.bitbucket_tag="v1.2.3"'
    assert bb[4] == 'bitbucket.bitbucket_step_triggerer_uuid="{deadbeef-cafe-1234}"'


@pytest.mark.unit
def test_inject_true_with_uuid_curly_braces_passes_through_verbatim(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Curly braces survive verbatim via --set-json (T-03-04-01, META-01 fix)."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "1")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "repo")
    monkeypatch.setenv("BITBUCKET_COMMIT", "abc")
    monkeypatch.setenv("BITBUCKET_TAG", "tag")
    monkeypatch.setenv("BITBUCKET_STEP_TRIGGERER_UUID", "{deadbeef-cafe-1234-5678-abcdef012345}")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    sja: list[str] = call_kwargs["set_json_args"]
    uuid_arg = next(a for a in sja if "triggerer" in a)
    assert uuid_arg == (
        'bitbucket.bitbucket_step_triggerer_uuid="{deadbeef-cafe-1234-5678-abcdef012345}"'
    )


@pytest.mark.unit
def test_inject_true_with_missing_var_warns_and_omits_that_arg(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """inject=True with only BUILD_NUMBER set -> 4 warnings + 1 set_json_arg (CONTEXT D5)."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "42")
    # Leave all other 4 BITBUCKET_* vars unset
    for env_var, _ in BITBUCKET_META_VARS[1:]:
        monkeypatch.delenv(env_var, raising=False)

    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True)
    action = UpgradeAction(settings)

    with capture_logs() as logs:
        action.run(mock_pipe)

    warning_logs = [e for e in logs if e.get("log_level") == "warning"]
    missing_key_warns = [e for e in warning_logs if e.get("event") == "missing_metadata_key"]
    assert len(missing_key_warns) == 4

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    sja: list[str] = call_kwargs["set_json_args"]
    bb = [a for a in sja if "bitbucket." in a]
    assert bb == ['bitbucket.bitbucket_build_number="42"']


@pytest.mark.unit
def test_inject_true_with_empty_string_treated_as_missing(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty-string BITBUCKET_TAG is treated as missing (warn + omit) per CONTEXT D5."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "1")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "repo")
    monkeypatch.setenv("BITBUCKET_COMMIT", "abc")
    monkeypatch.setenv("BITBUCKET_TAG", "")  # empty string
    monkeypatch.setenv("BITBUCKET_STEP_TRIGGERER_UUID", "{uuid}")

    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True)
    action = UpgradeAction(settings)

    with capture_logs() as logs:
        action.run(mock_pipe)

    missing_warns = [
        e
        for e in logs
        if e.get("log_level") == "warning" and e.get("event") == "missing_metadata_key"
    ]
    assert len(missing_warns) == 1
    assert missing_warns[0]["key"] == "BITBUCKET_TAG"

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    set_args: list[str] = call_kwargs["set_args"]
    assert not any("bitbucket_tag" in a for a in set_args)


@pytest.mark.unit
def test_user_set_values_on_set_string_bitbucket_on_set_json(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User-supplied set_values go on --set-string; bitbucket metadata on --set-json.

    Helm processes --set-string and --set-json independently; last-wins per
    key-path. Since bitbucket.* keys and user keys are distinct namespaces,
    ordering between the two flag groups is not observable on the chart side.
    """
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "1")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "repo")
    monkeypatch.setenv("BITBUCKET_COMMIT", "abc")
    monkeypatch.setenv("BITBUCKET_TAG", "v1")
    monkeypatch.setenv("BITBUCKET_STEP_TRIGGERER_UUID", "{uuid}")

    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True, set_values=["my.key=value"])
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    set_args: list[str] = call_kwargs["set_args"]
    sja: list[str] = call_kwargs["set_json_args"]
    assert set_args == ["my.key=value"]
    assert len([a for a in sja if "bitbucket." in a]) == 5
    assert not any("my.key" in a for a in sja)


# ---------------------------------------------------------------------------
# HISTORY_MAX wire-through tests (HISTORY-02)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_history_max_none_passes_none_to_helm_client(mocker: MockerFixture) -> None:
    """settings.history_max=None -> HelmClient.upgrade_install(history_max=None)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()  # history_max default is None
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["history_max"] is None


@pytest.mark.unit
def test_history_max_5_passes_5_to_helm_client(mocker: MockerFixture) -> None:
    """settings.history_max=5 -> HelmClient.upgrade_install(history_max=5)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(history_max=5)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["history_max"] == 5


@pytest.mark.unit
def test_history_max_0_passes_0_to_helm_client(mocker: MockerFixture) -> None:
    """settings.history_max=0 -> HelmClient.upgrade_install(history_max=0) (unlimited)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(history_max=0)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["history_max"] == 0


# ---------------------------------------------------------------------------
# Settings.timeout wire-through
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_settings_timeout_passes_to_helm_client(mocker: MockerFixture) -> None:
    """settings.timeout is passed verbatim to HelmClient.upgrade_install(timeout=...)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()  # default timeout is "600s" after Task 03-4-01
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["timeout"] == settings.timeout


# ---------------------------------------------------------------------------
# kubeconfig_override scaffold (Plan 03-05 integration test hook)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_kubeconfig_override_skips_cluster_access_and_token_generation(
    mocker: MockerFixture,
) -> None:
    """kubeconfig_override kwarg skips steps 4+5 (cluster_access, eks_token, write_kubeconfig)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    override_path = pathlib.Path("/tmp/kind-kubeconfig.yaml")
    settings = _make_settings()
    action = UpgradeAction(settings, kubeconfig_override=override_path)

    result = action.run(mock_pipe)

    assert result == 0
    mocks["get_cluster_access"].assert_not_called()
    mocks["generate_eks_token"].assert_not_called()
    mocks["write_kubeconfig"].assert_not_called()
    # HelmClient should be instantiated with the override path
    mocks["helm_client_cls"].assert_called_once_with(override_path)
    mock_pipe.success.assert_called_once()


# ---------------------------------------------------------------------------
# build_bitbucket_set_args standalone tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_build_bitbucket_set_args_returns_empty_when_all_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """build_bitbucket_set_args returns [] + 5 warnings when all BITBUCKET_* vars absent."""
    for env_var, _ in BITBUCKET_META_VARS:
        monkeypatch.delenv(env_var, raising=False)

    mock_logger = MagicMock()
    result = build_bitbucket_set_args(mock_logger)

    assert result == []
    assert mock_logger.warning.call_count == 5


@pytest.mark.unit
def test_build_bitbucket_set_args_meta_vars_order() -> None:
    """BITBUCKET_META_VARS has exactly 5 entries in documented order."""
    assert len(BITBUCKET_META_VARS) == 5
    env_var_names = [e for e, _ in BITBUCKET_META_VARS]
    assert env_var_names[0] == "BITBUCKET_BUILD_NUMBER"
    assert env_var_names[1] == "BITBUCKET_REPO_SLUG"
    assert env_var_names[2] == "BITBUCKET_COMMIT"
    assert env_var_names[3] == "BITBUCKET_TAG"
    assert env_var_names[4] == "BITBUCKET_STEP_TRIGGERER_UUID"


@pytest.mark.unit
def test_build_bitbucket_set_args_returns_unquoted_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deprecated wrapper still returns raw `key=value` strings for back-compat."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "42")
    for env_var, _ in BITBUCKET_META_VARS[1:]:
        monkeypatch.delenv(env_var, raising=False)

    mock_logger = MagicMock()
    result = build_bitbucket_set_args(mock_logger)

    assert result == ["bitbucket.bitbucket_build_number=42"]


# ---------------------------------------------------------------------------
# SAFE_UPGRADE kwarg forwarding (PIPE-05 / Plan 05-05)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_action_forwards_safe_upgrade_false_by_default(
    mocker: MockerFixture,
) -> None:
    """UpgradeAction.run passes safe_upgrade=False to upgrade_install by default (PIPE-05)."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()  # no SAFE_UPGRADE env var -> False
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["safe_upgrade"] is False


@pytest.mark.unit
def test_upgrade_action_forwards_safe_upgrade_true_when_env_set(
    mocker: MockerFixture,
) -> None:
    """UpgradeAction.run passes safe_upgrade=True to upgrade_install when SAFE_UPGRADE=true."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(safe_upgrade=True)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    assert call_kwargs["safe_upgrade"] is True


# ---------------------------------------------------------------------------
# _check_bitbucket_values_yaml unit tests (META-03 / D4)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_check_bitbucket_values_yaml_warns_when_match_and_setting_is_none(
    tmp_path: pathlib.Path,
) -> None:
    """WARN emitted when values.yaml has `bitbucket:` and inject_bitbucket_metadata is None."""
    (tmp_path / "values.yaml").write_text("bitbucket:\n  foo: bar\n", encoding="utf-8")
    mock_log = MagicMock()

    with capture_logs() as logs:
        _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_called_once_with(
        "meta.bitbucket_values_detected_without_opt_in",
        chart_dir=str(tmp_path),
        values_yaml=str(tmp_path / "values.yaml"),
    )
    _ = logs


@pytest.mark.unit
def test_check_bitbucket_values_yaml_silent_when_match_and_setting_is_true(
    tmp_path: pathlib.Path,
) -> None:
    """No WARN when values.yaml has `bitbucket:` but inject_bitbucket_metadata is True."""
    (tmp_path / "values.yaml").write_text("bitbucket:\n  foo: bar\n", encoding="utf-8")
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, True, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_check_bitbucket_values_yaml_silent_when_match_and_setting_is_false(
    tmp_path: pathlib.Path,
) -> None:
    """No WARN when values.yaml has `bitbucket:` but inject_bitbucket_metadata is False."""
    (tmp_path / "values.yaml").write_text("bitbucket:\n  foo: bar\n", encoding="utf-8")
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, False, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_check_bitbucket_values_yaml_silent_when_no_match(
    tmp_path: pathlib.Path,
) -> None:
    """No WARN when values.yaml has no `bitbucket:` key (regardless of setting)."""
    (tmp_path / "values.yaml").write_text(
        "replicaCount: 1\nimage:\n  repository: nginx\n",
        encoding="utf-8",
    )
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_check_bitbucket_values_yaml_silent_when_values_yaml_missing(
    tmp_path: pathlib.Path,
) -> None:
    """No WARN and no exception when values.yaml does not exist."""
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_check_bitbucket_values_yaml_silent_when_match_is_indented(
    tmp_path: pathlib.Path,
) -> None:
    """WARN is emitted when `bitbucket:` appears indented — regex matches any leading whitespace."""
    (tmp_path / "values.yaml").write_text(
        "  nested:\n    bitbucket:\n      foo: bar\n",
        encoding="utf-8",
    )
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_called_once_with(
        "meta.bitbucket_values_detected_without_opt_in",
        chart_dir=str(tmp_path),
        values_yaml=str(tmp_path / "values.yaml"),
    )


@pytest.mark.unit
def test_check_bitbucket_values_yaml_handles_oserror_silently(
    tmp_path: pathlib.Path,
    mocker: MockerFixture,
) -> None:
    """No WARN and no exception when read_text raises OSError (e.g. permission denied)."""
    (tmp_path / "values.yaml").write_text("bitbucket:\n  foo: bar\n", encoding="utf-8")
    mocker.patch("pathlib.Path.read_text", side_effect=OSError("permission denied"))
    mock_log = MagicMock()

    # Should not raise
    _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_check_bitbucket_values_yaml_regex_does_not_match_commented_line(
    tmp_path: pathlib.Path,
) -> None:
    """No WARN when `bitbucket:` appears only in comments (`# bitbucket:`)."""
    (tmp_path / "values.yaml").write_text(
        "# bitbucket:\n# comment\nreplicaCount: 1\n",
        encoding="utf-8",
    )
    mock_log = MagicMock()

    _check_bitbucket_values_yaml(tmp_path, None, mock_log)

    mock_log.warning.assert_not_called()


@pytest.mark.unit
def test_upgrade_action_run_calls_check_bitbucket_values_yaml_after_chart_resolve(
    mocker: MockerFixture,
) -> None:
    """UpgradeAction.run calls _check_bitbucket_values_yaml exactly once with correct args."""
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()  # inject_bitbucket_metadata defaults to None
    action = UpgradeAction(settings)

    mock_check = mocker.patch(
        "aws_eks_helm_deploy.actions.upgrade._check_bitbucket_values_yaml",
    )

    action.run(mock_pipe)

    resolved = _resolved_chart()
    mock_check.assert_called_once_with(
        resolved.source_path,
        settings.inject_bitbucket_metadata,
        mocker.ANY,
    )
    _ = mocks


# ---------------------------------------------------------------------------
# META-02 tri-state inject_bitbucket_metadata tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upgrade_action_does_not_inject_bitbucket_args_when_metadata_is_none(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """inject_bitbucket_metadata=None (default) -> no bitbucket.* entries in set_args."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "42")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings()  # inject_bitbucket_metadata defaults to None
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    set_args: list[str] = call_kwargs["set_args"]
    assert not any("bitbucket" in arg for arg in set_args)


@pytest.mark.unit
def test_upgrade_action_does_not_inject_bitbucket_args_when_metadata_is_false(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """inject_bitbucket_metadata=False -> no bitbucket.* entries in set_args."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "42")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=False)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    set_args: list[str] = call_kwargs["set_args"]
    assert not any("bitbucket" in arg for arg in set_args)


@pytest.mark.unit
def test_upgrade_action_injects_bitbucket_args_when_metadata_is_true(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """inject_bitbucket_metadata=True -> bitbucket.* entries appear in set_json_args."""
    monkeypatch.setenv("BITBUCKET_BUILD_NUMBER", "99")
    monkeypatch.setenv("BITBUCKET_REPO_SLUG", "my-repo")
    monkeypatch.setenv("BITBUCKET_COMMIT", "abc123")
    monkeypatch.setenv("BITBUCKET_TAG", "v1.0")
    monkeypatch.setenv("BITBUCKET_STEP_TRIGGERER_UUID", "{uuid-1234}")
    mocks = _patch_all_happy(mocker)
    mock_pipe = mocker.MagicMock()
    settings = _make_settings(inject_bitbucket_metadata=True)
    action = UpgradeAction(settings)

    action.run(mock_pipe)

    call_kwargs = mocks["helm_client_cls"].return_value.upgrade_install.call_args.kwargs
    sja: list[str] = call_kwargs["set_json_args"]
    bb = [a for a in sja if "bitbucket." in a]
    assert len(bb) == 5
    assert 'bitbucket.bitbucket_build_number="99"' in bb


# ---------------------------------------------------------------------------
# BITBUCKET_VALUES_REGEX correctness tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_bitbucket_values_regex_matches_top_level_key() -> None:
    """BITBUCKET_VALUES_REGEX matches a top-level `bitbucket:` key."""
    assert BITBUCKET_VALUES_REGEX.search("bitbucket:\n  foo: bar\n") is not None


@pytest.mark.unit
def test_bitbucket_values_regex_matches_indented_key() -> None:
    """BITBUCKET_VALUES_REGEX matches an indented `bitbucket:` key."""
    assert BITBUCKET_VALUES_REGEX.search("  bitbucket:\n    foo: bar\n") is not None


@pytest.mark.unit
def test_bitbucket_values_regex_does_not_match_comment() -> None:
    """BITBUCKET_VALUES_REGEX does NOT match `# bitbucket:` (comment line)."""
    assert BITBUCKET_VALUES_REGEX.search("# bitbucket:\n") is None


@pytest.mark.unit
def test_bitbucket_values_regex_does_not_match_partial_key() -> None:
    """BITBUCKET_VALUES_REGEX does NOT match `not-bitbucket:` (partial key)."""
    assert BITBUCKET_VALUES_REGEX.search("not-bitbucket:\n  foo: bar\n") is None


@pytest.mark.unit
def test_upgrade_action_generates_token_after_chart_resolve_and_before_kubeconfig(
    mocker: MockerFixture,
) -> None:
    """The EKS token is generated after chart resolve and right before the kubeconfig write."""
    mocks = _patch_all_happy(mocker)
    calls: list[str] = []

    @contextmanager
    def _recording_resolve() -> Any:
        calls.append("resolve_enter")
        yield _resolved_chart()

    @contextmanager
    def _recording_kubeconfig(*_args: Any, **_kwargs: Any) -> Any:
        calls.append("write_kubeconfig")
        yield pathlib.Path("/tmp/test-kubeconfig.yaml")

    def _recording_token(*_args: Any, **_kwargs: Any) -> str:
        calls.append("generate_eks_token")
        return "k8s-aws-v1.test-token"

    mocks["select_chart_source"].return_value = MagicMock(
        spec=ChartSource, resolve=_recording_resolve
    )
    mocks["generate_eks_token"].side_effect = _recording_token
    mocks["write_kubeconfig"].side_effect = _recording_kubeconfig

    UpgradeAction(_make_settings()).run(mocker.MagicMock())

    assert calls == ["resolve_enter", "generate_eks_token", "write_kubeconfig"]


@pytest.mark.unit
def test_upgrade_action_skips_token_when_chart_resolution_fails(mocker: MockerFixture) -> None:
    """A chart failure happens before any token is generated."""
    mocks = _patch_all_happy(mocker)

    @contextmanager
    def _raising_resolve() -> Any:
        raise ChartResolutionError("chart not found")
        yield  # pragma: no cover

    mocks["select_chart_source"].return_value = MagicMock(
        spec=ChartSource, resolve=_raising_resolve
    )

    with pytest.raises(ChartResolutionError):
        UpgradeAction(_make_settings()).run(mocker.MagicMock())

    mocks["generate_eks_token"].assert_not_called()
