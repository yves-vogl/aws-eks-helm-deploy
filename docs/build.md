# Building the image locally

This page is for contributors. It is not part of the published docs site.

## Simple build

```bash
docker build -t aws-eks-helm-deploy:dev .
```

This is the command `tests/acceptance/conftest.py` uses for the acceptance tier. It
builds for the host architecture. The Dockerfile compiles `helm`, `cosign` and the
`helm-diff` plugin from source in a Go stage with `GOARCH=${TARGETARCH}`, so a build on an
Apple Silicon machine produces an `arm64` image.

## Build with OCI annotations

To attach `org.opencontainers.image.*` metadata to the image manifest instead of the image
config, use `buildx` (Docker 27 or newer):

```bash
docker buildx build \
  --platform linux/amd64 \
  --annotation "manifest:org.opencontainers.image.source=https://github.com/yves-vogl/aws-eks-helm-deploy" \
  --annotation "manifest:org.opencontainers.image.revision=$(git rev-parse HEAD)" \
  --annotation "manifest:org.opencontainers.image.licenses=Apache-2.0" \
  --annotation "manifest:org.opencontainers.image.title=AWS EKS Helm Deploy" \
  --load \
  -t aws-eks-helm-deploy:dev \
  .

docker buildx imagetools inspect aws-eks-helm-deploy:dev
```

The Dockerfile deliberately has no `LABEL org.opencontainers.image.*` lines.

## What CI does differently

The release workflow (`.github/workflows/release.yml`) does not use this command. It builds
each platform on a native runner (`linux/amd64` and `linux/arm64`), pushes each image by
digest, assembles the multi-arch manifest with `docker buildx imagetools create`, and then
signs and attests it. `docker/metadata-action` supplies the OCI labels. See
[RELEASING.md](https://github.com/yves-vogl/aws-eks-helm-deploy/blob/main/RELEASING.md).

## Acceptance tests

`tests/acceptance/test_image_smoke.py` checks that the image runs as a non-root user (uid
10001), that `python`, `helm` and the `helm-diff` plugin are reachable, and that the
entrypoint fails cleanly when required variables are missing. It needs Docker:

```bash
make acceptance
```
