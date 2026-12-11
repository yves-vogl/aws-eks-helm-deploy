# Migration v1 to v2: before and after

`before.yml` is a v1 pipeline and `after.yml` is the v2 equivalent. Read them next to the
[v1 to v2 migration guide](../../docs/migration/v1-to-v2.md), which explains each change:

```bash
diff -u before.yml after.yml
```

## Changes

| before.yml | after.yml | Change |
|------------|-----------|--------|
| `pipe: docker://yvogl/aws-eks-helm-deploy:1.3.0` | `pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:2.0.0` | The image moved from Docker Hub to GHCR. `after.yml` pins the v2.0.0 patch tag. The current line is v3, so use a `3.x.y` or `:3` tag for new pipelines. |
| `NAMESPACE` not set (v1 default `kube-public`) | `NAMESPACE: production` | v2 defaults to `default`. Set the namespace explicitly. |
| `bitbucket.*` values always injected | `INJECT_BITBUCKET_METADATA: "true"` | v2 injects them only on opt-in. Set it only if the chart reads `.Values.bitbucket.*`. |
| `SET: "image.tag=v1.2.3 replicaCount=3"` (if used) | `SET: "image.tag=v1.2.3"` plus `replicaCount: 3` in a `VALUES` file | v2 expects a comma-separated list or a JSON array and passes every entry with `--set-string`, so `replicaCount=3` would arrive as the string `"3"`. Keep booleans and numbers in a values file. |

## Moving to OIDC

Remove the static key variables and add `OIDC_AUDIENCE` and `ROLE_ARN`, as in the
[OIDC setup guide](../../docs/guides/oidc-setup.md). The trust policy template restricts the
role to one Bitbucket workspace and repository. A complete OIDC pipeline is in
[`examples/oidc-only/bitbucket-pipelines.yml`](../oidc-only/bitbucket-pipelines.yml).
