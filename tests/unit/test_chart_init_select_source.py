"""Unit tests for select_chart_source factory in chart/__init__.py.

Requirements traceability:
    CHART-02: RepoChart branch (skip-marked; ships in Plan 04-06)
    CHART-03: OciChart branch (skip-marked; ships in Plan 04-07)
    CHART-01: LocalChart branch fully operational in this plan
"""

from __future__ import annotations

import pytest

from aws_eks_helm_deploy.chart import LocalChart, select_chart_source
from aws_eks_helm_deploy.errors import ConfigurationError
from aws_eks_helm_deploy.settings import Settings


def _make_settings(**overrides: object) -> Settings:
    """Build a minimal Settings with required fields."""
    defaults: dict[str, object] = dict(
        aws_access_key_id="AKIAIOSFODNN7EXAMPLE",
        aws_secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        aws_region="eu-central-1",
    )
    return Settings(**(defaults | overrides))


# ---------------------------------------------------------------------------
# LocalChart (fully operational in Plan 04-05)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_select_chart_source_returns_local_chart_for_bare_path() -> None:
    """select_chart_source returns LocalChart for a plain path (no scheme prefix)."""
    s = _make_settings(chart="/tmp/charts/foo")

    source = select_chart_source(s)

    assert isinstance(source, LocalChart)


@pytest.mark.unit
def test_select_chart_source_chart_none_raises_config_error() -> None:
    """select_chart_source raises ConfigurationError when settings.chart is None."""
    s = _make_settings()  # no CHART

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "CHART is required" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


# ---------------------------------------------------------------------------
# repo:// validation (the routing logic exists; RepoChart ships in Plan 04-06)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_select_chart_source_repo_without_repo_url_raises_config_error() -> None:
    """select_chart_source raises ConfigurationError for repo:// without REPO_URL."""
    s = _make_settings(chart="repo://stable/postgres")  # no REPO_URL

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "requires REPO_URL" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


@pytest.mark.unit
def test_select_chart_source_repo_malformed_raises_config_error() -> None:
    """select_chart_source raises ConfigurationError for malformed repo:// spec."""
    s = _make_settings(chart="repo://", repo_url="https://charts.example.com")

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "repo://<repo-name>/<chart>" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


# ---------------------------------------------------------------------------
# Future branches — skip until the implementing plan lands
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_select_chart_source_routes_repo_prefix_to_repo_chart() -> None:
    """select_chart_source returns RepoChart for repo:// prefix (Plan 04-06)."""
    from aws_eks_helm_deploy.chart.repo import RepoChart

    s = _make_settings(
        chart="repo://bitnami/redis",
        repo_url="https://charts.bitnami.com/bitnami",
        chart_version="18.5.0",
    )
    source = select_chart_source(s)
    assert isinstance(source, RepoChart)
    assert source._name == "bitnami"
    assert source._chart == "redis"
    assert source._version == "18.5.0"


@pytest.mark.unit
def test_select_chart_source_routes_oci_prefix_to_oci_chart() -> None:
    """select_chart_source returns OciChart for oci:// prefix (Plan 04-07)."""
    from pydantic import SecretStr

    from aws_eks_helm_deploy.chart.oci import OciChart

    s = _make_settings(
        chart="oci://127.0.0.1:5555/charts/redis",
        chart_version="0.1.0",
        registry_username="alice",
        registry_password="hunter2",
        chart_verify=True,
        chart_verify_certificate_identity="alice@example.com",
        chart_verify_certificate_oidc_issuer="https://accounts.example.com",
    )
    source = select_chart_source(s)
    assert isinstance(source, OciChart)
    assert source._reference == "127.0.0.1:5555/charts/redis"
    assert source._version == "0.1.0"
    assert source._verify is True
    assert isinstance(source._registry_password, SecretStr)
    assert source._registry_password.get_secret_value() == "hunter2"
    assert source._verify_identity == "alice@example.com"
    assert source._verify_oidc_issuer == "https://accounts.example.com"


