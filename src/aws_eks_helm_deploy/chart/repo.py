"""RepoChart — Helm repository chart source.

Usage: consumer sets CHART=repo://<name>/<chart> + REPO_URL +
    optional CHART_VERSION; this module runs `helm repo add` + `helm repo update` +
    `helm pull <name>/<chart>` into a tempdir and yields a ResolvedChart whose
    source_path points at the unpacked chart directory.

Architecture:
  - All subprocess.run calls go through HelmClient (HelmClient is the only subprocess entry point).
    This module constructs a HelmClient internally (with kubeconfig_path=None — none
    needed for repo ops) and calls helm_client.repo_add/repo_update/pull_repo.
    The HelmClient routes each through subprocess.run from helm/client.py only.
  - Tempdir lifecycle mirrors kube/kubeconfig.py: mkdtemp ->
    try/yield/finally(rmtree).
  - Env isolation: HELM_REPOSITORY_CONFIG + HELM_REPOSITORY_CACHE point at the
    tempdir so nothing leaks to ~/.config/helm/.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

from aws_eks_helm_deploy.chart.base import ResolvedChart
from aws_eks_helm_deploy.chart.local import _parse_chart_yaml
from aws_eks_helm_deploy.errors import ChartResolutionError, ConfigurationError
from aws_eks_helm_deploy.helm.client import HelmClient

__all__: list[str] = ["RepoChart", "redact_url"]

# Conservative allow-list for the repo alias and the chart name. Helm itself only rejects
# a "/" in the alias (helm repo add) and path separators or "."/".." in the chart name, so
# this is a subset of what Helm accepts. The leading letter or digit keeps a value from
# being parsed as a helm flag or a relative path.
_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def redact_url(url: str) -> str:
    """Return ``url`` without userinfo (``user:password@``) so it is safe to log or print.

    Uses ``urllib.parse`` only. A value that cannot be parsed as a URL is replaced by a
    fixed placeholder instead of being echoed.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparseable URL>"
    if "@" not in parts.netloc:
        return url
    return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()


def _validate_name(value: str, what: str) -> None:
    """Raise ConfigurationError unless ``value`` matches the conservative name pattern."""
    if _NAME_PATTERN.fullmatch(value) is None:
        raise ConfigurationError(
            f"CHART=repo:// {what} {value!r} is invalid: use letters, digits, '.', '_' and '-', "
            "starting with a letter or digit"
        )


def _validate_repo_url(repo_url: str) -> None:
    """Raise ConfigurationError unless ``repo_url`` is an http(s) URL with a host.

    Error messages never contain URL userinfo.
    """
    try:
        parts = urlsplit(repo_url)
        host = parts.hostname
    except ValueError:
        raise ConfigurationError("REPO_URL is not a valid URL") from None
    scheme = parts.scheme.lower()
    if scheme == "oci":
        raise ConfigurationError(
            "REPO_URL does not support oci:// URLs; use CHART=oci://<registry>/<chart> instead"
        )
    if scheme not in ("https", "http"):
        raise ConfigurationError(
            f"REPO_URL must use the https or http scheme (got {scheme or 'no scheme'!r})"
        )
    if not host:
        raise ConfigurationError(f"REPO_URL must include a host: {redact_url(repo_url)}")


