# GitHub settings to switch on (one-time, repo admin)

These can't be set from files in the repo. In **Settings**:

1. **Branches → Add branch ruleset** for `main`:
   - Require a pull request before merging (1 approval).
   - Require status checks to pass: `Backend tests and audit`, `Backend image builds`,
     `Mobile type-check and audit`, `Secret scan`.
   - Block force pushes and deletions.
2. **Code security**:
   - **Dependabot** alerts and security updates: off. Dependency updates are done by
     hand; `pip-audit` and `npm audit` in CI fail the build on known vulnerabilities.
   - **Secret scanning** and **Push protection**: on.
3. **Actions → General**: workflow permissions "Read repository contents" (the CI
   workflow asks only for `contents: read`).

What runs on every PR (`.github/workflows/ci.yml`): backend pyflakes, `pip-audit`, the
pytest suite against MongoDB 7, a Docker image build that must run as non-root, mobile
`tsc --noEmit` and `npm audit --omit=dev --audit-level=high`, and a gitleaks secret scan.
Dependencies are updated by hand. Mobile packages pinned by Expo (react, react-native,
expo-*, native modules) must be upgraded together with `npx expo install --fix`, not one
by one; check with `npx expo install --check` and an `npx expo export` build.