# ---------------------------------------------------------------------------
# repo:// alias, chart name and REPO_URL validation
# ---------------------------------------------------------------------------

_GOOD_URL = "https://charts.example.com/stable"


@pytest.mark.unit
@pytest.mark.parametrize("alias", ["bit nami", "-bitnami", ".hidden", "bit;nami", "b$ami", "ü"])
def test_select_chart_source_repo_invalid_alias_raises_config_error(alias: str) -> None:
    """A repo alias outside letters, digits, '.', '_' and '-' is rejected."""
    s = _make_settings(chart=f"repo://{alias}/redis", repo_url=_GOOD_URL)

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "repository alias" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


@pytest.mark.unit
@pytest.mark.parametrize("chart_name", ["a/b", "..", "-redis", "re dis", "redis;rm", "../x"])
def test_select_chart_source_repo_invalid_chart_name_raises_config_error(chart_name: str) -> None:
    """A chart name outside letters, digits, '.', '_' and '-' is rejected."""
    s = _make_settings(chart=f"repo://bitnami/{chart_name}", repo_url=_GOOD_URL)

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "chart name" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    ("alias", "chart_name"),
    [("my_repo.v2", "Redis-HA"), ("1repo", "chart_1.x"), ("a", "b")],
)
def test_select_chart_source_repo_accepts_conservative_names(alias: str, chart_name: str) -> None:
    """Names made of letters, digits, '.', '_' and '-' are accepted."""
    s = _make_settings(chart=f"repo://{alias}/{chart_name}", repo_url=_GOOD_URL)

    source = select_chart_source(s)

    assert source._name == alias  # type: ignore[attr-defined]
    assert source._chart == chart_name  # type: ignore[attr-defined]


@pytest.mark.unit
@pytest.mark.parametrize(
    "url", ["ftp://charts.example.com", "file:///tmp/repo", "charts.example.com"]
)
def test_select_chart_source_repo_url_bad_scheme_raises_config_error(url: str) -> None:
    """REPO_URL must use https or http."""
    s = _make_settings(chart="repo://bitnami/redis", repo_url=url)

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "https or http" in str(exc_info.value)
    assert exc_info.value.exit_code == 1


@pytest.mark.unit
def test_select_chart_source_repo_url_oci_points_to_chart_oci() -> None:
    """REPO_URL=oci://... is rejected with a hint to use CHART=oci://."""
    s = _make_settings(chart="repo://bitnami/redis", repo_url="oci://ghcr.io/org/charts")

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "CHART=oci://" in str(exc_info.value)


@pytest.mark.unit
@pytest.mark.parametrize("url", ["https://", "https:///path", "https://user:s3cret@/path"])
def test_select_chart_source_repo_url_missing_host_raises_config_error(url: str) -> None:
    """REPO_URL without a host is rejected and its message carries no userinfo."""
    s = _make_settings(chart="repo://bitnami/redis", repo_url=url)

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "must include a host" in str(exc_info.value)
    assert "s3cret" not in str(exc_info.value)


@pytest.mark.unit
def test_select_chart_source_repo_url_unparseable_does_not_echo_value() -> None:
    """A URL urllib cannot parse gives a fixed message that does not echo the value."""
    s = _make_settings(chart="repo://bitnami/redis", repo_url="https://user:s3cret@[::1/x")

    with pytest.raises(ConfigurationError) as exc_info:
        select_chart_source(s)

    assert "not a valid URL" in str(exc_info.value)
    assert "s3cret" not in str(exc_info.value)


@pytest.mark.unit
def test_select_chart_source_repo_url_with_userinfo_is_accepted() -> None:
    """REPO_URL userinfo is accepted (private repos); it is only kept out of messages."""
    s = _make_settings(chart="repo://bitnami/redis", repo_url="https://u:p@charts.example.com/x")

    source = select_chart_source(s)

    assert source._repo_url == "https://u:p@charts.example.com/x"  # type: ignore[attr-defined]
