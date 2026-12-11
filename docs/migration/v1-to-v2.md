# v1 to v2 migration guide

> v1.x is frozen at v1.3.0 on Docker Hub and is **not maintained**. Migrate to the current line.

This guide covers every breaking change between v1.x and v2.0. v2 is frozen at v2.1.0, and v3
(the current line) behaves the same for everything described here, so the examples use the
`:3` image. See the [v2 to v3 guide](v2-to-v3.md) for the Helm 4 change.

[TOC]

!!! tip "Before you start"
    Read the guide once, then work through the [checklist](#quick-migration-checklist). The
    before/after pipeline pair is in
    [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2).

v2 is a rewrite of the v1 shell pipe in Python. The core action, `helm upgrade --install`
against an EKS cluster, is unchanged. v2 adds OIDC authentication, Helm repository and OCI chart
sources, the `diff` and `rollback` actions, and structured logging. v1.3.0 stays on Docker Hub as
`docker.io/yvogl/aws-eks-helm-deploy:1.3.0`; v2 and later are published only to
`ghcr.io/yves-vogl/aws-eks-helm-deploy`.

---

## Breaking changes at a glance

| Change | v1.x | v2 |
|--------|------|----|
| `INJECT_BITBUCKET_METADATA` default | `bitbucket.*` values always injected | Opt-in; unset injects nothing |
| `SET` / `VALUES` syntax | Space-separated | Comma-separated (a JSON array also works) |
| `SET` value types | Passed with `--set`: `true`, `false` and numbers keep their type | Passed with `--set-string`: every value is a string |
| Image registry | `docker.io/yvogl/aws-eks-helm-deploy:1.x` | `ghcr.io/yves-vogl/aws-eks-helm-deploy` |
| AWS authentication | Static keys, optionally with `ROLE_ARN` | Same, plus OIDC through `BITBUCKET_STEP_OIDC_TOKEN` |
| `NAMESPACE` default | `kube-public` (a bug) | `default` |
| `awscli` | Bundled | Not bundled; the EKS token is generated with `boto3` |
| Both static keys and an OIDC token present | No OIDC in v1 | Static keys win; the pipe logs `auth.precedence.static_keys_won_over_oidc` |

---

## INJECT_BITBUCKET_METADATA

!!! warning "Breaking change"
    In v1.x the `bitbucket.*` values were always injected. In v2 they are not, unless you set `INJECT_BITBUCKET_METADATA=true`. Charts that reference `.Values.bitbucket.*` render empty values otherwise. See `after.yml` in [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2).

In v1.x the pipe injected five `bitbucket.*` values on every `helm upgrade --install`:

- `bitbucket.bitbucket_build_number`
- `bitbucket.bitbucket_repo_slug`
- `bitbucket.bitbucket_commit`
- `bitbucket.bitbucket_tag`
- `bitbucket.bitbucket_step_triggerer_uuid`

v2 injects them only when you set `INJECT_BITBUCKET_METADATA=true`. Charts with a strict `values.schema.json` no longer fail on values they do not declare (issue #16). The pipe passes the values with `--set-json`, so the curly braces in `BITBUCKET_STEP_TRIGGERER_UUID` survive.

The setting has three states:

| Value | Behaviour |
|-------|-----------|
| `true` | Injects all five `bitbucket.*` values, as v1 did. |
| `false` | No injection and no warning. |
| unset (default) | No injection. `ACTION=upgrade` logs a warning if the chart's `values.yaml` has a top-level `bitbucket:` key. |

### Warning when the setting is unset

If `INJECT_BITBUCKET_METADATA` is unset and the chart's `values.yaml` has a top-level
`bitbucket:` key, `ACTION=upgrade` logs a warning before it deploys:

```text
WARN  meta.bitbucket_values_detected_without_opt_in  chart_dir=<path>  values_yaml=<path>
```

The warning appears on every run until you set the variable. The upgrade continues without
injecting anything.

- Set `INJECT_BITBUCKET_METADATA: "true"` to get the v1 behaviour.
- Set `INJECT_BITBUCKET_METADATA: "false"` to silence the warning when your chart only has
  its own `bitbucket:` defaults.

### Before / after example

**v1.x pipeline (bare invocation — implicit injection):**

```yaml
# bitbucket-pipelines.yml (v1.x)
script:
  - pipe: docker://yvogl/aws-eks-helm-deploy:1.3.0
    variables:
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      CHART: "charts/my-app"
      NAMESPACE: "production"
      # No INJECT_BITBUCKET_METADATA needed — v1 always injects
```

After `helm get values my-app -n production` in v1.x you would see:

```yaml
bitbucket:
  bitbucket_build_number: "42"
  bitbucket_commit: "abc123"
  bitbucket_repo_slug: "my-app"
  bitbucket_step_triggerer_uuid: "{uuid}"
  bitbucket_tag: ""
```

**v2.0 pipeline (explicit opt-in):**

```yaml
# bitbucket-pipelines.yml (v2 and later)
script:
  - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
    variables:
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      CHART: "charts/my-app"
      NAMESPACE: "production"
      INJECT_BITBUCKET_METADATA: "true"   # explicit opt-in, same values as v1
```

Without `INJECT_BITBUCKET_METADATA`, `helm get values` shows no `bitbucket.*` keys from the pipe.

---

## SET and VALUES syntax

!!! warning "Breaking change"
    v1.x split these values on spaces. v2 expects a comma-separated list or a JSON array and
    does not rewrite old values. See `before.yml` and `after.yml` in
    [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2).

```yaml
# v1.x: space-separated
SET: "image.tag=v1.2.3 podLabels.team=platform"
VALUES: "values-production.yaml values-secrets.yaml"

# v2 and later: comma-separated
SET: "image.tag=v1.2.3,podLabels.team=platform"
VALUES: "values-production.yaml,values-secrets.yaml"

# v2 and later: JSON array
SET: '["image.tag=v1.2.3","podLabels.team=platform"]'
```

An empty string gives an empty list. `SET` entries are passed to helm with `--set-string`,
`VALUES` entries with `--values`.

!!! warning "SET values are strings"
    v1.x passed `SET` with `--set`, which turns `true`, `false` and numbers into typed values.
    v2 and later pass `--set-string`, so every value stays a string. `ingress.enabled=false`
    becomes the string `"false"`, and `{{ if .Values.ingress.enabled }}` treats any non-empty
    string as true, so the ingress is rendered. Numbers become strings too, which breaks
    comparisons such as `gt .Values.replicaCount 1`. Move booleans and numbers from `SET` into a
    values file and pass it with `VALUES`.

If `SET` or `VALUES` is set to anything non-empty, the pipe logs a reminder at startup,
whatever the syntax:

```text
WARN  mig.v1_env_var_detected  name="SET"
```

It is a reminder to check the syntax, not an error.

---

## ACTION=diff

Set `ACTION: "diff"` to preview a deployment without changing the cluster. The pipe runs
`helm diff upgrade --allow-unreleased` with the bundled helm-diff plugin, so a release that does
not exist yet can be diffed. The diff is printed to the log. helm-diff masks Secret values by
default, and the pipe additionally replaces the `data` and `stringData` of Secret documents with
`<redacted>` when it can parse helm's output.

`CLUSTER_NAME`, `CHART` and `RELEASE_NAME` are required.

```yaml
script:
  - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
    variables:
      ACTION: "diff"
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      CHART: "charts/my-app"
      NAMESPACE: "production"
      SET: "image.tag=$BITBUCKET_COMMIT"
```

Exit code 0 means the diff ran, whether or not it found changes. A failing `helm diff`
(template error, authentication error, bad values file) fails the step. With `ACTION=upgrade`,
`DRY_RUN=true` runs this diff instead of an upgrade.

### Post the diff as a pull-request comment

In a pull-request build, `POST_DIFF_AS_COMMENT: "true"` with a `BITBUCKET_TOKEN` posts the diff
as a comment. The pipe reads `BITBUCKET_PR_ID`, `BITBUCKET_WORKSPACE` and
`BITBUCKET_REPO_SLUG`, which Bitbucket sets for pull-request builds. If any of them or the
token is missing, nothing is posted.

The comment starts with the marker `<!-- aws-eks-helm-deploy:diff -->` and a heading that names
the release and the cluster. Later runs on the same pull request update that comment instead
of adding a new one. The pipe looks for the marker in the first 100 comments.

`BITBUCKET_TOKEN` is sent as a Bearer token. Use a Bitbucket repository, project or workspace
access token with pull-request write scope. An app password does not work with Bearer
authentication.

```yaml
script:
  - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
    variables:
      ACTION: "diff"
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      CHART: "charts/my-app"
      NAMESPACE: "production"
      POST_DIFF_AS_COMMENT: "true"
      BITBUCKET_TOKEN: $PR_COMMENT_TOKEN   # secured repository variable
```

Store the token as a secured variable. The token is a `SecretStr` in the settings and is
removed from logged API responses. If the Bitbucket API returns an error, the pipe logs a
warning and the step still succeeds.

---

## SAFE_UPGRADE and ACTION=rollback

### Deploying with SAFE_UPGRADE

`SAFE_UPGRADE=true` runs `helm upgrade --install` with `--wait --rollback-on-failure
--description "pipe:safe-upgrade"`. If the upgrade fails, helm rolls the release back. The
description stays in the release history and marks the revision as safe to roll back to. Helm 3
called the flag `--atomic`; the pipe uses the Helm 4 name (see the [v2 to v3 guide](v2-to-v3.md)).

```yaml
script:
  - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
    variables:
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      CHART: "charts/my-app"
      NAMESPACE: "production"
      SET: "image.tag=$BITBUCKET_COMMIT"
      SAFE_UPGRADE: "true"
```

With `SAFE_UPGRADE=true` the pipe sets the release description, so you cannot supply your own.

### Rolling back

`ACTION=rollback` with `REVISION=<n>` (1 or higher) rolls a release back to that revision.
First the pipe reads `helm history` and checks that the target revision's description contains
`pipe:safe-upgrade`. If it does not, the pipe refuses with exit code 4:

```text
Refusing rollback to revision 3 of release 'my-app' — that revision was NOT deployed with
SAFE_UPGRADE=true (no --wait/--rollback-on-failure guarantee). Re-deploy with
SAFE_UPGRADE=true first, then retry rollback.
```

A revision that does not exist in the history is also refused with exit code 4.

```yaml
script:
  - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
    variables:
      ACTION: "rollback"
      CLUSTER_NAME: "my-cluster"
      RELEASE_NAME: "my-app"
      NAMESPACE: "production"
      REVISION: "5"
```

The check applies to the target revision, not to the rollback step, so the rollback step does
not need `SAFE_UPGRADE=true`. `CHART` is not needed.

---

## Variables added in v2

| Variable | Default | Notes |
|----------|---------|-------|
| `ACTION` | `upgrade` | `upgrade`, `diff` or `rollback`. |
| `POST_DIFF_AS_COMMENT` | `false` | Needs `BITBUCKET_TOKEN` and a pull-request build. |
| `BITBUCKET_TOKEN` | none | Bitbucket access token, sent as a Bearer token. |
| `SAFE_UPGRADE` | `false` | Adds `--wait --rollback-on-failure --description pipe:safe-upgrade`. |
| `REVISION` | none | Required for `ACTION=rollback`; 1 or higher. |
| `INJECT_BITBUCKET_METADATA` | unset | Three states, see above. |
| `OIDC_AUDIENCE` | none | Needed with `ROLE_ARN` when the step has an OIDC token. |
| `REPO_URL`, `CHART_VERSION` | none | For `repo://` and `oci://` charts. |
| `REGISTRY_USERNAME`, `REGISTRY_PASSWORD` | none | For private OCI registries. |

The [variable reference](../reference/variables.md) has the complete list.

---

## Quick migration checklist

- [ ] Change the image from `docker.io/yvogl/aws-eks-helm-deploy:1.x` to
      `ghcr.io/yves-vogl/aws-eks-helm-deploy:3` (or a pinned `3.x.y` tag).
- [ ] Add `INJECT_BITBUCKET_METADATA: "true"` to every step whose chart uses
      `.Values.bitbucket.*`.
- [ ] Rewrite `SET` and `VALUES` as comma-separated lists.
- [ ] Set `NAMESPACE` explicitly if you relied on the old `kube-public` default.
- [ ] If you move to OIDC, follow the [OIDC setup guide](../guides/oidc-setup.md) and remove the
      static keys from the step. Static keys win when both are present.
- [ ] Optional: add `SAFE_UPGRADE: "true"` to the steps whose revisions you may want to roll
      back to.

---

## NAMESPACE

!!! warning "Breaking change"
    v1.x defaulted `NAMESPACE` to `kube-public`, which was a bug. v2 defaults to `default`. Set
    `NAMESPACE` explicitly. `after.yml` in
    [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2)
    does so.

## Distribution change

!!! warning "Breaking change"
    The image is published to `ghcr.io/yves-vogl/aws-eks-helm-deploy`, not to Docker Hub.
    v1.3.0 is the last Docker Hub tag.

Tags on GHCR are `X.Y.Z`, `X` (rolling major) and `latest`. Pin a patch tag in production. Do
not use `latest` in pipelines, because it moves across majors.

```yaml
# v1.x
image: yvogl/aws-eks-helm-deploy:1.3.0

# current line, patch-pinned
image: ghcr.io/yves-vogl/aws-eks-helm-deploy:3.0.0

# current line, rolling major
image: ghcr.io/yves-vogl/aws-eks-helm-deploy:3
```

Pipelines that reference `yvogl/aws-eks-helm-deploy:1.3.0` keep working, but v1 receives no
fixes. GHCR is the only registry because the release workflow can push to it with a GitHub OIDC
token (no long-lived Docker Hub credential), and signing, SBOMs and provenance then stay inside
GitHub's trust domain.

### Verifying an image

The `cosign verify` and attestation commands are in
[RELEASING.md](https://github.com/yves-vogl/aws-eks-helm-deploy/blob/main/RELEASING.md#5-verifying-an-image).

### Docker Hub README text (maintainer)

Text for the Docker Hub repository description, as described in the maintainer runbook
(`docs/admin/repo-settings.md`, section 11, not published on this site):

```
WARNING: This repository is frozen at v1.3.0 and not maintained.
Newer versions are published to GitHub Container Registry:
  ghcr.io/yves-vogl/aws-eks-helm-deploy:3

See https://github.com/yves-vogl/aws-eks-helm-deploy for migration.
```
