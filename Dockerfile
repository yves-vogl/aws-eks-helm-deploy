# syntax=docker/dockerfile:1.7
ARG PYTHON_VERSION=3.13
ARG UV_VERSION=0.11.21
ARG HELM_VERSION=4.2.4
ARG HELM_DIFF_VERSION=3.15.16
ARG COSIGN_VERSION=3.1.6

# Base image digests — pinned for reproducible builds and supply-chain safety.
# Dependabot's `docker` ecosystem (.github/dependabot.yml) keeps these current
# weekly; bumps land as `fix(deps):` commits which release-please reads as a
# patch bump and triggers a fresh image publish.
# Resolve via: docker buildx imagetools inspect <image>:<tag>
ARG PYTHON_BASE_DIGEST=sha256:05b95397cac02b060ff1251afaa78087d92d7034369afbc8eb765631cada8257
# golang:1.27.5-bookworm (buildpack-deps:bookworm-scm base — ships git, so no
# extra apt-get is needed in the go-source-build stage below).
# ghcr.io/astral-sh/uv:${UV_VERSION} multi-arch index digest.
ARG UV_BASE_DIGEST=sha256:ff07b86af50d4d9391d9daf4ff89ce427bc544f9aae87057e69a1cc0aa369946
ARG GOLANG_BASE_DIGEST=sha256:d4287285014a0f2664e06158c254c19ac707abbdc2120e66cf6a5b6b6d29ed8f

# ── Stage 0: uv binary source ────────────────────────────────────────────────
# Named stage required: Docker does not support ARG interpolation in COPY --from
# when referencing an external image directly (only stage names are interpolated).
FROM ghcr.io/astral-sh/uv:${UV_VERSION}@${UV_BASE_DIGEST} AS uv-source

# ── Stage 1: Python dependency builder ───────────────────────────────────────
FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_BASE_DIGEST} AS builder

# Copy uv from the named uv-source stage — ARG-safe and BuildKit-compatible
COPY --from=uv-source /uv /uvx /bin/

WORKDIR /build

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

# --frozen: use locked versions exactly; --no-dev: no dev tools in image
# --no-editable: install the package itself as a wheel (not .pth editable install)
#               so the venv is fully self-contained when COPYd to the runtime stage
# --compile-bytecode: pre-compile .pyc for faster import at runtime
RUN uv sync --frozen --no-dev --no-editable --compile-bytecode

# ── Stage 2: Go toolchain source-build (helm, cosign, helm-diff) ────────────
# The three tools are built from their pinned upstream release tags with a current
# Go toolchain instead of downloading release binaries. Release binaries carry the
# Go stdlib of the day they were cut, so stdlib CVEs fixed later stay in them until
# upstream ships another release. Indirect Go modules with a published fix that
# upstream has not picked up yet are bumped with `go get`, each citing its CVE —
# the Go counterpart of `[tool.uv] override-dependencies` in pyproject.toml.
#
# Supply chain: every module hash is checked against sum.golang.org. The upstream
# tags themselves are not GPG-verified.
FROM golang:1.27.5-bookworm@${GOLANG_BASE_DIGEST} AS go-source-build
ENV CGO_ENABLED=0 \
    GOOS=linux \
    GOFLAGS=-mod=mod
WORKDIR /src

# ---- helm ----
ARG HELM_VERSION
ARG TARGETARCH
RUN git clone --depth 1 --branch "v${HELM_VERSION}" https://github.com/helm/helm.git helm
WORKDIR /src/helm
# helm 4.2.4 is the last 4.2 release; its go.mod pins vulnerable versions of:
#   oras.land/oras-go/v2 v2.6.1  — CVE-2026-50163 (crafted tarball hardlinks), fixed 2.6.2
#   golang.org/x/crypto  v0.54.0 — CVE-2026-56854 (x/crypto/ssh auth bypass), fixed 0.55.0;
#                        0.60.0 is the minimum x/net 0.64.0 accepts
#   golang.org/x/net     v0.56.0 — CVE-2026-78661 / CVE-2026-78669 (html, http2 DoS), fixed 0.62.0;
#                        CVE-2026-97044 (unbounded DNS labels in hostname conversion), fixed 0.64.0
RUN go get oras.land/oras-go/v2@v2.6.2 golang.org/x/crypto@v0.60.0 golang.org/x/net@v0.64.0 \
    && go mod tidy
RUN GOARCH=${TARGETARCH} go build -trimpath \
      -ldflags "-w -s \
        -X helm.sh/helm/v4/internal/version.version=v${HELM_VERSION} \
        -X helm.sh/helm/v4/internal/version.gitCommit=$(git rev-parse HEAD) \
        -X helm.sh/helm/v4/internal/version.gitTreeState=clean" \
      -o /out/helm ./cmd/helm

