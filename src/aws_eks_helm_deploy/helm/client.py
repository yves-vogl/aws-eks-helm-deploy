"""Typed HelmClient — the sole subprocess entry point for the aws-eks-helm-deploy pipe.

Behaviour:
    upgrade_install — invokes ``helm upgrade --install`` with exact argv contract
    diff            — invokes ``helm diff upgrade`` via the bundled helm-diff plugin
    rollback        — invokes ``helm rollback <release> <revision>``
    SAFE_UPGRADE=true adds ``--wait --rollback-on-failure --description
                      "pipe:safe-upgrade"`` to upgrade argv. helm does not record --wait
                      status in release history, so the description marks the revision.
                      The flag was named ``--atomic`` in helm 3.x; helm 4 renamed it to
                      ``--rollback-on-failure`` (helm v4.2.2 pkg/cmd/upgrade.go L290 - ``--atomic``
                      remains as a deprecated alias).
    Typed errors   — HelmExecutionError (exit=5) and HelmTimeoutError (exit=6)
    ``--history-max`` passthrough; None suppresses the flag
    ``--set-string`` for ALL injected key=value pairs (curly braces)
    repo_add / repo_update / pull_repo typed methods for RepoChart
    registry_login / pull_oci typed methods for OciChart
    Every stdout/stderr capture site routes through self._redactor

Architecture:
    This is the ONLY module in the codebase that imports ``subprocess`` for HELM
    commands. chart/oci.py imports subprocess for cosign (scoped exception — cosign is a
    separate binary, not a helm subcommand).
    The redactor defaults to redact_helm_output; tests inject a no-op via redactor= kwarg.
    Sync ``subprocess`` only (``Popen`` for the long-running helm process); stderr
    truncated to last 32 KB.
    ``_build_argv`` is a pure function, snapshot-tested via syrupy.

Notes:
    ``history_max=0`` means UNLIMITED; valid value, emits ``--history-max 0``.
    BITBUCKET_STEP_TRIGGERER_UUID contains curly braces; ``--set-string``
    forces string interpretation for ALL set_args entries.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re
import subprocess
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from aws_eks_helm_deploy.duration import parse_duration
from aws_eks_helm_deploy.errors import ChartResolutionError, HelmExecutionError, HelmTimeoutError
from aws_eks_helm_deploy.helm.redact import redact_helm_output
from aws_eks_helm_deploy.logging import get_logger
from aws_eks_helm_deploy.subprocess_env import scrubbed_environ

if TYPE_CHECKING:
    from aws_eks_helm_deploy.chart.base import ResolvedChart

_log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

STDERR_MAX_BYTES: Final[int] = 32 * 1024
"""Maximum stderr bytes surfaced in HelmExecutionError / HelmTimeoutError messages."""

OUTER_DEADLINE_FACTOR: Final[int] = 2
"""Multiplier applied to TIMEOUT for the pipe's own safety deadline on a helm run.

helm applies ``--timeout`` per operation (each wait, each hook, and the rollback performed
by ``--rollback-on-failure``), so a healthy run can take longer than TIMEOUT in total. The
outer deadline must therefore be longer than helm's own timeout, otherwise the pipe would
kill helm before helm can fail the release or roll back.
"""

OUTER_DEADLINE_GRACE_SECONDS: Final[int] = 60
"""Flat seconds added to ``OUTER_DEADLINE_FACTOR * TIMEOUT`` for the outer deadline."""

HELM_STOP_GRACE_SECONDS: Final[int] = 30
"""Seconds helm gets after SIGTERM to mark the release failed before it is SIGKILLed."""

HELM_DEADLINE_REGEX: Final[re.Pattern[str]] = re.compile(
    r"context deadline exceeded|timed out waiting for the condition", re.IGNORECASE
)
"""Stderr markers of helm's own ``--timeout`` expiring.

``context deadline exceeded`` comes from the Helm 4 status watcher (kstatus) wait;
``timed out waiting for the condition`` comes from the legacy poll-based wait.
"""

REVISION_REGEX: Final[re.Pattern[str]] = re.compile(r"^REVISION:\s*(\d+)", re.MULTILINE)
"""Parses ``REVISION: N`` from ``helm upgrade --install`` stdout."""

TRUNCATION_MARKER: Final[str] = "...[truncated]...\n"
"""Prepended to truncated stderr so consumers know the output is partial."""

SAFE_UPGRADE_DESCRIPTION: Final[str] = "pipe:safe-upgrade"
"""Marker substring stored in helm release history description when SAFE_UPGRADE=true.

