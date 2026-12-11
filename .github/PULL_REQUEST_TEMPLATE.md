## Summary

<!-- 1-3 sentences: what changed and why. -->

## Linked issue

<!-- Closes #N, Related-to #N — or "N/A" for trivial changes. -->

## Type of change

<!-- Pick one and delete the others. -->

- [ ] `feat`: new capability
- [ ] `fix`: bug fix
- [ ] `docs`: documentation only
- [ ] `chore`: maintenance (no release-affecting change)
- [ ] `refactor`: internal restructuring, no behaviour change
- [ ] `test`: tests only
- [ ] `breaking-change`: contract change requiring `feat!:` or `BREAKING CHANGE:` footer

## Merge checklist

- [ ] The commits are signed.
- [ ] Tests added or updated where applicable (`tests/unit`, `tests/integration`,
      `tests/acceptance` as relevant).
- [ ] `make unit` exits 0 (100% line and branch coverage; the `unit-coverage` CI
      job also runs `tests/structural`).
- [ ] `make type-check` exits 0.
- [ ] `make lint` exits 0.
- [ ] Docs updated (`docs/`, `CHANGELOG.md` via release-please, `README.md` if
      user-facing).
- [ ] ADR added under `docs/adr/` if this PR makes an architectural decision.
- [ ] The merge commit subject is a Conventional Commit, so release-please can
      generate the changelog entry; for a breaking change use `feat!:` or add a
      `BREAKING CHANGE:` footer.
- [ ] No `--no-verify` was used in any commit.
- [ ] No AI co-author attribution in commit messages (project policy).
- [ ] If touching `.github/workflows/*.yml`: every `uses:` line is pinned to a
      40-char SHA digest (no `@v{N}` tags, no `@main`/`@latest`).
- [ ] If touching the release pipeline: structural tests in `tests/structural/`
      are green.

## ADR Reference

<!-- If an ADR was created or referenced: docs/adr/NNNN-*.md. Otherwise delete. -->

## Documentation Updates

<!-- What docs changed? README, CHANGELOG (auto via release-please), guides, etc. -->

## Notes for reviewers

<!-- Tricky logic, security boundary, performance risk, deferred follow-ups. -->
