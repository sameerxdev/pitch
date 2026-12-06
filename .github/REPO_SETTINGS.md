# GitHub settings to switch on (one-time, repo admin)

These can't be set from files in the repo. In **Settings**:

1. **Branches → Add branch ruleset** for `main`:
   - Require a pull request before merging (1 approval).
   - Require status checks to pass: `Backend tests and audit`, `Backend image builds`,
     `Mobile type-check and audit`, `Secret scan`.
   - Block force pushes and deletions.
2. **Code security**:
   - Dependency graph, **Dependabot alerts** and **Dependabot security updates**: on.
   - **Secret scanning** and **Push protection**: on.
3. **Actions → General**: workflow permissions "Read repository contents" (the CI
   workflow asks only for `contents: read`).

What runs on every PR (`.github/workflows/ci.yml`): backend pyflakes, `pip-audit`, the
pytest suite against MongoDB 7, a Docker image build that must run as non-root, mobile
`tsc --noEmit` and `npm audit --omit=dev --audit-level=high`, and a gitleaks secret scan.
Dependabot (`.github/dependabot.yml`) opens weekly update PRs for pip, npm, the Docker
base images and the GitHub Actions themselves.
