"""Environment for helm and cosign subprocesses, with credentials removed.

Neither helm, its plugins nor cosign need AWS credentials or pipe secrets: the
kubeconfig carries the cluster token and the registry password goes through
``--password-stdin``.

The pipe writes its own kubeconfig and passes it with ``--kubeconfig``. Helm's
cluster overrides in the step environment (``HELM_KUBE*``, ``KUBECONFIG``) would
take precedence over it and could redirect the deploy or disable TLS
verification, so they are dropped as well. Everything else (PATH, HOME, other
``HELM_*`` such as ``HELM_CACHE_HOME``, DOCKER_CONFIG) is kept.
"""

from __future__ import annotations

import os
import types
from typing import Final, Union, get_args, get_origin

from pydantic import SecretStr

from aws_eks_helm_deploy.settings import Settings

__all__: list[str] = ["scrubbed_environ"]

_AWS_PREFIX: Final[str] = "AWS_"

# Prefixes of kube connection overrides that would win over the pipe's kubeconfig:
# HELM_KUBEAPISERVER, HELM_KUBETOKEN, HELM_KUBECAFILE, HELM_KUBEINSECURE_SKIP_TLS_VERIFY,
# HELM_KUBECONTEXT, HELM_KUBEASUSER, ... and KUBECONFIG itself.
_KUBE_OVERRIDE_PREFIXES: Final[tuple[str, ...]] = ("HELM_KUBE", "KUBECONFIG")

_FIXED_SECRET_VARS: Final[frozenset[str]] = frozenset(
    {
        "BITBUCKET_STEP_OIDC_TOKEN",
        "BITBUCKET_TOKEN",
        "REGISTRY_USERNAME",
        "REGISTRY_PASSWORD",
    }
)

# helm-diff reads no environment variable that reveals Secret values (v3.15.16 only has
# the --show-secrets flags, which the pipe does not pass). These two change the output
# format the redactor relies on: HELM_DIFF_OUTPUT selects another report format and
# HELM_DIFF_COLOR=true adds ANSI codes to the resource headers.
_HELM_DIFF_FORMAT_VARS: Final[frozenset[str]] = frozenset({"HELM_DIFF_OUTPUT", "HELM_DIFF_COLOR"})


def _is_secret_type(annotation: object) -> bool:
    """Return True for ``SecretStr`` and unions containing it (``SecretStr | None``)."""
    if annotation is SecretStr:
        return True
    if get_origin(annotation) in (Union, types.UnionType):
        return any(_is_secret_type(arg) for arg in get_args(annotation))
    return False


def _secret_setting_vars() -> frozenset[str]:
    """Env var names of every ``SecretStr`` field of :class:`Settings`."""
    return frozenset(
        field.alias or name
        for name, field in Settings.model_fields.items()
        if _is_secret_type(field.annotation)
    )


def scrubbed_environ(base: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of ``base`` (default ``os.environ``) without credentials.

    Removes every ``AWS_*`` variable, the Bitbucket OIDC and API tokens, the
    registry credentials, every ``SecretStr`` field of ``Settings``, the helm kube
    overrides (every ``HELM_KUBE*`` variable and ``KUBECONFIG*``) and the helm-diff
    output-format variables. Other ``HELM_*`` variables are kept.
    """
    source = os.environ if base is None else base
    drop = _FIXED_SECRET_VARS | _HELM_DIFF_FORMAT_VARS | _secret_setting_vars()
    return {
        k: v
        for k, v in source.items()
        if not k.startswith((_AWS_PREFIX, *_KUBE_OVERRIDE_PREFIXES)) and k not in drop
    }
