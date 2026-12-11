"""OciChart — OCI-registry chart source with optional cosign keyless verification.

With CHART_VERIFY=true the chart is pulled first. cosign then verifies the exact digest
helm reported for that pull (``<registry>/<repo>/<chart>@sha256:<hex>``), so the checked
signature is tied to the artifact that gets installed. Verification failure, a missing or
malformed digest, or a cosign launch failure raises ChartResolutionError (exit 4); the
tempdir is removed and nothing is installed.

cosign is a separate binary, so its subprocess call lives in this module (the only scoped
exception to "only helm/client.py shells out"). helm and cosign share one isolated
environment and one docker-style credential file.

Security:
  - registry_password is SecretStr | None, unwrapped once in ``_run_helm_registry_login``.
    ``HelmClient.registry_login`` passes it via ``--password-stdin``, never via argv.

Isolated environment (credentials and AWS_* variables are removed; everything else points
into the tempdir):
  - DOCKER_CONFIG = <tmp>/docker-config (read by cosign)
  - HELM_REGISTRY_CONFIG = <tmp>/docker-config/config.json (written by ``helm registry
    login``, same docker-style file)
  - HELM_REPOSITORY_CONFIG = <tmp>/repositories.yaml
  - HELM_REPOSITORY_CACHE = <tmp>/cache
"""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess  # CONTEXT D5 scoped exception; for cosign only.
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

from pydantic import SecretStr

from aws_eks_helm_deploy.chart.base import ResolvedChart
from aws_eks_helm_deploy.chart.local import _parse_chart_yaml
from aws_eks_helm_deploy.errors import ChartResolutionError
from aws_eks_helm_deploy.helm.client import HelmClient, _truncate_stderr
from aws_eks_helm_deploy.subprocess_env import scrubbed_environ

__all__: list[str] = ["OciChart"]

# helm v4 prints ``Digest: sha256:<64 hex>`` on its own line after ``helm pull oci://...``.
_DIGEST_LINE = re.compile(r"^Digest: (sha256:[0-9a-f]{64})\s*$", re.MULTILINE)


