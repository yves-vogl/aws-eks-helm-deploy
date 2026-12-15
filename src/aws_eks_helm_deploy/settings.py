"""Settings module for aws-eks-helm-deploy.

The DEBUG field controls log verbosity (see logging.py).

All configuration is read from environment variables via pydantic-settings.
Fields use Field(alias="ENV_VAR_NAME") to preserve the v1 env-var names from
pipe/schema.py while adding new v2-only variables (ACTION, DRY_RUN, LOG_FORMAT,
INJECT_BITBUCKET_METADATA).

Breaking change from v1:
  - NAMESPACE default changed from 'kube-public' (v1 bug) to 'default' (v2 fix)
  - INJECT_BITBUCKET_METADATA defaults to None (was False in v2.0b, unconditional in v1);
    None is the sentinel used to distinguish "unset" from "explicit false".

Other v2 additions: OIDC_AUDIENCE; REPO_URL + CHART_VERSION;
REGISTRY_USERNAME + REGISTRY_PASSWORD (password is SecretStr);
CHART_VERIFY + CHART_VERIFY_CERTIFICATE_IDENTITY + CHART_VERIFY_CERTIFICATE_OIDC_ISSUER;
ACTION=diff/rollback; POST_DIFF_AS_COMMENT + BITBUCKET_TOKEN; SAFE_UPGRADE; REVISION.
"""

from __future__ import annotations

import json
import re
import types
from typing import Any, Final, Literal, Union, get_args, get_origin

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict
from pydantic_settings.sources.providers.env import EnvSettingsSource

from aws_eks_helm_deploy.duration import parse_duration

DEFAULT_SESSION_NAME: Final[str] = "BitbucketPipe"
"""Default for ``Settings.session_name``; equality with it means "not set by the user"."""

SESSION_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\w+=,.@-]{2,64}", re.ASCII)
"""AWS RoleSessionName constraint: 2-64 characters of ``[\\w+=,.@-]``."""

# Helm v4.2.4 pkg/chart/v2/util/validate_name.go: validName and maxReleaseNameLen.
_RELEASE_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*"
)
_RELEASE_NAME_MAX_LEN: Final[int] = 53

# Kubernetes DNS-1123 label.
_NAMESPACE_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
_NAMESPACE_MAX_LEN: Final[int] = 63


def _split_helm_list(field_name: str, value: str) -> list[str]:
    """Split a comma-separated value the way helm reads ``--set`` lists.

    A comma separates items unless it is escaped with a backslash (``\\,``) or sits
    inside a ``{...}`` list. Backslashes are kept in the output so helm still sees the
    escape. Items are stripped and empty items are dropped.

    Raises:
        ValueError: If the braces in ``value`` are unbalanced.
    """
    items: list[str] = []
    current: list[str] = []
    depth = 0
    escaped = False
    for char in value:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                break
        elif char == "," and depth == 0:
            items.append("".join(current))
            current = []
            continue
        current.append(char)
    if depth != 0:
        # The value is left out of the message on purpose: SET items often carry secrets.
        raise ValueError(f"{field_name} has unbalanced braces: every '{{' needs a matching '}}'")
    items.append("".join(current))
    return [item.strip() for item in items if item.strip()]


class _CommaListEnvSource(EnvSettingsSource):
    """Env source that accepts comma-separated strings for list[str] fields.

    pydantic-settings 2.x tries json.loads() on any "complex" (non-scalar)
    field value it reads from the environment. For list[str] fields this means
    only JSON arrays ("["a","b"]") are accepted out of the box.

    This subclass overrides decode_complex_value to also accept:
      - comma-separated strings  →  "a,b"   →  ["a", "b"]
      - empty string             →  ""       →  []
    JSON arrays are still handled first (via super()), so ["a","b"] keeps working.
    """

    def decode_complex_value(
        self,
        field_name: str,
        field: FieldInfo,
        value: Any,  # noqa: ANN401
    ) -> Any:  # noqa: ANN401
        """Decode env value for complex fields, accepting comma-separated lists.

        Handles list[str] and Optional[list[str]] (Union[list[str], None]) field annotations.
        """
        if isinstance(value, str) and field.annotation is not None:
            annotation = field.annotation
            origin = get_origin(annotation)
            # Unwrap Optional[list[str]]: handles both typing.Union and Python 3.10+ X | Y syntax
            if origin is Union or isinstance(annotation, types.UnionType):
                inner_args = get_args(annotation)
                is_list_field = any(get_origin(a) is list for a in inner_args)
            else:
                is_list_field = origin is list
            if is_list_field:
                if value == "":
                    return []
                if value.startswith("["):
                    try:
                        return json.loads(value)
                    except json.JSONDecodeError:
                        pass
                return _split_helm_list(field.alias or field_name, value)
            return super().decode_complex_value(field_name, field, value)
        # Non-string values (e.g. already-parsed lists) are passed through as-is.
        return value


