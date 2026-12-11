# Quickstart

Add the step below to your `bitbucket-pipelines.yml`. It uses OIDC, so no AWS access
keys are stored in Bitbucket. The matching IAM trust policy is in the
[OIDC setup guide](../guides/oidc-setup.md).

```yaml
image: atlassian/default-image:4

pipelines:
  branches:
    main:
      - step:
          name: Deploy to EKS
          deployment: production
          oidc: true                                     # Bitbucket sets BITBUCKET_STEP_OIDC_TOKEN
          script:
            - pipe: docker://ghcr.io/yves-vogl/aws-eks-helm-deploy:3
              variables:
                OIDC_AUDIENCE: $OIDC_AUDIENCE            # ari:cloud:bitbucket::workspace/<UUID>
                ROLE_ARN: $DEPLOY_ROLE_ARN
                AWS_REGION: eu-central-1
                CLUSTER_NAME: my-eks-cluster
                CHART: repo://bitnami/nginx
                REPO_URL: https://charts.bitnami.com/bitnami
                CHART_VERSION: 18.2.0
                RELEASE_NAME: nginx
                NAMESPACE: production
                WAIT: "true"
                TIMEOUT: 10m
```

`CLUSTER_NAME`, `CHART` and `RELEASE_NAME` are required. `WAIT: "true"` adds `--wait` to
`helm upgrade`, and `TIMEOUT` is passed to helm as `--timeout`.

!!! tip "Image pinning"
    Tags are `X.Y.Z`, `X` (rolling major) and `latest`. Pin a patch tag such as `3.0.0` for
    production, or use `:3` to receive patch and minor updates automatically. Avoid `latest` in
    pipelines: it moves across majors.

## Static AWS keys

If OIDC is not an option yet, the [`examples/basic/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/basic)
snippet uses `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` instead. To move to OIDC later, follow the
[Migrating from static keys](../guides/oidc-setup.md#migrating-from-static-keys)
walkthrough.

## More examples

| Scenario | Path |
| --- | --- |
| Static keys + local chart | [`examples/basic/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/basic) |
| OIDC + Helm repo chart | [`examples/oidc-only/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/oidc-only) |
| OIDC + OCI chart from GHCR | [`examples/oci-chart/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/oci-chart) |
| Several environments, `ACTION=diff` PR comments | [`examples/multi-env/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/multi-env) |
| v1 → v2 line-by-line migration diff | [`examples/migration-v1-to-v2/`](https://github.com/yves-vogl/aws-eks-helm-deploy/tree/main/examples/migration-v1-to-v2) |

The `bitbucket-pipelines.yml` files in `examples/` are validated against the Bitbucket
pipelines schema in CI. They may reference an older image tag; use the current tag from this page.

## Variables

See the [variable reference](../reference/variables.md). Note that `CLUSTER_NAME`, `CHART` and
`RELEASE_NAME` are validated when the action starts, so the generated reference shows them as
optional.

## Verifying releases

The `cosign verify` and `cosign verify-attestation` commands are in
[RELEASING.md](https://github.com/yves-vogl/aws-eks-helm-deploy/blob/main/RELEASING.md#5-verifying-an-image).