# ---- cosign ----
WORKDIR /src
ARG COSIGN_VERSION
RUN git clone --depth 1 --branch "v${COSIGN_VERSION}" https://github.com/sigstore/cosign.git cosign
WORKDIR /src/cosign
# cosign 3.1.6 pins vulnerable versions of:
#   github.com/klauspost/compress v1.20.1 — CVE-2026-116591, fixed 1.20.2
#   golang.org/x/net              v0.62.0 — CVE-2026-97044, fixed 0.64.0
RUN go get github.com/klauspost/compress@v1.20.2 golang.org/x/net@v0.64.0 && go mod tidy
# Matches the upstream `cosign:` Makefile target (CGO_ENABLED=0, no
# pivkey/pkcs11 build tags — same feature set as the release binary we
# previously downloaded).
RUN GOARCH=${TARGETARCH} go build -trimpath \
      -ldflags "-buildid= \
        -X sigs.k8s.io/release-utils/version.gitVersion=v${COSIGN_VERSION} \
        -X sigs.k8s.io/release-utils/version.gitCommit=$(git rev-parse HEAD) \
        -X sigs.k8s.io/release-utils/version.gitTreeState=clean" \
      -o /out/cosign ./cmd/cosign

# ---- helm-diff (helm plugin) ----
WORKDIR /src
ARG HELM_DIFF_VERSION
RUN git clone --depth 1 --branch "v${HELM_DIFF_VERSION}" https://github.com/databus23/helm-diff.git helm-diff
WORKDIR /src/helm-diff
# helm-diff 3.15.16 pins a vulnerable version of:
#   golang.org/x/net v0.62.0 — CVE-2026-97044, fixed 0.64.0
RUN go get golang.org/x/net@v0.64.0 && go mod tidy
# Plugin layout mirrors the upstream `make dist` target: plugin.yaml +
# bin/diff under a single `diff/` directory (README/LICENSE omitted — not
# read by Helm's plugin loader).
RUN mkdir -p /out/diff-plugin/bin \
    && cp plugin.yaml /out/diff-plugin/ \
    && GOARCH=${TARGETARCH} go build -trimpath \
         -ldflags "-X github.com/databus23/helm-diff/v3/cmd.Version=${HELM_DIFF_VERSION}" \
         -o /out/diff-plugin/bin/diff .

# ── Stage 3: Runtime image ────────────────────────────────────────────────────
FROM python:${PYTHON_VERSION}-slim-bookworm@${PYTHON_BASE_DIGEST} AS runtime

# System deps: ca-certificates for TLS (git + curl are not needed: helm-diff is built
# from source in the go-source-build stage and copied in below).
#
# `upgrade -y` first: the python slim base is rebuilt on the upstream's cadence,
# not Debian's, so a security fix published between two upstream rebuilds is
# otherwise invisible until the digest moves. libpcre2-8-0 10.42-1 in the
# pinned digest is the case in point — CVE-2026-86145/-89157/-89161, fixed in
# 10.42-1+deb12u1. A blanket upgrade covers that class instead of a per-CVE
# package list. CI builds without a layer cache, so this layer is always fresh.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Non-root user: uid 10001
RUN addgroup --gid 10001 pipe \
    && adduser --uid 10001 --gid 10001 --disabled-password --gecos "" pipe

# Copy the installed venv from builder (includes the package wheel from src/)
COPY --from=builder /build/.venv /opt/venv

# Copy Helm binary, built from source in go-source-build
COPY --from=go-source-build /out/helm /usr/local/bin/helm

# Copy Cosign binary, built from source in go-source-build (ordered after helm)
COPY --from=go-source-build /out/cosign /usr/local/bin/cosign

# Copy helm-diff plugin, built from source in go-source-build.
# Plugin directory name MUST be `diff` (matches `name: "diff"` in plugin.yaml);
# destination is pipe user's HELM_PLUGINS path (NOT /root — see RESEARCH CONTRADICTION 1).
COPY --from=go-source-build /out/diff-plugin /home/pipe/.local/share/helm/plugins/diff

ENV PATH="/opt/venv/bin:${PATH}" \
    HELM_PLUGINS=/home/pipe/.local/share/helm/plugins \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1

USER pipe

# Verify helm-diff is reachable as pipe user — build fails early if plugin-discovery breaks
# (R4-equivalent: catches path/name errors at build time, not at runtime).
RUN helm diff version

WORKDIR /home/pipe

# OCI annotations are attached via 'docker buildx build --annotation manifest:org.opencontainers.image.*=...'
# — see docs/build.md. Do NOT add LABEL org.opencontainers.image.* directives here.

ENTRYPOINT ["python", "-m", "aws_eks_helm_deploy"]