class Settings(BaseSettings):
    """Pipe configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=True,
        extra="ignore",
        populate_by_name=True,
    )

    # AWS credentials (required at runtime; optional for unit tests)
    aws_region: str = Field(default="eu-central-1", alias="AWS_REGION")
    aws_access_key_id: str | None = Field(default=None, alias="AWS_ACCESS_KEY_ID")
    aws_secret_access_key: SecretStr | None = Field(default=None, alias="AWS_SECRET_ACCESS_KEY")
    aws_session_token: SecretStr | None = Field(default=None, alias="AWS_SESSION_TOKEN")
    role_arn: str | None = Field(default=None, alias="ROLE_ARN")
    session_name: str = Field(default=DEFAULT_SESSION_NAME, alias="SESSION_NAME")

    # OIDC
    oidc_audience: str | None = Field(default=None, alias="OIDC_AUDIENCE")

    # Cluster + chart (required at runtime; optional for unit tests)
    cluster_name: str | None = Field(default=None, alias="CLUSTER_NAME")
    chart: str | None = Field(default=None, alias="CHART")
    release_name: str | None = Field(default=None, alias="RELEASE_NAME")

    # v1 had NAMESPACE default 'kube-public' — BUG FIXED to 'default' in v2
    namespace: str = Field(default="default", alias="NAMESPACE")
    create_namespace: bool = Field(default=False, alias="CREATE_NAMESPACE")
    set_values: list[str] = Field(default_factory=list, alias="SET")
    values_files: list[str] = Field(default_factory=list, alias="VALUES")
    wait: bool = Field(default=False, alias="WAIT")
    # 600s default (was "5m")
    timeout: str = Field(default="600s", alias="TIMEOUT")
    # unset=no flag; 0=unlimited; N>=1=passthrough; ge=0 rejects negatives
    history_max: int | None = Field(default=None, ge=0, alias="HISTORY_MAX")

    # Repo + OCI chart sources
    repo_url: str | None = Field(default=None, alias="REPO_URL")
    chart_version: str | None = Field(default=None, alias="CHART_VERSION")
    registry_username: str | None = Field(default=None, alias="REGISTRY_USERNAME")
    # SecretStr — prevents accidental leak via repr(settings).
    # Unwrap with .get_secret_value() at the single call site in chart/oci.py.
    registry_password: SecretStr | None = Field(default=None, alias="REGISTRY_PASSWORD")

    # Cosign verify; keyless only, no PUBKEY config var
    chart_verify: bool = Field(default=False, alias="CHART_VERIFY")
    chart_verify_certificate_identity: str | None = Field(
        default=None,
        alias="CHART_VERIFY_CERTIFICATE_IDENTITY",
    )
    chart_verify_certificate_oidc_issuer: str | None = Field(
        default=None,
        alias="CHART_VERIFY_CERTIFICATE_OIDC_ISSUER",
    )

    # Action dispatch (v2 new fields); also supports diff + rollback
    action: Literal["upgrade", "diff", "rollback"] = Field(default="upgrade", alias="ACTION")
    dry_run: bool = Field(default=False, alias="DRY_RUN")

    # Observability
    log_format: Literal["human", "json"] = Field(default="human", alias="LOG_FORMAT")
    debug: bool = Field(default=False, alias="DEBUG")

    # Metadata injection (tri-state: None=unset/detect, True=inject, False=skip)
    # Breaking change: was bool=False; now bool|None=None so the detector can fire
    # a one-time WARN when values.yaml references 'bitbucket:' but the flag was never set.
    inject_bitbucket_metadata: bool | None = Field(default=None, alias="INJECT_BITBUCKET_METADATA")

    # Diff posted as Bitbucket PR comment
    post_diff_as_comment: bool = Field(default=False, alias="POST_DIFF_AS_COMMENT")
    # SecretStr prevents repr(settings) from leaking the token.
    # Unwrap with .get_secret_value() at the single call site in bitbucket/pr_comment.py.
    bitbucket_token: SecretStr | None = Field(default=None, alias="BITBUCKET_TOKEN")
    # Adds --wait --rollback-on-failure --description "pipe:safe-upgrade" to helm
    # upgrade argv. (Helm 3 used --atomic; helm 4 renamed it to --rollback-on-failure.)
    safe_upgrade: bool = Field(default=False, alias="SAFE_UPGRADE")
    # Target revision for ACTION=rollback. Helm revisions start at 1, so 0 can never match.
    revision: int | None = Field(default=None, ge=1, alias="REVISION")

    @field_validator("release_name")
    @classmethod
    def _check_release_name(cls, value: str | None) -> str | None:
        """Mirror Helm's release-name rule so the value can never be parsed as a flag."""
        if value is None:
            return value
        if len(value) > _RELEASE_NAME_MAX_LEN or not _RELEASE_NAME_PATTERN.fullmatch(value):
            raise ValueError(
                f"RELEASE_NAME {value!r} is invalid: use lowercase alphanumerics, '-' and '.', "
                f"start and end with an alphanumeric, at most {_RELEASE_NAME_MAX_LEN} characters"
            )
        return value

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        """Require a Kubernetes DNS-1123 label."""
        if len(value) > _NAMESPACE_MAX_LEN or not _NAMESPACE_PATTERN.fullmatch(value):
            raise ValueError(
                f"NAMESPACE {value!r} is invalid: use lowercase alphanumerics and '-', "
                f"start and end with an alphanumeric, at most {_NAMESPACE_MAX_LEN} characters"
            )
        return value

    @field_validator("timeout")
    @classmethod
    def _check_timeout(cls, value: str) -> str:
        """Reject a TIMEOUT helm and the subprocess deadline cannot both understand."""
        try:
            parse_duration(value)
        except ValueError:
            raise ValueError(
                f"TIMEOUT {value!r} is invalid: use hours, minutes and seconds such as "
                "'600s', '10m' or '1h30m'"
            ) from None
        return value

    @field_validator("session_name")
    @classmethod
    def _check_session_name(cls, value: str) -> str:
        """An explicit SESSION_NAME must be a valid RoleSessionName."""
        if not SESSION_NAME_PATTERN.fullmatch(value):
            raise ValueError(
                f"SESSION_NAME {value!r} is invalid: AWS requires 2-64 characters "
                "from [A-Za-z0-9_+=,.@-]"
            )
        return value

    @model_validator(mode="after")
    def _check_dry_run_action(self) -> Settings:
        """DRY_RUN=true must never turn into a real rollback."""
        if self.dry_run and self.action == "rollback":
            raise ValueError(
                "DRY_RUN is not supported with ACTION=rollback; use ACTION=diff to preview"
            )
        return self

    @model_validator(mode="after")
    def _check_chart_verify(self) -> Settings:
        """CHART_VERIFY needs an OCI chart plus a pinned signer identity and issuer."""
        if not self.chart_verify:
            return self
        if not (self.chart or "").startswith("oci://"):
            raise ValueError("CHART_VERIFY=true requires CHART to start with 'oci://'")
        if not self.chart_verify_certificate_identity:
            raise ValueError("CHART_VERIFY=true requires CHART_VERIFY_CERTIFICATE_IDENTITY")
        if not self.chart_verify_certificate_oidc_issuer:
            raise ValueError("CHART_VERIFY=true requires CHART_VERIFY_CERTIFICATE_OIDC_ISSUER")
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Replace EnvSettingsSource with _CommaListEnvSource; restore all standard sources."""
        return (
            init_settings,
            _CommaListEnvSource(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )
