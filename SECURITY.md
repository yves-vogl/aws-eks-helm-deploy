# Security Policy

## Supported versions

| Version | Supported              |
|---------|------------------------|
| 3.x     | Yes (developed on `main`) |
| 2.x     | Frozen at v2.1.0, the last Helm 3 build. No further releases; migrate to 3.x. |
| 1.x     | **Not maintained.** Frozen at v1.3.0 on Docker Hub. No security or bug fixes; please migrate. |

## Reporting a vulnerability

**Please do not open a public issue for security findings.** GitHub Private Vulnerability Reporting is the canonical disclosure channel for this repository.

To report a vulnerability:

1. Go to the [Security tab](https://github.com/yves-vogl/aws-eks-helm-deploy/security) of this repository.
2. Click **Report a vulnerability** (direct link: [Report a vulnerability](https://github.com/yves-vogl/aws-eks-helm-deploy/security/advisories/new)).
3. Provide the details (affected version, reproduction steps, impact assessment, proposed mitigation if known).

The maintainer will acknowledge receipt within 5 working days and provide an initial assessment within 14 days.

## Disclosure timeline

We follow a coordinated disclosure model:

- **Day 0:** report received, acknowledgement sent.
- **Day 0–14:** triage, severity assessment, reproducer confirmation.
- **Day 14–60:** patch development and testing in a private branch.
- **Day 60–90:** coordinated disclosure window. Reporter is informed of the fix timeline and credited (unless they request otherwise).
- **Day 90 (max):** public disclosure via [GitHub Security Advisory](https://github.com/yves-vogl/aws-eks-helm-deploy/security/advisories), CHANGELOG.md entry, and patch release.

If the issue is being actively exploited in the wild, the disclosure window collapses to "as fast as a fix can be safely shipped."

## Scope

In scope:

- The Pipe runtime image published to GHCR (`ghcr.io/yves-vogl/aws-eks-helm-deploy`) for the supported versions.
- The source code in `src/aws_eks_helm_deploy/`, the `Dockerfile`, and CI/CD workflows under `.github/workflows/`.
- Documented configuration interfaces (environment variables, `pipe.yml`).
- The build supply chain (`pyproject.toml`, `uv.lock`, `Dockerfile` base-image pins, helm/helm-diff version pins).

Out of scope:

- The v1.x image on Docker Hub (frozen and not maintained).
- Vulnerabilities in upstream Helm, Kubernetes, or AWS services themselves (please report to their respective security teams).
- Consumer misconfiguration (e.g. overly permissive IAM policies on the consumer side).
- Findings that require physical access to a developer's machine.

## Automated checks

These checks run in this repository and may catch an issue before a report is needed:

- **pip-audit** on every PR, through `scripts/pip-audit-with-stale-check.sh`, which also flags stale suppressions. The same script is a pre-push hook.
- **gitleaks** as a local pre-commit hook.
- **CodeQL** on pushes and PRs, and weekly.
- **OpenSSF Scorecard**, weekly.
- **Trivy** on the built image and the Dockerfile on every PR, and a daily rescan of the published `:latest` and current-major images. Findings go to code scanning, and CRITICAL or HIGH findings open a deduplicated issue.
- **cosign** keyless signatures, SPDX and CycloneDX SBOM attestations, and GitHub build provenance on every release. See [RELEASING.md](RELEASING.md) for the verification commands.
- **cosign-verify**, a PR check that verifies the signature and SBOM attestations of the latest published image.
- **Dependabot** for the `uv`, `docker` and `github-actions` ecosystems, weekly, with auto-merge once required checks pass.

If your finding is something one of these should have caught, say so in the report.

## Acknowledgements

Security researchers who report valid issues will be credited in the GitHub Security Advisory and the CHANGELOG.md patch entry (unless they request anonymity).
