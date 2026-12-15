# Bitbucket Pipelines Pipe: AWS EKS Helm Deploy

[![License](https://img.shields.io/github/license/yves-vogl/aws-eks-helm-deploy)](LICENSE)
[![Release](https://img.shields.io/github/v/release/yves-vogl/aws-eks-helm-deploy)](https://github.com/yves-vogl/aws-eks-helm-deploy/releases)
[![GHCR Image](https://img.shields.io/badge/GHCR-ghcr.io%2Fyves--vogl%2Faws--eks--helm--deploy-blue)](https://github.com/yves-vogl/aws-eks-helm-deploy/pkgs/container/aws-eks-helm-deploy)
[![CI](https://github.com/yves-vogl/aws-eks-helm-deploy/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yves-vogl/aws-eks-helm-deploy/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/badge/coverage-100%25-brightgreen)](https://github.com/yves-vogl/aws-eks-helm-deploy/actions/workflows/ci.yml)
[![Cosign verified](https://img.shields.io/badge/cosign-verified-success?logo=sigstore)](https://github.com/yves-vogl/aws-eks-helm-deploy/actions/workflows/cosign-verify.yml)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/yves-vogl/aws-eks-helm-deploy/badge)](https://scorecard.dev/viewer/?uri=github.com/yves-vogl/aws-eks-helm-deploy)
[![Sponsors](https://img.shields.io/github/sponsors/yves-vogl?style=flat-square)](https://github.com/sponsors/yves-vogl)
[![Stars](https://img.shields.io/github/stars/yves-vogl/aws-eks-helm-deploy?style=flat-square)](https://github.com/yves-vogl/aws-eks-helm-deploy/stargazers)
[![Open issues](https://img.shields.io/github/issues/yves-vogl/aws-eks-helm-deploy?style=flat-square)](https://github.com/yves-vogl/aws-eks-helm-deploy/issues)

**Documentation:** [yves-vogl.github.io/aws-eks-helm-deploy](https://yves-vogl.github.io/aws-eks-helm-deploy/). The site is versioned with `mike`; `latest` is the current major.

Deploy [Helm](https://helm.sh) charts to [Amazon EKS](https://docs.aws.amazon.com/eks/latest/userguide/what-is-eks.html) from [Bitbucket Pipelines](https://bitbucket.org/product/features/pipelines). The pipe builds a kubeconfig for the cluster, then runs `helm upgrade --install`, `helm diff upgrade` or `helm rollback`.

<p align="center"><img src="logo.svg" alt="aws-eks-helm-deploy logo: a ship's wheel on a blue and orange gradient" width="180" height="180"></p>

---

## What it does

- Authenticates to AWS with Bitbucket OIDC (`AssumeRoleWithWebIdentity`) or with static access keys, optionally followed by `AssumeRole`.
- Generates the EKS token with `boto3` and writes a temporary kubeconfig. The image contains no `kubectl` and no `awscli`.
- Takes the chart from a local path, a Helm repository (`repo://`) or an OCI registry (`oci://`). OCI charts can be verified with cosign before they are installed.
- Supports three actions: `upgrade` (default), `diff` (optionally posted as a Bitbucket pull-request comment) and `rollback`.
- With `SAFE_UPGRADE=true`, upgrades run with `--wait --rollback-on-failure`, and `rollback` only accepts revisions that were deployed that way.
- Optionally passes Bitbucket build metadata to the chart as `bitbucket.*` values (`INJECT_BITBUCKET_METADATA=true`).
- Publishes multi-arch images (`linux/amd64`, `linux/arm64`) to GHCR, signed with cosign and shipped with SBOMs and build provenance. See [Verifying releases](#verifying-releases).

The pipe only runs on Bitbucket Pipelines. For GitHub Actions, use `aws-actions/configure-aws-credentials` with a Helm action.

> **Status.** The active line is v3 (Helm 4). The v2 line is frozen at v2.1.0, the last Helm 3 build, and Helm 3 itself reached end of life on 2026-11-11 ([Helm version support policy](https://helm.sh/docs/topics/version_skew/)). v1.3.0 on Docker Hub is not maintained and receives no fixes. Upgrade guides: [v2 to v3](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/migration/v2-to-v3/), [v1 to v2](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/migration/v1-to-v2/) (`docs/migration/v1-to-v2.md`).

---

## Quick start

```yaml
- step:
    oidc: true
    script:
      - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
        variables:
          OIDC_AUDIENCE: $OIDC_AUDIENCE
          ROLE_ARN: $DEPLOY_ROLE_ARN
          CLUSTER_NAME: my-eks-cluster
          CHART: repo://bitnami/nginx
          REPO_URL: https://charts.bitnami.com/bitnami
          RELEASE_NAME: nginx
          NAMESPACE: production
```

The [quickstart](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/quickstart/overview/) explains each variable. The IAM trust policy for the role is in the [OIDC setup guide](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/guides/oidc-setup/).

Image tags are `X.Y.Z`, `X` (rolling major) and `latest`. Pin `X.Y.Z` for production.

---

## Variables

The complete list, generated from `settings.py`, is in the [variables reference](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/reference/variables/). The most common variables:

| Variable | Default | Notes |
| --- | --- | --- |
| `CLUSTER_NAME` | none | Required. EKS cluster name. |
| `CHART` | none | Required for `upgrade` and `diff`. A path (relative paths resolve against the working directory), `repo://<repo>/<chart>` or `oci://<registry>/<path>`. |
| `RELEASE_NAME` | none | Required for every action. There is no default. A Helm release name: lowercase letters, digits, `-` and `.`, starting and ending with a letter or digit, at most 53 characters. |
| `NAMESPACE` | `default` | Target namespace. A Kubernetes DNS-1123 label: lowercase letters, digits and `-`, at most 63 characters. |
| `AWS_REGION` | `eu-central-1` | Region of the cluster. |
| `ACTION` | `upgrade` | `upgrade`, `diff` or `rollback`. |
| `REPO_URL` | none | Required for `repo://` charts. |
| `CHART_VERSION` | none | Chart version for `repo://` and `oci://` charts. |
| `SET` | empty | Comma-separated `key=value` list (or a JSON array), passed as `--set-string`. `\,` keeps a literal comma and `{a,b}` lists stay together. Every value is a string. `ingress.enabled=false` sets the string `"false"`, which a template `if` treats as true. Put booleans and numbers in a `VALUES` file. |
| `VALUES` | empty | Comma-separated values files, passed as `--values`. |
| `CREATE_NAMESPACE` | `false` | Adds `--create-namespace` to `helm upgrade`. |
| `WAIT` | `false` | Adds `--wait` to `helm upgrade` and to `helm rollback`. |
| `TIMEOUT` | `600s` | Passed to helm as `--timeout`, which helm applies to each operation (each wait, each hook, the rollback), so a run can take longer in total. The EKS token is valid for 15 minutes after it is generated (right after the chart is pulled), so the helm run including `--wait` must finish within that time; longer runs fail with 401 (see [issue #155](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/155)). The pipe stops helm with SIGTERM only after `2 * TIMEOUT + 60` seconds. Hours, minutes and seconds only, such as `600s`, `10m` or `1h30m`. |
| `HISTORY_MAX` | unset | Passed as `--history-max`; `0` means unlimited. Omitted when unset. |
| `SAFE_UPGRADE` | `false` | Adds `--wait --rollback-on-failure --description pipe:safe-upgrade`. |
| `REVISION` | none | Required for `ACTION=rollback`; must be 1 or higher. |
| `DRY_RUN` | `false` | With `ACTION=upgrade`, runs the diff action instead of upgrading. Not supported with `ACTION=rollback` (startup error); use `ACTION=diff` to preview. |
| `INJECT_BITBUCKET_METADATA` | unset | Opt in with `true` to inject `bitbucket.*` values. Unset and `false` inject nothing. |
| `POST_DIFF_AS_COMMENT` | `false` | With the diff action in a pull-request build, post the diff as a PR comment. |
| `BITBUCKET_TOKEN` | none | Needed for PR comments. See below. |
| `LOG_FORMAT` | `human` | `human` or `json`. Logs go to stderr. |
| `DEBUG` | `false` | Debug-level logging. |

`CLUSTER_NAME`, `CHART` and `RELEASE_NAME` are checked when an action starts, so the generated reference lists them as optional. A value that breaks the format rules above, or an invalid `SESSION_NAME`, ends the pipe with exit code 1 at startup.

Private OCI registries use `REGISTRY_USERNAME` and `REGISTRY_PASSWORD`. With `CHART_VERIFY=true` the pipe pulls the chart, then verifies the pulled digest with cosign and installs the chart only if verification passes. This requires an `oci://` chart plus `CHART_VERIFY_CERTIFICATE_IDENTITY` and `CHART_VERIFY_CERTIFICATE_OIDC_ISSUER`; otherwise the pipe exits with code 1 at startup.

`BITBUCKET_TOKEN` is sent as a Bearer token. Use a Bitbucket repository, project or workspace access token with pull-request write scope. App passwords are not used. The pipe also reads `BITBUCKET_PR_ID`, `BITBUCKET_WORKSPACE` and `BITBUCKET_REPO_SLUG`, which Bitbucket sets in pull-request builds. If the comment cannot be posted (HTTP error, timeout), the pipe logs a warning and the step still succeeds. A diff longer than 30,000 characters is cut and ends with `... (truncated)`.

`ACTION=diff` fails if `helm diff` fails. It uses `--allow-unreleased`, so a release that does not exist yet can be diffed. The output (log, PR comment) masks the `data` and `stringData` values of Secret resources only; values in other resources such as ConfigMaps are shown as they are.

---

## Authentication

Bitbucket OIDC and static keys are alternatives. If `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` are set, they are used even when the step also provides an OIDC token (the same order as the botocore default chain), and the pipe logs `auth.precedence.static_keys_won_over_oidc`. To use OIDC, leave both unset.

| Setup | Variables |
| --- | --- |
| OIDC | `oidc: true` on the step, plus `OIDC_AUDIENCE` (`ari:cloud:bitbucket::workspace/<UUID>`) and `ROLE_ARN`. Both are required when a token is present. |
| Static keys | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, optionally `AWS_SESSION_TOKEN`. Store them as secured Bitbucket variables. |
| Static keys, then assume a role | The static keys plus `ROLE_ARN`, optionally `SESSION_NAME` (2 to 64 characters from `A-Z a-z 0-9 _ + = , . @ -`). |

Setup instructions and the trust policy are in the [OIDC setup guide](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/guides/oidc-setup/).

---

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Configuration error |
| 2 | AWS authentication failed |
| 3 | EKS cluster or token access failed |
| 4 | Chart could not be resolved or verified, or a rollback target was refused |
| 5 | helm failed |
| 6 | helm timed out (helm's own `--timeout`, or the pipe's outer deadline) |
| 7 | kubeconfig could not be written |
| 99 | Unexpected error (the traceback is logged) |
| 143 | The pipe received SIGTERM; it forwarded the signal to helm and waited up to 30 s for helm to stop |

---

## What the image contains

| Component | Version on `main` | Notes |
| --- | --- | --- |
| Base image | `python:3.13-slim-bookworm` | Pinned by digest. Runs as the non-root user `pipe` (uid 10001). |
| Helm | 4.2.4 | Built from source with Go 1.27.5. |
| `helm-diff` plugin | 3.15.16 | Built from source; used by `ACTION=diff`. |
| cosign | 3.1.6 | Built from source; used for `CHART_VERIFY`. |
| Architectures | `linux/amd64`, `linux/arm64` | Built on native runners. |

Releases made before the latest tool bumps contain older versions (v3.0.0: Helm 4.2.2, cosign 3.1.1, helm-diff 3.15.10). The Dockerfile at the release tag is authoritative. `CHANGELOG.md` lists the changes per release.

---

## Examples

[`examples/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples) contains `bitbucket-pipelines.yml` files that CI validates against the Bitbucket schema:

| Scenario | Path |
| --- | --- |
| Static keys, local chart | [`examples/basic/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/basic) |
| OIDC, Helm repository chart | [`examples/oidc-only/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/oidc-only) |
| OIDC, OCI chart from GHCR | [`examples/oci-chart/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/oci-chart) |
| Several environments, diff as PR comment | [`examples/multi-env/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/multi-env) |
| v1 to v2 before/after | [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2) |

---

## Verifying releases

Release images are signed with cosign (keyless) and carry SPDX and CycloneDX SBOM attestations and GitHub build provenance. Verify before you pull into production:

```bash
IMAGE=ghcr.io/yves-vogl/aws-eks-helm-deploy:3.0.0   # or a digest

cosign verify \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$IMAGE"

cosign verify-attestation --type spdxjson \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$IMAGE" > /dev/null

gh attestation verify "oci://$IMAGE" --owner yves-vogl
```

Use `--type cyclonedx` for the CycloneDX SBOM. [RELEASING.md](RELEASING.md) describes how releases are produced.

---

## Support and contributing

- Documentation: [yves-vogl.github.io/aws-eks-helm-deploy](https://yves-vogl.github.io/aws-eks-helm-deploy/latest/).
- Bugs and questions: open a [GitHub issue](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/new/choose) with the pipe version, your pipeline snippet and the relevant log output.
- Security reports: use [private vulnerability reporting](https://github.com/yves-vogl/aws-eks-helm-deploy/security/advisories/new). See [`SECURITY.md`](SECURITY.md).
- Contributing: see [`CONTRIBUTING.md`](CONTRIBUTING.md).

Maintained by [Yves Vogl](https://github.com/yves-vogl). [Sponsor the project](https://github.com/sponsors/yves-vogl).

## License

[Apache License 2.0](LICENSE)
