"""Composable STS AssumeRole on top of any AuthStrategy.

AssumeRoleStrategy wraps any base AuthStrategy and calls STS AssumeRole on top of its
credentials, returning short-lived AwsCredentials with an expiration.

Rationale:
    This strategy is intentionally stateless — it calls the base strategy and STS on
    every get_credentials() invocation with no caching or token refresh. The pipe runs
    once and exits; a single STS call at startup is sufficient for the 1-hour window
    of an ordinary helm upgrade run.

    Composability: the base can be any object satisfying the AuthStrategy Protocol.
    select_strategy() wraps StaticKeysStrategy; any other strategy can serve as the base
    without changes to this class.

Security notes:
    - Error messages include only AWS-side Code + Message (never credential values).
    - botocore resolves the STS endpoint from the region (regional by default, per partition).
    - RoleSessionName is taken verbatim from the constructor
      (callers enforce length/char limits).
    - RoleArn unauthorised? → ClientError → AuthenticationError (AWS trust-policy controls access).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import boto3
import boto3.session
import botocore.config
import botocore.exceptions

from aws_eks_helm_deploy.auth.base import AuthStrategy, AwsCredentials
from aws_eks_helm_deploy.errors import AuthenticationError, ConfigurationError

if TYPE_CHECKING:
    # `mypy_boto3_sts` is a dev-only type-stub package; it is NOT installed in
    # the runtime image. Guard the import so the runtime module load does not
    # fail with ModuleNotFoundError on the published Docker image.
    from mypy_boto3_sts.type_defs import CredentialsTypeDef

__all__: list[str] = ["AssumeRoleStrategy"]


class AssumeRoleStrategy:
    """Calls STS AssumeRole on top of any base AuthStrategy.

    Constructs a regional boto3.Session from the base strategy's credentials and
    calls ``sts.assume_role`` to obtain short-lived credentials. The returned
    AwsCredentials includes an expiration datetime from the STS response.

    Args:
        base: Any object satisfying the AuthStrategy Protocol. Called on every
            get_credentials() invocation — no base-strategy caching.
        role_arn: Full ARN of the IAM role to assume
            (e.g. ``arn:aws:iam::123456789012:role/MyRole``).
        session_name: RoleSessionName passed to STS verbatim.
            Callers are responsible for enforcing the AWS 64-char
            limit and the ``[\\w+=,.@-]+`` character constraint.
        region: AWS region for the regional STS endpoint
            (e.g. ``eu-central-1``). Selects the regional STS endpoint.
    """

    def __init__(
        self,
        base: AuthStrategy,
        role_arn: str,
        session_name: str,
        region: str,
    ) -> None:
        self._base = base
        self._role_arn = role_arn
        self._session_name = session_name
        self._region = region

    def get_credentials(self) -> AwsCredentials:
        """Obtain short-lived credentials via STS AssumeRole.

        Calls the base strategy, constructs a regional boto3.Session, and calls
        ``sts.assume_role``. Returns an AwsCredentials with session_token and
        expiration populated from the STS response.

        Raises:
            AuthenticationError: STS returned a ClientError (e.g. AccessDenied,
                InvalidClientTokenId), or another botocore failure occurred (unreachable
                endpoint, timeout, partial credentials). Exit code 2.
            ConfigurationError: No AWS credentials available to sign the STS call.
                Exit code 1.
        """
        base_credentials = self._base.get_credentials()
        boto3_kwargs = base_credentials.to_boto3_kwargs()

        session = boto3.session.Session(
            region_name=self._region,
            aws_access_key_id=boto3_kwargs["aws_access_key_id"],
            aws_secret_access_key=boto3_kwargs["aws_secret_access_key"],
            aws_session_token=boto3_kwargs.get("aws_session_token"),
        )

        sts = session.client(
            "sts",
            config=botocore.config.Config(
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

        try:
            # ExternalId: not sent.
            # Duration: omit DurationSeconds — accept AWS default 3600s.
            response = sts.assume_role(
                RoleArn=self._role_arn,
                RoleSessionName=self._session_name,
            )
        except botocore.exceptions.ClientError as exc:
            code = exc.response["Error"]["Code"]
            message = exc.response["Error"]["Message"]
            raise AuthenticationError(f"STS AssumeRole failed [{code}]: {message}") from exc
        except botocore.exceptions.NoCredentialsError as exc:
            raise ConfigurationError("No AWS credentials found for STS AssumeRole") from exc
        except botocore.exceptions.BotoCoreError as exc:
            # Connection, DNS, TLS, timeout and partial-credential failures. botocore
            # messages carry the endpoint and the failure reason, never credential values.
            raise AuthenticationError(
                f"STS AssumeRole failed ({type(exc).__name__}): {exc}"
            ) from exc

        creds: CredentialsTypeDef = response["Credentials"]
        return AwsCredentials(
            access_key_id=creds["AccessKeyId"],
            secret_access_key=creds["SecretAccessKey"],
            session_token=creds["SessionToken"],
            expiration=creds["Expiration"],
        )
