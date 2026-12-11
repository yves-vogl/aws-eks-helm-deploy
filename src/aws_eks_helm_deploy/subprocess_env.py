"""Environment for helm and cosign subprocesses, with credentials removed.

Neither helm, its plugins nor cosign need AWS credentials or pipe secrets: the
kubeconfig carries the cluster token and the registry password goes through
``--password-stdin``. Everything else (PATH, HOME, HELM_*, DOCKER_CONFIG) is kept.
"""

from __future__ import annotations

import os
import types
from typing import Final, Union, get_args, get_origin

from pydantic import SecretStr

from aws_eks_helm_deploy.settings import Settings

__all__: list[str] = ["scrubbed_environ"]

_AWS_PREFIX: Final[str] = "AWS_"

_FIXED_SECRET_VARS: Final[frozenset[str]] = frozenset(
    {
        "BITBUCKET_STEP_OIDC_TOKEN",
        "BITBUCKET_TOKEN",
        "REGISTRY_USERNAME",
        "REGISTRY_PASSWORD",
    }
)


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
    registry credentials and every ``SecretStr`` field of ``Settings``.
    """
    source = os.environ if base is None else base
    drop = _FIXED_SECRET_VARS | _secret_setting_vars()
    return {k: v for k, v in source.items() if not k.startswith(_AWS_PREFIX) and k not in drop}