class OciChart:
    """OCI-registry chart source with optional Cosign keyless verification.

    Constructor stores args (no I/O). resolve() runs the full lifecycle
    inside the context-manager scope.

    Args:
        reference: Already-stripped OCI reference without the ``oci://`` prefix
            (e.g. ``"127.0.0.1:5555/charts/redis"`` or ``"ghcr.io/org/chart"``).
        version: Chart version pin, or ``None`` to pull the latest.
        registry_username: Registry username for authenticated registries, or ``None``
            for public registries.
        registry_password: Registry password as ``SecretStr`` (Plan 04-02 type) for
            authenticated registries, or ``None``. The single ``.get_secret_value()``
            unwrap site is in ``_run_helm_registry_login`` (R13).
        verify: When ``True``, pull the chart, then run ``cosign verify`` against the
            pulled digest before yielding it.
        verify_identity: ``--certificate-identity`` value; required when ``verify=True``.
        verify_oidc_issuer: ``--certificate-oidc-issuer`` value; required when
            ``verify=True``.
    """

    def __init__(
        self,
        reference: str,
        version: str | None = None,
        registry_username: str | None = None,
        registry_password: SecretStr | None = None,  # R13 — SecretStr from Plan 04-02
        verify: bool = False,
        verify_identity: str | None = None,  # CHART_VERIFY_CERTIFICATE_IDENTITY
        verify_oidc_issuer: str | None = None,  # CHART_VERIFY_CERTIFICATE_OIDC_ISSUER
    ) -> None:
        self._reference = reference
        self._version = version
        self._registry_username = registry_username
        self._registry_password = registry_password
        self._verify = verify
        self._verify_identity = verify_identity
        self._verify_oidc_issuer = verify_oidc_issuer

    @contextmanager
    def resolve(self) -> Iterator[ResolvedChart]:
        """Yield a ResolvedChart with source_path inside a tempdir.

        Lifecycle:
          1. Create a tempdir and the isolated environment (see module docstring).
          2. If credentials are set, run ``helm registry login`` (``--password-stdin``).
          3. ``helm pull oci://<ref>`` into the tempdir and capture the pulled digest.
          4. If verify=True, run ``cosign verify <ref>@<digest>`` with the same environment.
          5. Locate the single unpacked chart directory, parse Chart.yaml and yield it.
             The install uses this directory; the chart is not fetched again.
          6. Always remove the tempdir.

        Raises:
            ChartResolutionError: If login, pull, digest parsing, cosign verification
                or subdir discovery fails.
        """
        tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="aws-eks-helm-deploy-chart-"))
        try:
            unpack_dir = tmpdir / "unpacked"
            unpack_dir.mkdir(exist_ok=True)

            docker_config_dir = tmpdir / "docker-config"
            docker_config_dir.mkdir(exist_ok=True)

            env: dict[str, str] = scrubbed_environ()
            env["HELM_REGISTRY_CONFIG"] = str(docker_config_dir / "config.json")
            env["DOCKER_CONFIG"] = str(docker_config_dir)
            env["HELM_REPOSITORY_CONFIG"] = str(tmpdir / "repositories.yaml")
            env["HELM_REPOSITORY_CACHE"] = str(tmpdir / "cache")

            # OCI ops don't need a kubeconfig; the constructor requires a Path.
            helm_client = HelmClient(kubeconfig_path=tmpdir / "unused-kubeconfig.yaml")

            if self._registry_username is not None and self._registry_password is not None:
                self._run_helm_registry_login(helm_client, env)

            pull_stdout = helm_client.pull_oci(
                reference=self._reference,
                destination=tmpdir,
                untar_dir=unpack_dir,
                version=self._version,
                env=env,
            )

            if self._verify:
                self._run_cosign_verify(self._parse_pulled_digest(pull_stdout), env)

            # Single-subdir discovery (chart name comes from Chart.yaml, not the OCI ref)
            candidates = [p for p in unpack_dir.iterdir() if p.is_dir()]
            if len(candidates) != 1:
                raise ChartResolutionError(
                    f"expected exactly one unpacked chart dir in {unpack_dir}, "
                    f"found {len(candidates)}"
                )
            chart_dir = candidates[0]

            # Parse Chart.yaml for name + version
            data = _parse_chart_yaml(chart_dir)
            yield ResolvedChart(
                name=str(data.get("name", chart_dir.name)),
                version=str(data.get("version", "")),
                source_path=chart_dir,
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def _run_helm_registry_login(
        self,
        helm_client: HelmClient,
        env: dict[str, str],
    ) -> None:
        """Invoke helm registry login — single SecretStr unwrap site.

        The registry host is derived from the first path component of the reference
        (e.g. ``"ghcr.io"`` from ``"ghcr.io/org/chart"``).
        """
        assert self._registry_username is not None  # guarded by caller
        assert self._registry_password is not None  # guarded by caller
        registry_host = self._reference.split("/", 1)[0]
        helm_client.registry_login(
            registry_host=registry_host,
            username=self._registry_username,
            password=self._registry_password.get_secret_value(),
            env=env,
        )

    @staticmethod
    def _parse_pulled_digest(pull_stdout: str) -> str:
        """Return the ``sha256:<hex>`` digest from ``helm pull`` stdout.

        Raises:
            ChartResolutionError: No well-formed ``Digest:`` line, or conflicting digests.
        """
        digests: set[str] = set(_DIGEST_LINE.findall(pull_stdout))
        if len(digests) != 1:
            raise ChartResolutionError(
                "cannot verify chart: helm pull did not report exactly one valid "
                f"'Digest: sha256:<hex>' line (found {len(digests)})"
            )
        return digests.pop()

    def _run_cosign_verify(self, digest: str, env: dict[str, str]) -> None:
        """Run ``cosign verify <ref>@<digest>`` with the isolated environment.

        Raises:
            ChartResolutionError: identity or issuer missing, cosign exited non-zero,
                timed out, or could not be started.
        """
        if not self._verify_identity or not self._verify_oidc_issuer:
            raise ChartResolutionError(
                "cosign verify requires both a certificate identity and an OIDC issuer"
            )
        target = f"{self._reference}@{digest}"
        argv: list[str] = [
            "cosign",
            "verify",
            "--certificate-identity",
            self._verify_identity,
            "--certificate-oidc-issuer",
            self._verify_oidc_issuer,
            target,
        ]
        try:
            subprocess.run(  # noqa: S603 — scoped exception: cosign is not a helm command
                argv,
                capture_output=True,
                text=True,
                check=True,
                env=scrubbed_environ(env),
                timeout=120,
            )
        except subprocess.CalledProcessError as exc:
            raise ChartResolutionError(
                f"cosign verify failed for {target}: "
                f"{_truncate_stderr(exc.stderr if exc.stderr else '')}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ChartResolutionError(
                f"cosign verify for {target} timed out after {exc.timeout}s"
            ) from exc
        except OSError as exc:
            raise ChartResolutionError(f"cannot run cosign for {target}: {exc}") from exc