The RollbackAction pre-flight check searches for this substring in HelmRevision.description
to detect revisions deployed with --wait --rollback-on-failure. helm does NOT
record --wait status in the history description by default, so the pipe explicitly sets it
via --description on upgrade.

The marker string is INTENTIONALLY preserved as ``"pipe:safe-upgrade"`` across the helm 3 →
helm 4 migration so RollbackAction can still recognise revisions deployed by
older pipe builds (helm 3.x with --atomic) — both are equally rollback-safe.
"""

__all__: list[str] = ["HelmClient", "HelmResult", "HelmRevision", "SAFE_UPGRADE_DESCRIPTION"]  # noqa: RUF022


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _truncate_stderr(s: str) -> str:
    """Truncate stderr to the last 32 KB if it exceeds STDERR_MAX_BYTES.

    The byte-length is checked conservatively (UTF-8 encoded), but the slicing
    uses character positions (helm stderr is ASCII-dominant; char ≈ byte).
    The TRUNCATION_MARKER is prepended so consumers see that content was dropped.

    Args:
        s: Raw stderr string from subprocess.run.

    Returns:
        Original string if ≤ 32 KB; otherwise TRUNCATION_MARKER + last 32 KB.
    """
    if len(s.encode("utf-8")) > STDERR_MAX_BYTES:
        return TRUNCATION_MARKER + s[-STDERR_MAX_BYTES:]
    return s


# ---------------------------------------------------------------------------
# Public value objects
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class HelmResult:
    """Immutable result of a successful ``helm upgrade --install`` invocation.

    Attributes:
        stdout: Full stdout captured from the helm subprocess.
        stderr: Post-truncation stderr (≤ 32 KB + TRUNCATION_MARKER if truncated).
        returncode: Always 0 on success (non-zero raises HelmExecutionError).
        revision: Helm release revision parsed from stdout via REVISION_REGEX,
            or None if the ``REVISION:`` line is absent.
    """

    stdout: str
    stderr: str
    returncode: int
    revision: int | None


@dataclasses.dataclass(frozen=True)
class HelmRevision:
    """Immutable helm release revision record from ``helm history -o json``.

    Attributes:
        revision: Revision number (monotonically increasing integer).
        status:  Release status string, e.g. ``"deployed"``, ``"superseded"``.
        chart:   Chart name + version string, e.g. ``"minimal-0.1.0"``.
        description: Human-readable description, e.g. ``"Install complete"``.
    """

    revision: int
    status: str
    chart: str
    description: str


# ---------------------------------------------------------------------------
# HelmClient
# ---------------------------------------------------------------------------


class HelmClient:
    """Typed wrapper around the ``helm`` CLI binary.

    This class is the ONLY module in the codebase that calls ``subprocess.run``
    (layering rule). All other modules must call helm indirectly via
    this class.

    Args:
        kubeconfig_path: Absolute path to a kubeconfig file. The file must
            exist and be accessible when ``upgrade_install`` or ``history``
            is called. No validation is performed in the constructor.
        redactor: Callable that scrubs Secret payloads from captured
            stdout/stderr; defaults to ``redact_helm_output``. Inject a no-op
            (``lambda s: s``) in tests that need raw output.
    """

    def __init__(
        self,
        kubeconfig_path: pathlib.Path,
        *,
        redactor: Callable[[str], str] = redact_helm_output,
    ) -> None:
        self._kubeconfig_path = kubeconfig_path
        self._redactor = redactor

    def _run_helm(
        self, argv: list[str], timeout_seconds: int, subcommand: str
    ) -> subprocess.CompletedProcess[str]:
        """Run a helm argv and map launch failures and the outer deadline to typed errors.

        helm is started with ``Popen`` so that, when the outer deadline
        (``OUTER_DEADLINE_FACTOR * timeout_seconds + OUTER_DEADLINE_GRACE_SECONDS``)
        expires, helm is sent SIGTERM first and can fail or roll back the release. Only if
        it ignores SIGTERM for ``HELM_STOP_GRACE_SECONDS`` is it killed. The same stop
        sequence runs when the pipe itself is interrupted (SIGTERM, Ctrl-C).

        Raises:
            HelmTimeoutError: the outer deadline expired.
            HelmExecutionError: the process could not be started (``OSError``,
                e.g. the helm binary is missing or not executable).
        """
        deadline = timeout_seconds * OUTER_DEADLINE_FACTOR + OUTER_DEADLINE_GRACE_SECONDS
        try:
            proc = subprocess.Popen(  # noqa: S603
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=scrubbed_environ(),
            )
        except OSError as exc:
            raise HelmExecutionError(f"failed to start helm {subcommand}: {exc}") from exc
        try:
            stdout, stderr = proc.communicate(timeout=deadline)
        except subprocess.TimeoutExpired as exc:
            tail = self._redactor(self._stop_helm(proc))[-1024:]
            msg = f"helm {subcommand} timed out after {deadline}s"
            if tail:
                msg += f"; last stderr: {tail}"
            raise HelmTimeoutError(msg) from exc
        except BaseException:
            _log.warning("helm.stop_requested", subcommand=subcommand)
            self._stop_helm(proc)
            raise
        return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)

    @staticmethod
    def _stop_helm(proc: subprocess.Popen[str]) -> str:
        """SIGTERM helm, wait ``HELM_STOP_GRACE_SECONDS``, then SIGKILL; return its stderr."""
        proc.terminate()
        try:
            _, stderr = proc.communicate(timeout=HELM_STOP_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr = proc.communicate()
        return stderr or ""

    def _raise_on_failure(self, subcommand: str, result: subprocess.CompletedProcess[str]) -> None:
        """Raise a typed error for a non-zero helm exit; do nothing on exit 0.

        A stderr that matches ``HELM_DEADLINE_REGEX`` means helm's own ``--timeout``
        expired and maps to ``HelmTimeoutError`` (exit 6); anything else is a
        ``HelmExecutionError`` (exit 5).
        """
        if result.returncode == 0:
            return
        truncated_stderr = _truncate_stderr(self._redactor(result.stderr))
        if HELM_DEADLINE_REGEX.search(result.stderr):
            raise HelmTimeoutError(
                f"helm {subcommand} timed out (helm returned {result.returncode})"
                f" — last stderr: {truncated_stderr}"
            )
        raise HelmExecutionError(
            f"helm {subcommand} returned {result.returncode} — last stderr: {truncated_stderr}"
        )

    def _build_argv(
        self,
        release: str,
        chart_path: pathlib.Path,
        namespace: str,
        values_files: list[str],
        set_args: list[str],
        history_max: int | None,
        timeout: str,
        *,
        safe_upgrade: bool = False,
        set_json_args: list[str] | None = None,
        wait: bool = False,
        create_namespace: bool = False,
    ) -> list[str]:
        """Build the ``helm upgrade --install`` argv list (pure function — no I/O).

        The first 11 elements are always stable:
            ``["helm", "upgrade", release, str(chart_path), "--install",
               "--namespace", namespace, "--kubeconfig", str(self._kubeconfig_path),
               "--timeout", timeout]``

        Args:
            release: Helm release name.
            chart_path: Absolute path to the local chart directory.
            namespace: Kubernetes namespace.
            values_files: List of values file paths; each produces
                ``["--values", path]`` in order (last-wins semantics).
            set_args: List of ``"key=value"`` strings; each produces
                ``["--set-string", "key=value"]``. ``--set-string`` skips
                helm's type coercion (so ``"42"`` stays a string), but it
                does NOT escape ``{}`` — helm parses ``{...}`` as YAML
                flow-set notation regardless. Use ``set_json_args`` for
                values that contain literal curly braces.
            history_max: When ``None``, ``--history-max`` is omitted (helm
                uses its own default of 10). When 0 or any non-negative int,
                ``--history-max <N>`` is appended (0 means unlimited).
            timeout: Go-duration string passed verbatim to helm
                (e.g. ``"600s"`` or ``"10m"``).
            safe_upgrade: When ``True``, appends ``["--wait", "--rollback-on-failure",
                "--description", SAFE_UPGRADE_DESCRIPTION]`` after the
                ``--history-max`` block. The
                ``SAFE_UPGRADE_DESCRIPTION`` marker enables the
                ``RollbackAction`` pre-flight check to detect safe-upgraded
                revisions.
                ``--rollback-on-failure`` is helm v4's canonical flag (per
                helm v4.2.2 pkg/cmd/upgrade.go L290); ``--atomic`` from helm 3.x
                remains as a deprecated alias but emits a stderr warning.
            set_json_args: List of ``key=<json-encoded-value>`` strings; each
                produces ``["--set-json", "key=value"]``. Required for
                values containing literal ``{`` / ``}`` (helm's set parser
                interprets braces as flow-set notation under both
                ``--set`` and ``--set-string``; only ``--set-json`` treats
                the value as a JSON literal). Used for the BITBUCKET_*
                metadata, where
                ``BITBUCKET_STEP_TRIGGERER_UUID`` carries curly braces.

            wait: When ``True``, appends ``--wait``. Not emitted a second time
                when ``safe_upgrade`` already adds it.
            create_namespace: When ``True``, appends ``--create-namespace``.

        Returns:
            Complete argv list suitable for ``subprocess.run``.
        """
        argv: list[str] = [
            "helm",
            "upgrade",
            release,
            str(chart_path),
            "--install",
            "--namespace",
            namespace,
            "--kubeconfig",
            str(self._kubeconfig_path),
            "--timeout",
            timeout,
        ]
        for vf in values_files:
            argv.extend(["--values", vf])
        for sa in set_args:
            argv.extend(["--set-string", sa])
        if set_json_args:
            for sj in set_json_args:
                argv.extend(["--set-json", sj])
        if history_max is not None:
            argv.extend(["--history-max", str(history_max)])
        if create_namespace:
            argv.append("--create-namespace")
        if wait and not safe_upgrade:
            argv.append("--wait")
        if safe_upgrade:
            # --wait + --rollback-on-failure + --description marker for
            # rollback safety. Helm v4.2.2 renamed --atomic to --rollback-on-failure
            # (pkg/cmd/upgrade.go L290-292: --atomic kept as deprecated alias that emits a
            # stderr WARNING). Using the canonical name avoids the deprecation noise on every
            # safe upgrade. NOTE: this argv requires helm >= 4.0.0; downgrading the bundled
            # binary to helm 3.x will break safe-upgrade because helm 3 does not know
            # --rollback-on-failure. The migration is locked in by Dockerfile HELM_VERSION=4.2.2.
            argv.extend(
                ["--wait", "--rollback-on-failure", "--description", SAFE_UPGRADE_DESCRIPTION]
            )
        return argv

    def upgrade_install(
        self,
        release: str,
        chart: ResolvedChart,
        namespace: str,
        values_files: list[str],
        set_args: list[str],
        history_max: int | None,
        timeout: str,
        *,
        safe_upgrade: bool = False,
        set_json_args: list[str] | None = None,
        wait: bool = False,
        create_namespace: bool = False,
    ) -> HelmResult:
        """Run ``helm upgrade --install`` and return a typed result.

        Constructs the argv via ``_build_argv``, runs it via ``_run_helm``, and maps exit
        codes to typed errors from the PipeError hierarchy:

        - ``returncode != 0``  → ``HelmExecutionError`` (exit_code=5)
        - helm's own or the outer deadline → ``HelmTimeoutError`` (exit_code=6)

        Stderr is truncated to the last 32 KB on BOTH success and failure
        paths (defense against memory blow-up on chatty helm
        error chains).

        Args:
            release: Helm release name.
            chart: Resolved local chart descriptor. The ``source_path``
                attribute is extracted and passed to ``_build_argv``.
                (Tests substitute a duck-typed ``SimpleNamespace``.)
            namespace: Kubernetes namespace.
            values_files: List of values file paths.
            set_args: List of ``"key=value"`` strings for ``--set-string``.
            history_max: ``None`` to omit ``--history-max``; 0 or N≥1 to pass it.
            timeout: Go-duration string, e.g. ``"600s"`` or ``"10m"``.
            safe_upgrade: When ``True``, forwards to ``_build_argv`` to append
                ``--wait --rollback-on-failure --description "pipe:safe-upgrade"``.
                Default ``False`` preserves backward compatibility.
            wait: Forwarded to ``_build_argv`` (``--wait``).
            create_namespace: Forwarded to ``_build_argv`` (``--create-namespace``).

        Returns:
            ``HelmResult`` with stdout, truncated stderr, returncode=0, and
            the parsed revision number (or None if absent from stdout).

        Raises:
            HelmExecutionError: helm exited with a non-zero return code.
            HelmTimeoutError: helm's own or the outer deadline expired.
            HelmExecutionError: helm could not be started (``OSError``).
        """
        argv = self._build_argv(
            release,
            chart.source_path,
            namespace,
            values_files,
            set_args,
            history_max,
            timeout,
            safe_upgrade=safe_upgrade,
            set_json_args=set_json_args,
            wait=wait,
            create_namespace=create_namespace,
        )
        timeout_seconds = parse_duration(timeout)
        result = self._run_helm(argv, timeout_seconds, "upgrade")

        self._raise_on_failure("upgrade", result)
        truncated_stderr = _truncate_stderr(self._redactor(result.stderr))

        rev_match = REVISION_REGEX.search(result.stdout)
        revision = int(rev_match.group(1)) if rev_match else None
        return HelmResult(
            stdout=self._redactor(result.stdout),
            stderr=truncated_stderr,
            returncode=0,
            revision=revision,
        )

    def history(self, release: str, namespace: str, timeout: str) -> list[HelmRevision]:
        """Fetch the release history from helm and return typed revision records.

        Runs ``helm history <release> -n <namespace> -o json --kubeconfig <path>``
        and parses the JSON output.

        JSON shape per ``helm history -o json``:
        ``[{"revision": 1, "updated": "...", "status": "...",
            "chart": "...", "app_version": "...", "description": "..."}]``

        Args:
            release: Helm release name.
            namespace: Kubernetes namespace.
            timeout: Go-duration string parsed by ``parse_duration``.

        Returns:
            List of ``HelmRevision`` records ordered by revision (ascending,
            as returned by helm). Returns an empty list if the release has no
            history (``stdout == "[]"``).

        Raises:
            HelmExecutionError: helm exited with a non-zero return code
                (e.g. release not found) or could not be started.
            HelmTimeoutError: helm did not finish within ``timeout``.
        """
        argv = [
            "helm",
            "history",
            release,
            "-n",
            namespace,
            "-o",
            "json",
            "--kubeconfig",
            str(self._kubeconfig_path),
        ]
        result = self._run_helm(argv, parse_duration(timeout), "history")
        self._raise_on_failure("history", result)
        entries: list[dict[str, int | str]] = json.loads(self._redactor(result.stdout))
        return [
            HelmRevision(
                revision=int(entry["revision"]),
                status=str(entry["status"]),
                chart=str(entry["chart"]),
                description=str(entry["description"]),
            )
            for entry in entries
        ]

    def diff(
        self,
        release: str,
        chart: ResolvedChart,
        namespace: str,
        values_files: list[str],
        set_args: list[str],
        timeout: str,
        *,
        set_json_args: list[str] | None = None,
    ) -> str:
        """Run ``helm diff upgrade`` and return the redacted diff text.

        Invokes the bundled helm-diff plugin (installed in the Dockerfile stage
        ``helm-diff-fetch``). The diff text is routed through ``self._redactor``
        BEFORE being returned to the caller, so Secret payloads are scrubbed at
        the HelmClient boundary (defense-in-depth).

        helm-diff exit code semantics (without ``--detailed-exitcode``, which
        this client does not pass): ``0`` on success, with or without changes;
        ``1`` on error. Any non-zero return code raises ``HelmExecutionError``.
        ``--allow-unreleased`` is passed so a release that does not exist yet
        is diffed against an empty manifest instead of failing.

        Args:
            release: Helm release name.
            chart: Resolved local chart descriptor. ``source_path`` is extracted
                and passed to ``_build_diff_argv``.
            namespace: Kubernetes namespace.
            values_files: List of values file paths; each produces
                ``["--values", path]`` in order (last-wins semantics).
            set_args: List of ``"key=value"`` strings; each produces
                ``["--set-string", "key=value"]`` (curly-brace values).
            timeout: Go-duration string passed to ``parse_duration``
                (e.g. ``"600s"`` or ``"10m"``).

        Returns:
            Redacted diff text (stdout from ``helm diff upgrade``).

        Raises:
            HelmExecutionError: helm-diff exited non-zero or could not be started.
            HelmTimeoutError: helm's own or the outer deadline expired.
        """
        argv = self._build_diff_argv(
            release,
            chart.source_path,
            namespace,
            values_files,
            set_args,
            set_json_args=set_json_args,
        )
        timeout_seconds = parse_duration(timeout)
        result = self._run_helm(argv, timeout_seconds, "diff")

        self._raise_on_failure("diff", result)

        return self._redactor(result.stdout)

    def rollback(
        self,
        release: str,
        revision: int,
        namespace: str,
        timeout: str,
        *,
        wait: bool = False,
    ) -> None:
        """Run ``helm rollback <release> <revision>`` and return None on success.

        Constructs argv via ``_build_rollback_argv`` (always ``--timeout``, plus
        ``--wait`` when ``wait`` is true), runs it through ``_run_helm`` and maps
        results to typed errors from the PipeError hierarchy:

        - ``returncode != 0``  → ``HelmExecutionError`` (exit_code=5)
        - helm's own deadline in stderr, or the outer deadline → ``HelmTimeoutError`` (6)

        On success, returns ``None`` — the caller (``RollbackAction``) logs the
        result at INFO level via structlog; stdout is not needed at the action layer.

        Stderr on the error path is redacted via ``self._redactor`` before appearing
        in the ``HelmExecutionError`` message.

        Args:
            release: Helm release name.
            revision: Target revision number (must be a positive int).
            namespace: Kubernetes namespace.
            timeout: Go-duration string, e.g. ``"600s"`` or ``"10m"``.
            wait: When ``True``, passes ``--wait`` so helm waits for the rolled-back
                resources to become ready.

        Raises:
            HelmExecutionError: helm exited with a non-zero return code (exit_code=5).
            HelmTimeoutError: helm's own or the outer deadline expired (exit_code=6).
            HelmExecutionError: also raised when helm could not be started (``OSError``).
        """
        argv = self._build_rollback_argv(release, revision, namespace, timeout, wait=wait)
        timeout_seconds = parse_duration(timeout)
        result = self._run_helm(argv, timeout_seconds, "rollback")

        self._raise_on_failure("rollback", result)

    # -----------------------------------------------------------------------
    # Private argv builders — chart-resolution subcommands
    # -----------------------------------------------------------------------

    def _build_repo_add_argv(self, name: str, repo_url: str) -> list[str]:
        """Build ``helm repo add <name> <url>`` argv (pure function — no I/O)."""
        return ["helm", "repo", "add", name, repo_url]

    def _build_repo_update_argv(self, name: str) -> list[str]:
        """Build ``helm repo update <name>`` argv (pure function — no I/O)."""
        return ["helm", "repo", "update", name]

    def _build_pull_repo_argv(
        self,
        repo_chart: str,
        destination: pathlib.Path,
        untar_dir: pathlib.Path,
        version: str | None,
    ) -> list[str]:
        """Build ``helm pull <repo>/<chart> --destination ... --untar --untar-dir ...`` argv."""
        argv: list[str] = [
            "helm",
            "pull",
            repo_chart,
            "--destination",
            str(destination),
            "--untar",
            "--untardir",
            str(untar_dir),
        ]
        if version is not None:
            argv.extend(["--version", version])
        return argv

    def _build_registry_login_argv(self, registry_host: str, username: str) -> list[str]:
        """Build ``helm registry login <host> --username <u> --password-stdin`` argv.

        The password is passed via subprocess ``input=``, NOT via argv (prevents
        credential exposure in process listing / ``ps ax``).
        """
        return [
            "helm",
            "registry",
            "login",
            registry_host,
            "--username",
            username,
            "--password-stdin",  # password via stdin, NEVER argv
        ]

    def _build_pull_oci_argv(
        self,
        reference: str,
        destination: pathlib.Path,
        untar_dir: pathlib.Path,
        version: str | None,
    ) -> list[str]:
        """Build ``helm pull oci://<ref> --destination ... --untar --untar-dir ...`` argv."""
        argv: list[str] = [
            "helm",
            "pull",
            f"oci://{reference}",
            "--destination",
            str(destination),
            "--untar",
            "--untardir",
            str(untar_dir),
        ]
        if version is not None:
            argv.extend(["--version", version])
        return argv

    def _build_diff_argv(
        self,
        release: str,
        chart_path: pathlib.Path,
        namespace: str,
        values_files: list[str],
        set_args: list[str],
        *,
        set_json_args: list[str] | None = None,
    ) -> list[str]:
        """Build the ``helm diff upgrade`` argv list (pure function — no I/O).

        The first 10 elements are always stable:
            ``["helm", "diff", "upgrade", release, str(chart_path),
               "--namespace", namespace, "--kubeconfig", str(self._kubeconfig_path),
               "--allow-unreleased"]``

        Unlike ``_build_argv`` (for ``helm upgrade --install``), this method does NOT
        include ``--install``, ``--timeout``, or ``--history-max`` — helm diff is a
        read-only command and these flags are not applicable or accepted.

        Output from the subprocess that uses this argv flows through
        ``self._redactor`` in ``diff()`` before being returned to the caller.
        This argv serves the ACTION=diff / DRY_RUN=true workflow.

        Args:
            release: Helm release name.
            chart_path: Absolute path to the local chart directory.
            namespace: Kubernetes namespace.
            values_files: List of values file paths; each produces
                ``["--values", path]`` in order (last-wins semantics).
            set_args: List of ``"key=value"`` strings; each produces
                ``["--set-string", "key=value"]``. Uses ``--set-string``
                (not ``--set``) for ALL entries to handle curly-brace values
                such as BITBUCKET_STEP_TRIGGERER_UUID.

        Returns:
            Complete argv list suitable for ``subprocess.run``.
        """
        argv: list[str] = [
            "helm",
            "diff",
            "upgrade",
            release,
            str(chart_path),
            "--namespace",
            namespace,
            "--kubeconfig",
            str(self._kubeconfig_path),
            "--allow-unreleased",
        ]
        for vf in values_files:
            argv.extend(["--values", vf])
        for sa in set_args:
            argv.extend(["--set-string", sa])
        if set_json_args:
            for sj in set_json_args:
                argv.extend(["--set-json", sj])
        return argv

    def _build_rollback_argv(
        self,
        release: str,
        revision: int,
        namespace: str,
        timeout: str,
        *,
        wait: bool = False,
    ) -> list[str]:
        """Build the ``helm rollback`` argv list (pure function — no I/O).

        The first 10 elements are always stable:
            ``["helm", "rollback", release, str(revision),
               "--namespace", namespace, "--kubeconfig", str(self._kubeconfig_path),
               "--timeout", timeout]``

        ``--wait`` is appended when ``wait`` is true. Safety is enforced BEFORE this
        call by RollbackAction's pre-flight check against SAFE_UPGRADE_DESCRIPTION.

        Args:
            release: Helm release name.
            revision: Target revision number. Converted to ``str`` for argv.
            namespace: Kubernetes namespace.
            timeout: Go-duration string passed verbatim to ``--timeout``.
            wait: When ``True``, appends ``--wait``.

        Returns:
            Complete argv list suitable for ``subprocess.Popen``.
        """
        argv = [
            "helm",
            "rollback",
            release,
            str(revision),
            "--namespace",
            namespace,
            "--kubeconfig",
            str(self._kubeconfig_path),
            "--timeout",
            timeout,
        ]
        if wait:
            argv.append("--wait")
        return argv

    # -----------------------------------------------------------------------
    # Private helper — shared subprocess runner for chart-resolution commands
    # -----------------------------------------------------------------------

    def _run_helm_subcommand(
        self,
        argv: list[str],
        *,
        env: dict[str, str],
        timeout: int,
        error_prefix: str,
    ) -> str:
        """Run a helm sub-command and return its stdout; raise on non-zero returncode.

        Unlike upgrade_install, chart-resolution sub-commands (repo add, repo update, pull)
        raise ChartResolutionError (exit_code=4), NOT HelmExecutionError (exit_code=5),
        because the failure surfaces in the CHART RESOLUTION step — before the helm
        upgrade --install action starts. Consumers reading the exit code can distinguish
        "couldn't find / pull the chart" (4) from "helm upgrade --install itself failed" (5).
        """
        try:
            result = subprocess.run(  # noqa: S603
                argv,
                capture_output=True,
                text=True,
                check=False,
                env=scrubbed_environ(env),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            partial_stderr = ""
            if exc.stderr is not None:
                raw: str = (
                    exc.stderr
                    if isinstance(exc.stderr, str)
                    else exc.stderr.decode("utf-8", errors="replace")
                )
                partial_stderr = raw[-1024:]
            msg = f"{error_prefix} timed out after {exc.timeout}s"
            if partial_stderr:
                msg += f"; last stderr: {partial_stderr}"
            raise ChartResolutionError(msg) from exc

        if result.returncode != 0:
            truncated_stderr = _truncate_stderr(self._redactor(result.stderr))
            raise ChartResolutionError(
                f"{error_prefix} returned {result.returncode} — last stderr: {truncated_stderr}"
            )
        return result.stdout

    # -----------------------------------------------------------------------
    # Public chart-resolution methods
    # -----------------------------------------------------------------------

    def repo_add(self, name: str, repo_url: str, env: dict[str, str]) -> None:
        """Run ``helm repo add <name> <repo_url>`` in an isolated env.

        Args:
            name: Repository alias to register (e.g. ``"bitnami"``).
            repo_url: HTTPS URL of the helm repository index.
            env: Full subprocess env dict; must contain HELM_REPOSITORY_CONFIG
                and HELM_REPOSITORY_CACHE for cache isolation.

        Raises:
            ChartResolutionError: helm exited non-zero or timed out (exit_code=4).
        """
        argv = self._build_repo_add_argv(name, repo_url)
        self._run_helm_subcommand(argv, env=env, timeout=60, error_prefix=f"helm repo add {name}")

    def repo_update(self, name: str, env: dict[str, str]) -> None:
        """Run ``helm repo update <name>`` to refresh the cached chart index.

        Args:
            name: Repository alias previously registered via repo_add.
            env: Full subprocess env dict with HELM_REPOSITORY_CONFIG isolation.

        Raises:
            ChartResolutionError: helm exited non-zero or timed out (exit_code=4).
        """
        argv = self._build_repo_update_argv(name)
        self._run_helm_subcommand(
            argv, env=env, timeout=120, error_prefix=f"helm repo update {name}"
        )

    def pull_repo(
        self,
        repo_chart: str,
        destination: pathlib.Path,
        untar_dir: pathlib.Path,
        version: str | None,
        env: dict[str, str],
    ) -> None:
        """Run ``helm pull <repo>/<chart> --destination ... --untar --untar-dir ...``.

        Args:
            repo_chart: ``"<repo-name>/<chart-name>"`` reference string.
            destination: Directory where helm writes the ``.tgz`` tarball.
            untar_dir: Directory where helm extracts the chart (``--untar-dir``).
            version: Chart version string, or ``None`` to pull the latest.
            env: Full subprocess env dict with HELM_REPOSITORY_CONFIG isolation.

        Raises:
            ChartResolutionError: helm exited non-zero or timed out (exit_code=4).
        """
        argv = self._build_pull_repo_argv(repo_chart, destination, untar_dir, version)
        self._run_helm_subcommand(
            argv, env=env, timeout=600, error_prefix=f"helm pull {repo_chart}"
        )

    def registry_login(
        self,
        registry_host: str,
        username: str,
        password: str,
        env: dict[str, str],
    ) -> None:
        """Run ``helm registry login <host> --username <u> --password-stdin``.

        The password is passed via subprocess ``input=``, NEVER via argv (prevents
        credential exposure in process listing / ``ps ax``). The caller must unwrap
        ``SecretStr`` via ``.get_secret_value()`` before passing the plaintext here;
        that single unwrap site lives in ``chart/oci.py::OciChart._run_helm_registry_login``.

        Args:
            registry_host: OCI registry hostname, e.g. ``"ghcr.io"`` or
                ``"127.0.0.1:5555"``.
            username: Registry username.
            password: Plaintext password (caller has already unwrapped SecretStr).
            env: Full subprocess env dict; must contain ``HELM_REGISTRY_CONFIG`` and
                ``DOCKER_CONFIG`` for credential isolation.

        Raises:
            ChartResolutionError: helm exited non-zero or timed out (exit_code=4).
        """
        argv = self._build_registry_login_argv(registry_host, username)
        # Bypass _run_helm_subcommand because we need input=password for --password-stdin.
        try:
            result = subprocess.run(  # noqa: S603
                argv,
                input=password,
                capture_output=True,
                text=True,
                check=False,
                env=scrubbed_environ(env),
                timeout=60,
            )
        except subprocess.TimeoutExpired as exc:
            raise ChartResolutionError(
                f"helm registry login {registry_host} timed out after {exc.timeout}s"
            ) from exc

        if result.returncode != 0:
            truncated_stderr = _truncate_stderr(self._redactor(result.stderr))
            raise ChartResolutionError(
                f"helm registry login {registry_host} returned {result.returncode} — "
                f"last stderr: {truncated_stderr}"
            )

    def pull_oci(
        self,
        reference: str,
        destination: pathlib.Path,
        untar_dir: pathlib.Path,
        version: str | None,
        env: dict[str, str],
    ) -> str:
        """Run ``helm pull oci://<reference> --destination ... --untar --untar-dir ...``.

        Args:
            reference: Already-stripped OCI reference without the ``oci://`` prefix
                (e.g. ``"127.0.0.1:5555/charts/redis"``).
            destination: Directory where helm writes the ``.tgz`` tarball.
            untar_dir: Directory where helm extracts the chart (``--untar-dir``).
            version: Chart version string, or ``None`` to pull the latest.
            env: Full subprocess env dict; must contain ``HELM_REGISTRY_CONFIG`` and
                ``DOCKER_CONFIG`` for credential isolation.

        Raises:
            ChartResolutionError: helm exited non-zero or timed out (exit_code=4).

        Returns:
            helm's stdout, which carries the ``Digest: sha256:<hex>`` line of the pulled chart.
        """
        argv = self._build_pull_oci_argv(reference, destination, untar_dir, version)
        return self._run_helm_subcommand(
            argv, env=env, timeout=600, error_prefix=f"helm pull oci://{reference}"
        )
