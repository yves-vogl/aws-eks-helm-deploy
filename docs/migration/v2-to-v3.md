# v2 to v3 migration guide

v3.0.0 changes the bundled binaries, not the pipe's variables. For most pipelines the migration
is a change of the image tag from `:2` to `:3`.

[TOC]

!!! tip "Summary"
    - Helm 3 becomes Helm 4, and cosign 2 becomes cosign 3.
    - The environment variables, action names and chart source schemes are unchanged.
    - `SAFE_UPGRADE=true` deploys wait differently under Helm 4 (see below).
    - `:2` is frozen at v2.1.0, the last Helm 3 build.

## What changed

| Item | v2.1.0 | v3.0.0 |
|------|--------|--------|
| Helm | 3.21.1 | 4.2.2 |
| cosign | 2.6.3 | 3.1.1 |
| helm-diff plugin | 3.15.10 | 3.15.10 |
| `SAFE_UPGRADE=true` argv | `--wait --atomic --description pipe:safe-upgrade` | `--wait --rollback-on-failure --description pipe:safe-upgrade` |
| Wait implementation | Helm 3 resource polling | Helm 4 kstatus watcher |
| `trivy-image` CI check | advisory | required |

Later v3 patch releases move the bundled tools forward (the current `main` has Helm 4.2.4, cosign
3.1.6 and helm-diff 3.15.16). The Dockerfile at the release tag is the reference, and
`CHANGELOG.md` lists each bump.

## Helm 3 to Helm 4

!!! warning "Breaking change"
    The bundled Helm binary moves from major version 3 to 4. The pipe keeps the same
    `helm upgrade --install` interface, but Helm 4 waits differently and renames `--atomic`.

Helm 3 reached end of life on 2026-11-11 ([Helm version support policy](https://helm.sh/docs/topics/version_skew/)),
which is why the pipe moved to Helm 4. See [ADR-0010](../adr/0010-helm-v4-migration.md).

### Wait strategy

Helm 4 has a `--wait` strategy setting (`watcher`, `hookOnly`, `legacy`). A bare `--wait`, which
is what the pipe passes, selects `watcher`. The watcher uses
[kstatus](https://github.com/kubernetes-sigs/cli-utils/tree/master/pkg/kstatus) instead of
Helm 3's polling loop. In practice:

- Custom resources that report `status.conditions` are waited on until they are ready.
- The progress lines `helm upgrade --wait` writes to stderr differ. If you parse them, capture a
  v2 and a v3 sample of the same chart and update the parser.
- Timing can differ. If your `TIMEOUT` is tight, test it before you roll out.

### `--atomic` is now `--rollback-on-failure`

With `SAFE_UPGRADE=true` the pipe appends `--wait --rollback-on-failure --description
"pipe:safe-upgrade"` to the upgrade command. Helm 4 still accepts `--atomic` as a deprecated
alias but warns on every run, so the pipe uses the new name.

The `pipe:safe-upgrade` description is unchanged. `ACTION=rollback` looks for it in the release
history, so releases deployed by v2 builds can still be rolled back.

### Unchanged

- Chart sources: a local path, `repo://` and `oci://`.
- The actions `upgrade`, `diff` and `rollback`.
- `SET`, `VALUES`, `HISTORY_MAX`, `TIMEOUT`, `NAMESPACE`, registry credentials and the OIDC and static-key variables.
- The plugin name `diff` and the `helm diff upgrade` call behind `ACTION=diff`.

## cosign 2 to 3

The `cosign verify` flags are the same in both versions, so the command for verifying v3
images does not change:

```bash
cosign verify \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/yves-vogl/aws-eks-helm-deploy:3
```

Use cosign 3.x on your side. cosign 3 requires both a certificate identity and an issuer for
keyless verification. The same applies to `CHART_VERIFY` inside the pipe (see below).

## Tag policy

Tags are `X.Y.Z`, `X` and `latest`.

```yaml
# patch-pinned (recommended for production)
- pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3.0.0

# rolling major
- pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
```

`:2` is frozen at v2.1.0 and receives no further builds. Pipelines that still use it run Helm 3,
which no longer receives upstream security fixes. `latest` moves across majors, so do not use it
in pipelines. For v1 users, see [Distribution change](v1-to-v2.md#distribution-change).

## Behaviour changes in releases after v3.0.0

v3.0.0 contained several defects that later patch releases fix. These can change what your
pipeline sees:

- **Exit codes.** Every failure exited with code 1 in v3.0.0, although the documented codes were
  1 to 7 and 99. Later releases return the documented code. A pipeline that matches on exit code 1
  specifically needs updating.
- **`WAIT` and `CREATE_NAMESPACE`.** Both were accepted but ignored. They now add `--wait` and
  `--create-namespace` to `helm upgrade`.
- **`ACTION=diff`.** It now passes `--allow-unreleased`, so a release that does not exist yet can
  be diffed, and it fails when `helm diff` fails. Before, helm-diff errors were reported as an
  empty successful diff.
- **`REVISION`.** Must be 1 or higher.
- **`CHART_VERIFY`.** The chart is pulled first and the pulled digest is verified, so the
  signature check applies to the artifact that is installed. It requires an `oci://` chart,
  `CHART_VERIFY_CERTIFICATE_IDENTITY` and `CHART_VERIFY_CERTIFICATE_OIDC_ISSUER`. Verification
  failures exit with code 4.
- **Logs.** Tracebacks are logged without local variables, and unexpected errors are logged
  before exit code 99.

Since v3.0.2:

- **Timeouts.** Before, the pipe killed helm as soon as `TIMEOUT` had passed, which could leave a
  release in a pending state. Now the pipe leaves the timeout to helm and stops helm with
  SIGTERM only after `2 * TIMEOUT + 60` seconds, so a run can take longer than `TIMEOUT`. Both
  cases exit with code 6.
- **Cancelled steps.** On SIGTERM the pipe now stops helm, waits up to 30 seconds for it and exits
  with code 143.
- **`ACTION=rollback`.** It now passes `--timeout`, and `--wait` when `WAIT=true`. Together with
  `DRY_RUN=true` it is a configuration error (exit code 1). Before, that combination ran a real
  rollback.
- **`SET` and `VALUES`.** An escaped comma (`\,`) and a list in braces (`{a,b}`) are no longer
  split. Unbalanced braces are a configuration error.
- **Kube settings in the environment.** `KUBECONFIG` and all `HELM_KUBE*` variables are no longer
  passed to helm. The pipe always uses the kubeconfig it generates for `CLUSTER_NAME`.
- **`repo://` charts.** `REPO_URL` must be an `https` or `http` URL. The repository alias and the
  chart name may contain letters, digits, `.`, `_` and `-`, and must start with a letter or digit.
- **AWS connection errors.** An unreachable endpoint or a timeout while authenticating exits with
  code 2, not 99.
- **Pull-request comments.** Diffs longer than 30,000 characters are truncated in the comment.

## Checklist

1. Change `image:` or `pipe:` from `:2` to `:3`, or to a pinned `3.x.y` tag.
2. Run a non-production deploy first. Check that nothing downstream depends on Helm 3 wait output.
3. If `TIMEOUT` is tight for a `SAFE_UPGRADE=true` deploy, test it under Helm 4.
4. Check any logic that depends on exit code 1 (see above).
5. Optional: update your local cosign to 3.x.

No variable needs to change.