class RepoChart:
    """Resolves a chart from a Helm HTTP/HTTPS repository.

    Constructor stores args only — no I/O. The actual helm subprocess calls happen
    inside resolve() under the context-manager scope.

    Args:
        name: Helm repository alias (e.g. ``"bitnami"``). Used in
            ``helm repo add <name> <url>`` and ``helm pull <name>/<chart>``.
        chart: Chart name within the repository (e.g. ``"redis"``).
        repo_url: HTTPS (or HTTP) URL of the helm repository index
            (e.g. ``"https://charts.bitnami.com/bitnami"``). Any userinfo is passed to
            helm but removed from every message this class raises.
        version: Chart version pin (e.g. ``"18.5.0"``), or ``None`` to pull
            the latest version available.
    """

    def __init__(
        self,
        name: str,
        chart: str,
        repo_url: str,
        version: str | None = None,
    ) -> None:
        _validate_name(name, "repository alias")
        _validate_name(chart, "chart name")
        _validate_repo_url(repo_url)
        self._name = name
        self._chart = chart
        self._repo_url = repo_url
        self._version = version

    def _scrub(self, message: str) -> str:
        """Replace the raw repo URL and its userinfo in ``message`` with the redacted form."""
        safe_url = redact_url(self._repo_url)
        scrubbed = message.replace(self._repo_url, safe_url)
        userinfo = urlsplit(self._repo_url).netloc.rpartition("@")[0]
        if userinfo:
            scrubbed = scrubbed.replace(userinfo, "***")
        return scrubbed

    @contextmanager
    def resolve(self) -> Iterator[ResolvedChart]:
        """Yield a ResolvedChart with source_path inside a tempdir.

        Lifecycle (mirrors kube/kubeconfig.py):
          1. Create a tempdir with prefix ``aws-eks-helm-deploy-chart-``.
          2. Set HELM_REPOSITORY_CONFIG + HELM_REPOSITORY_CACHE in a scoped env
             dict so helm writes repo config + cache only inside the tempdir.
          3. helm repo add <name> <repo_url>
          4. helm repo update <name>
          5. helm pull <name>/<chart> --destination <tmpdir>
                --untar --untar-dir <tmpdir>/unpacked [--version <version>]
          6. Discover the single unpacked subdirectory (chart name from
             Chart.yaml, NOT the tarball filename or repo ref path component).
          7. Parse Chart.yaml, build and yield ResolvedChart.
          8. finally: shutil.rmtree(tmpdir, ignore_errors=True) — fires on
             both normal exit AND exception.

        Raises:
            ConfigurationError: If the alias, chart name or REPO_URL is invalid
                (raised by the constructor, before any helm call).
            ChartResolutionError: If helm commands fail, or the unpacked
                directory contains anything other than exactly one chart dir.
        """
        tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="aws-eks-helm-deploy-chart-"))
        try:
            unpack_dir = tmpdir / "unpacked"
            unpack_dir.mkdir(exist_ok=True)

            # Isolated env — nothing leaks to ~/.config/helm/
            env: dict[str, str] = os.environ.copy()
            env["HELM_REPOSITORY_CONFIG"] = str(tmpdir / "repositories.yaml")
            env["HELM_REPOSITORY_CACHE"] = str(tmpdir / "cache")

            # HelmClient with a placeholder kubeconfig_path — repo ops don't need it,
            # but the constructor requires a Path argument).
            # The placeholder path is never created or read by repo_add/update/pull_repo.
            helm_client = HelmClient(kubeconfig_path=tmpdir / "unused-kubeconfig.yaml")

            try:
                # 1. helm repo add <name> <repo_url>
                helm_client.repo_add(self._name, self._repo_url, env)
                # 2. helm repo update <name>
                helm_client.repo_update(self._name, env)
                # 3. helm pull <name>/<chart> --destination <tmp> --untar --untar-dir <tmp/unpacked>
                repo_chart = f"{self._name}/{self._chart}"
                helm_client.pull_repo(repo_chart, tmpdir, unpack_dir, self._version, env)
            except ChartResolutionError as exc:
                # helm may echo the repository URL (including userinfo) in its stderr.
                # "from None" keeps the unscrubbed original out of the exception chain.
                raise ChartResolutionError(self._scrub(str(exc))) from None

            # 4. Single-subdir discovery — chart name from Chart.yaml,
            # NOT the tgz filename or repo ref path component.
            candidates = [p for p in unpack_dir.iterdir() if p.is_dir()]
            if len(candidates) != 1:
                raise ChartResolutionError(
                    f"expected exactly one unpacked chart dir in {unpack_dir}, "
                    f"found {len(candidates)}"
                )
            chart_dir = candidates[0]

            # 5. Parse Chart.yaml for name + version (reuses helper from chart/local.py).
            data = _parse_chart_yaml(chart_dir)
            yield ResolvedChart(
                name=str(data.get("name", chart_dir.name)),
                version=str(data.get("version", "")),
                source_path=chart_dir,
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
