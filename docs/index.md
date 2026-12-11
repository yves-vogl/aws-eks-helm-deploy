# aws-eks-helm-deploy

A Bitbucket Pipelines pipe that deploys Helm charts to Amazon EKS. It authenticates to AWS
(Bitbucket OIDC or static keys), builds a kubeconfig, and runs `helm upgrade --install`,
`helm diff upgrade` or `helm rollback`. v3.x is the active line; v2.x and v1.x are frozen.

## Where to next

- [Quickstart](quickstart/overview.md): a minimal pipeline step using OIDC.
- [Variable reference](reference/variables.md): generated from the settings model on every docs build.
- [OIDC setup guide](guides/oidc-setup.md): AWS identity provider and IAM trust policy.
- [Migration v2 to v3](migration/v2-to-v3.md): Helm 4 and cosign 3, tag policy.
- [Migration v1 to v2](migration/v1-to-v2.md): read this when upgrading from `yvogl/aws-eks-helm-deploy:1.x`.
- [ADRs](adr/index.md): architecture decision records.

## Versions

The site is versioned with [mike](https://github.com/jimporter/mike). `latest` points to the
current major, which the docs workflow reads from the release-please manifest.

## Supply chain

Release images are signed with cosign (keyless) and carry SPDX and CycloneDX SBOM
attestations and GitHub build provenance. The verification commands are in
[RELEASING.md](https://github.com/yves-vogl/aws-eks-helm-deploy/blob/main/RELEASING.md#5-verifying-an-image).
For reporting vulnerabilities, see
[SECURITY.md](https://github.com/yves-vogl/aws-eks-helm-deploy/blob/main/SECURITY.md).
