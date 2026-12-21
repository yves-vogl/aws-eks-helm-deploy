# Changelog

## [3.0.2](https://github.com/yves-vogl/aws-eks-helm-deploy/compare/v3.0.1...v3.0.2) (2026-12-21)


### Bug Fixes

* **ci:** stop the Dependabot auto-merge job from waiting on itself ([#150](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/150)) ([b0e7a75](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/b0e7a75982e94de2b385490f1f484e66084e9b7c))
* generate the EKS token after the chart pull and validate repo chart input ([#158](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/158)) ([906cf64](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/906cf646c54ded9edae5b280d75c92e3339c9859))
* **helm:** let helm stop cleanly on timeouts and SIGTERM ([#153](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/153)) ([ac5c720](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/ac5c72094142984635b21ecb98a6e0ef5093381c))
* **image:** patch golang.org/x/net in helm, cosign and helm-diff (CVE-2026-97044) ([#166](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/166)) ([dfafbb6](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/dfafbb68daf9bb48242643b48edfd73f2219c974))
* **release:** attach SBOMs to a draft release before publishing it ([#148](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/148)) ([e4e57ce](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/e4e57cea3fd89381867c93fd762f8ba85dab649a))
* **release:** drop unused OIDC and attestation permissions from the build job ([#160](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/160)) ([4fac325](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/4fac325215b9f56643fe768b442ef72875503ffd))
* **security:** drop kube overrides from helm's environment and mask Secrets in diff output ([#154](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/154)) ([ad4c0ae](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/ad4c0ae25c3b3482975c32514050189115828f89))
* **settings:** reject DRY_RUN with rollback and split SET like helm ([#159](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/159)) ([28b63cc](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/28b63cc10d798e689ce512edd062b2e9e8a918a7))


### Documentation

* list the 3.0.2 behaviour changes and link the v2 to v3 guide in the nav ([#165](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/165)) ([d77143e](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/d77143ed5ec08f8e62bda28c8ffd6dc23ef0eb23))
* **releasing:** explain how to run CI on the release PR ([#147](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/147)) ([b500953](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/b500953e5a59149a01da70203558ea301d869926))
* warn that SET values are passed as strings ([#151](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/151)) ([2b92758](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/2b9275832a0867b190b09c1fa968c4caea6421b6))

## [3.0.1](https://github.com/yves-vogl/aws-eks-helm-deploy/compare/v3.0.0...v3.0.1) (2026-12-11)


### Bug Fixes

* **chart:** verify the pulled chart digest with cosign before installing it ([#140](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/140)) ([c4324b0](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/c4324b01af6af996f0bd4d38508bc4eb7445e98d)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **ci:** let release-please open release PRs and trigger the release pipeline ([#136](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/136)) ([408a379](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/408a379550b4494ab955ea56c2a36ed8d9955b16)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **cli:** return typed exit codes and log unexpected tracebacks ([#131](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/131)) ([59a3e5e](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/59a3e5edd9ab6948991e28a27cd1c23eb6c264ca)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **deps:** relock for current advisories and catch lockfile drift in CI ([#130](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/130)) ([8b48f4f](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/8b48f4f346a447426525e05bdf3885d3b8608dfe)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **deps:** upgrade gitpython to 3.1.62 for PYSEC-2026-3785..3788 ([#108](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/108)) ([08a368e](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/08a368e054cf371bf53a2ccadd1b7d06f72d005b))
* **helm:** pass WAIT and CREATE_NAMESPACE, fail diff on helm-diff errors ([#138](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/138)) ([7980f19](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/7980f19a89783f63e45db82778881deab6533a3b)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **image:** patch klauspost/compress in the cosign build (CVE-2026-116591) ([#137](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/137)) ([e13dfb9](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/e13dfb9e358950c18ba7807aa6ae2980ab4bf816)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **release:** bump only the image tag in pipe.yml and keep the dev version fallback ([#143](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/143)) ([57a5b63](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/57a5b6378b5fb887610b17b2672d5839ee03bd5c)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **release:** bump the project version in uv.lock with the release ([#146](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/146)) ([9a3be7e](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/9a3be7e0da14a6e7e6529b48e96674c99012f8f0)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **sec:** close pip-audit and trivy-image CVE gate failures ([#102](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/102)) ([c22789b](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/c22789b4fa23193ac85e6d746558162d7b046c37))
* **settings:** validate helm-bound inputs and keep secrets out of subprocesses ([#144](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/144)) ([7b408e1](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/7b408e1a4d535ac089c37599b891df6c1a0e8b1a)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **test:** assert SHA-pin shape, not specific SHA values, in structural tests ([#103](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/103)) ([160bb38](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/160bb382c8bb4f47818ff79b83ffb17282025761))


### Documentation

* correct claims against the code and remove filler ([#141](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/141)) ([0764af3](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/0764af3b0cbc41c090d59c3aec885c9030d66f3c)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)
* **src:** drop internal planning references from comments and docstrings ([#145](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/145)) ([048fd17](https://github.com/yves-vogl/aws-eks-helm-deploy/commit/048fd17c60fec04d9f64e9c43d1c485073899326)), closes [#129](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/129)

## [3.0.0](https://github.com/yves-vogl/aws-eks-helm-deploy/compare/v2.1.0...v3.0.0) (2026-08)

### ⚠ BREAKING CHANGES

* **helm:** The bundled Helm binary jumps from major **v3.18.6 → v4.2.2** ahead of the [Helm v3 EOL on 2026-11-11](https://helm.sh/docs/topics/version_skew/). The pipe's env-var schema and exit-code map are unchanged, but the kstatus-based `watcher` wait strategy in Helm v4 changes the operational characteristics of `SAFE_UPGRADE=true` deploys (different stderr output during readiness, possibly different timing). Consumers should bump to the `:3` floating tag explicitly. The `:2` floating tag stays frozen at the last helm-3 build through 2026-11-11, then sunsets. See [`docs/migration/v2-to-v3.md`](docs/migration/v2-to-v3.md) and [ADR-0010](docs/adr/0010-helm-v4-migration.md) for the full rationale and consumer migration playbook.

### Features

* **helm:** bump bundled Helm from 3.18.6 → 4.2.2 (latest stable, 5 months ahead of Helm v3 EOL). Migrate SAFE_UPGRADE argv tail from `--atomic` to `--rollback-on-failure` (helm v4 canonical; `--atomic` is now a deprecated alias emitting a stderr warning). `SAFE_UPGRADE_DESCRIPTION = "pipe:safe-upgrade"` marker preserved so `RollbackAction` recognises releases tagged by older helm-3 pipe builds. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **deps:** bump bundled Cosign from 2.6.3 → 3.1.1 (latest stable). Surface (`verify`, `sign --yes`, `attest --yes --predicate --type`, `--certificate-identity[-regexp]`, `--certificate-oidc-issuer`) is v3-stable. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **deps:** bump bundled helm-diff plugin from 3.10.0 → 3.15.10 (first plugin release with verified helm-v4 compat). ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))

### Bug Fixes

* **sec:** promote `trivy-image` CI gate from advisory (`continue-on-error: true`) to hard gate. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **sec:** curate `.trivyignore` for the helm 4.2.2 image (Go 1.26.3 toolchain) — 10 Go-stdlib CVE suppressions with full D2 grammar and uniform `expires=2026-12-20`. Includes CVE-2026-27145 (`x509.VerifyHostname` quadratic DoS) plus 9 carried-forward Go-stdlib CVEs that remain applicable against helm 4.2.2's pre-1.26.4 Go toolchain. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **ci:** wire release-please to the dot-prefixed config path `.release-please-config.json` + sync manifest to track the v2.0.0 GA cut. ([#73](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/73))

### Documentation

* **adr:** add **ADR-0010 — Helm v3 → v4 migration before EOL** documenting the migrate-vs-accept-risk decision, considered options, outcome, and CI confirmation gates. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **migration:** add `docs/migration/v2-to-v3.md` consumer-facing playbook — breaking changes at a glance, kstatus-wait deep-dive, `:3` / `:2` tag policy through 2026-11-11, quick migration checklist, August launch timeline. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **readme:** add v3.0.0-launch preview banner above the v2 status block. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **contributing:** document the August 2026 release lock for v3.0.0 — Release PR carries the `release-blocker:august-2026` label; maintainer-only merge after the launch window. ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))

### Continuous Integration

* **ci:** the integration test (`test_helm_version_in_cluster`) now asserts helm v4.x; the structural ADR-count test moves to 10 (covering ADR-0010). ([#71](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/71))
* **ci:** hoist workflow GITHUB_TOKEN write scopes to job level per OpenSSF Scorecard `TokenPermissionsID` best practice — workflow-level perms now read-only across codeql.yml, dependabot-auto-merge.yml, docs.yml, release-please.yml, release.yml, security-rescan.yml. Pitfall #1 (id-token only minted in release.yml) preserved at job level. ([#80](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/80))
* **ci:** drop release-please `bootstrap-sha` + `release-as` one-shot fields after the v3.0.0 GA — release-please resumes standard commit-walking for v3.0.1+. ([#75](https://github.com/yves-vogl/aws-eks-helm-deploy/issues/75))

### Dependencies (post-v2.1.0 carry-forward into v3)

* **deps:** force `requests >= 2.33.0` via `[tool.uv].override-dependencies` to close [Dependabot alert #1](https://github.com/yves-vogl/aws-eks-helm-deploy/security/dependabot/1) — GHSA-gc5v-m9x4-r6x2 / CVE-2026-25645 (Insecure Temp File Reuse in `extract_zipped_paths()`). uv resolved to 2.34.2. ([#83](https://github.com/yves-vogl/aws-eks-helm-deploy/pull/83))

## [2.1.0](https://github.com/yves-vogl/aws-eks-helm-deploy/releases/tag/v2.1.0) (2026-06-24)

Maintenance release on the v2.x line, ahead of the [Helm v3 EOL on 2026-11-11](https://helm.sh/docs/topics/version_skew/). Final published v2.x patch — the `:2` floating tag is frozen here through Helm v3 EOL.

### Features

* **helm:** bump bundled Helm from 3.18.6 → 3.21.1 (latest 3.x patch).
* **deps:** bump bundled helm-diff plugin from 3.10.0 → 3.15.10.
* **deps:** bump bundled `uv` from 0.11.21 → 0.11.24.
* **deps:** advance Python `boto3` / `botocore` / `boto3-stubs` / `coverage` / `ruff` / `pymdown-extensions` to the latest within their current major lines.

### Stays unchanged

Cosign at 2.6.3 (already latest 2.x). Pipe public surface — env-var schema, exit-code map, structured-log shape, action verbs, chart-source URI schemes, SAFE_UPGRADE argv tail — all unchanged.

## [2.0.0](https://github.com/yves-vogl/aws-eks-helm-deploy/releases/tag/v2.0.0) (2026-06-23)

Initial v2 GA release on GHCR. v1.x is frozen at v1.3.0 on Docker Hub. See the [v2.0.0 GitHub Release](https://github.com/yves-vogl/aws-eks-helm-deploy/releases/tag/v2.0.0) for the full v2.0.0 changelog — instated before this CHANGELOG.md came under release-please management.

---

## v1.x history (Docker Hub, frozen)

Note: version releases in the 0.x.y range may introduce breaking changes.

## 1.3.0

- minor: Upgrading all dependencies to the latest stable version

## 1.2.1

- patch: Add helm timeout configurable #15

## 1.2.0

- minor: Support for create_namespace

## 1.1.0

- minor: Upgrade of dependencies. Do not require local Chart.yml

## 1.0.2

- patch: Add support for --wait

## 1.0.1

- patch: Changed to match contribution requirements

## 1.0.0

- major: Initial release
