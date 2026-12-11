# Contributing to aws-eks-helm-deploy

Thanks for considering a contribution. This project is a Bitbucket Pipelines pipe that deploys Helm charts to AWS EKS. The active line is v3; v2 and v1 are frozen.

## How to file an issue

- **Bugs:** open a [GitHub issue](https://github.com/yves-vogl/aws-eks-helm-deploy/issues) with the pipe version, your pipeline snippet (secrets removed), what failed and the logs (credentials removed).
- **Feature requests:** open an issue describing the use case before sending a PR. Small fixes can skip this, but anything that changes the environment-variable contract should be discussed first.
- **Security vulnerabilities:** do not open a public issue. Use [GitHub private vulnerability reporting](https://github.com/yves-vogl/aws-eks-helm-deploy/security) and see [SECURITY.md](SECURITY.md).

## How to submit a pull request

1. Fork the repository and branch from `main`.
2. Run `make bootstrap` (installs `uv` if missing, runs `uv sync --all-extras` and installs the pre-commit hooks).
3. Make your change. Keep the diff to one concern.
4. Run the checks locally:
   - `make lint`: `ruff check` and `ruff format --check`
   - `make type-check`: `mypy --strict src`
   - `make unit`: `pytest` with the 100% line and branch coverage gate
   - `make integration`: helm and `kind` smoke tests (needs `kind` and `helm` on the PATH)
   - `make acceptance`: image smoke tests (needs Docker)
5. Run `uv run pre-commit run --all-files` and `uv run pre-commit run --hook-stage pre-push --all-files`.
6. Write commit messages as [Conventional Commits](https://www.conventionalcommits.org/): `feat(scope): ...`, `fix(scope): ...`, `docs(scope): ...`, `chore(scope): ...`. release-please derives versions and the changelog from them (see [RELEASING.md](RELEASING.md)).
7. Sign your commits (`commit.gpgsign=true`); `main` requires signed commits.
8. Open the PR against `main` and fill in the template.
9. CI must pass. Review is requested from the code owner automatically.

## CVE suppressions in `.trivyignore`

If a Trivy CRITICAL or HIGH finding is unfixable (e.g., the fix is gated on an upstream library release), you can suppress it in `.trivyignore` — but every suppression must declare an expiry, rationale, and reviewer:

```
CVE-XXXX-NNNNN  # expires=YYYY-MM-DD rationale="<short why>" reviewer=<github-handle>
```

Rules enforced by `scripts/trivyignore-check.sh` in CI:
- `expires=YYYY-MM-DD` must be in the future AND within 180 days of today.
- `rationale="…"` must be non-empty.
- `reviewer=<github-handle>` identifies the maintainer responsible for the next review.

An expired suppression fails the check. Remove a suppression as soon as the upstream fix is available.

## What to expect from the maintainer

- A first response to issues and PRs within 5 working days.
- If a PR does not follow these conventions, you get specific feedback rather than a silent close.
- Larger changes may need an [ADR](docs/adr/index.md) first. The maintainer will say so.

## Releases

release-please keeps one release PR open on `main` and only the maintainer merges it. Contributors should not merge it. The release flow is described in [RELEASING.md](RELEASING.md).

The `:2` image line is frozen at v2.1.0, the last Helm 3 build. New work goes to v3.

## What gets rejected

- PRs that change behavior without tests, or that lower the coverage gate.
- PRs that bundle unrelated changes ("while I was in there I also refactored X").
- PRs that add a dependency without explaining why an existing one cannot do the job, or that reimplement something a maintained tool already does.
- PRs that add AI co-author attribution to commits.
- PRs that disable pre-commit hooks or use `--no-verify`.

## Project structure

- `src/aws_eks_helm_deploy/`: Python sources
- `tests/unit/`, `tests/integration/`, `tests/acceptance/`: the three test tiers; `make unit` runs the unit tier
- `tests/structural/`: checks on workflows, configuration and docs
- `docs/`: documentation (mkdocs); `docs/reference/variables.md` is generated from `settings.py` by `scripts/generate-variables-doc.py`
- `Dockerfile`: multi-stage build of the runtime image

## License

By contributing, you agree to license your contribution under the Apache License 2.0.
