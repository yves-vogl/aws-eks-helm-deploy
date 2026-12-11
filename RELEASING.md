# Releasing

Releases are driven by [release-please](https://github.com/googleapis/release-please) and
Conventional Commits. Nobody edits version numbers or `CHANGELOG.md` by hand.

## 1. Write Conventional Commits

Every commit that lands on `main` needs a [Conventional Commits](https://www.conventionalcommits.org/)
subject. release-please reads them to choose the next version:

| Commit | Effect |
| --- | --- |
| `fix: ...` | patch release |
| `feat: ...` | minor release |
| `feat!: ...` or a `BREAKING CHANGE:` footer | major release |
| `docs:`, `chore:`, `test:`, `refactor:`, `ci:` | no release on their own |

Dependabot is configured so that Python dependency bumps use `chore` and base-image bumps use
`fix`; a base-image bump therefore produces a patch release with a freshly scanned image.

## 2. The release PR

On every push to `main`, `.github/workflows/release-please.yml` opens or updates a single
release PR. The PR bumps the version in `pyproject.toml`, in the project entry of `uv.lock`
and in the `image:` line of `pipe.yml`, and adds the new section to `CHANGELOG.md`. The
version state is kept in `.release-please-manifest.json`; the configuration is
`.release-please-config.json`.

release-please opens and updates the PR with `GITHUB_TOKEN`, and GitHub does not start
workflows for events caused by that token. The required checks therefore do not run on the
release PR by themselves. To run them, close and reopen the PR as a maintainer:

```bash
gh pr close <number> --repo yves-vogl/aws-eks-helm-deploy
gh pr reopen <number> --repo yves-vogl/aws-eks-helm-deploy
```

Repeat this after every push to `main` that updates the release PR.

Review the generated changelog. Merging is a maintainer decision; contributors should not
merge the release PR.

## 3. What the merge triggers

Merging the release PR makes release-please push the tag `vX.Y.Z` and create the GitHub
release as a draft (`draft` and `force-tag-creation` in `.release-please-config.json`).
The repository uses immutable releases: once a release is published, GitHub rejects new
assets and the tag cannot move, so the assets have to be attached while the release is a
draft.

Tags created with `GITHUB_TOKEN` do not start other workflows, so the `publish` job in
`release-please.yml` calls `.github/workflows/release.yml` directly (`workflow_call`) with
that tag. `release.yml` then:

1. builds `linux/amd64` on `ubuntu-24.04` and `linux/arm64` on `ubuntu-24.04-arm` and pushes each image by digest to `ghcr.io/yves-vogl/aws-eks-helm-deploy`;
2. assembles the multi-arch manifest and tags it `X.Y.Z`, `X` (the major) and `latest`;
3. signs the manifest with cosign (keyless);
4. generates SPDX and CycloneDX SBOMs and attaches them as cosign attestations;
5. attaches GitHub build provenance (`actions/attest-build-provenance`);
6. uploads the SBOM files to the draft release, adds the verification commands to its notes and publishes it;
7. runs a cold-start benchmark against the published image.

The docs workflow (`docs.yml`) deploys `main` with `mike` under the current major version
(read from `.release-please-manifest.json`) and moves the `latest` alias.

Because the build is called from `release-please.yml`, the signing identity is
`.../release.yml@refs/heads/main` and not a tag ref. The verification commands below match
the repository prefix, so they work for both.

## 4. Re-releasing an existing tag

If `release.yml` failed or an image has to be rebuilt, run the workflow manually against the
existing tag:

```bash
gh workflow run release.yml --repo yves-vogl/aws-eks-helm-deploy -f tag=vX.Y.Z
```

The workflow checks out that tag, rebuilds, and re-applies the image tags, signatures and
attestations. A published release is immutable, so its assets and notes stay as they are;
the workflow logs a notice instead of uploading. A tag push of `v*` also starts
`release.yml`.

## 5. Verifying an image

Use cosign 3.x. Both flags are required. The identity regexp and issuer are the ones
`.github/workflows/cosign-verify.yml` uses:

```bash
IMAGE=ghcr.io/yves-vogl/aws-eks-helm-deploy:X.Y.Z   # or @sha256:<digest>

cosign verify \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$IMAGE"

cosign verify-attestation --type spdxjson \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$IMAGE" > /dev/null

cosign verify-attestation --type cyclonedx \
  --certificate-identity-regexp '^https://github.com/yves-vogl/aws-eks-helm-deploy/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "$IMAGE" > /dev/null

gh attestation verify "oci://$IMAGE" --owner yves-vogl
```

The `cosign-verify` workflow runs the first three checks against `:latest` on every pull
request.
