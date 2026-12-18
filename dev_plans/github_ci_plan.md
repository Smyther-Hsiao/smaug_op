# Plan: GitHub Actions CI for smaug_public (modeled on Yoke)

## Goal

Add a GitHub CI setup to `smaug_public` (branch `smaug_ci`) like Yoke's
`.github/`: install, test with coverage, report coverage to Coveralls the
way Yoke does, lint with ruff, and build the docs.

## What Yoke does (reference)

- `Yoke/.github/workflows/yoke_install_test_lint.yml`: runs on push/PR to
  `main`, on ubuntu-latest. It installs the package, then runs
  `pytest -v --cov-config=pyproject.toml --cov-report=lcov:./coverage/lcov.info
  --cov=yoke -Werror`, then `coverallsapp/github-action@v1`, which uploads
  `./coverage/lcov.info` using the default `GITHUB_TOKEN`. After that comes a
  non-blocking `ruff check` / `ruff check --preview` / `ruff format --check`
  over the whole repo, plus blocking ruff steps for each directory that is
  already clean.
- `Yoke/.github/workflows/docbuild.yml`: a Sphinx build on push/PR. On pushes
  to `main` it deploys to `gh-pages` with `peaceiris/actions-gh-pages@v3`.
- `Yoke/.github/ISSUE_TEMPLATE/`: `code-change-idea.md`, `other.md`, and
  `config.yml`, which turns off blank issues.
- `Yoke/pyproject.toml`: a `test` extra (`pytest`, `pytest-cov`, `coverage`)
  and `[tool.coverage.*]` config, including the `pragma: no cover` and
  `if __name__ == "__main__":` exclusions.
- `Yoke/README.md`: a Coveralls badge and an Actions badge.

## Current state of smaug_public (verified locally)

- No `.github/` directory. The remote is `git@github.com:hickmank/smaug.git`.
- Python `>=3.13,<3.14`. Build backend is `uv_build`. `uv.lock` is gitignored.
  `[tool.uv] environments` is limited to linux x86_64, which is fine for
  ubuntu-latest.
- `pytest-cov` is **not** a dependency and not installed in `.venv`.
- Tests: `pytest` from the repo root collects `tests/` and
  `smaug_bridge/tests/`. Result: 184 passed, 1 skipped, ~9 s.
- `-Werror` (as Yoke uses) **fails**: 11 collection errors, from the torch
  `FutureWarning` that `torch.jit.script` is deprecated. If that warning is
  filtered out, 13 tests still fail on real `ResourceWarning: unclosed file`
  leaks (for example in `tests/test_bo_health.py` and
  `tests/test_bo_diagnostics_persistence.py`).
- Ruff: 309 errors repo-wide, and 29 files need reformatting. Clean for
  `ruff check` (non-preview): `src/smaug/cli.py`, `src/smaug/toolpack.py`,
  `src/smaug/orchestrator/`, `smaug_bridge/`, `deploy_bridge.py`. Almost
  nothing is clean for `ruff format --check`.
- Docs: Sphinx with `myst_parser` and `sphinx_rtd_theme` in `docs/conf.py`.
  The docs import `smaug` for autodoc. Sphinx is not in the project deps.

## Files to add or change

1. **New** `.github/workflows/smaug_install_test_lint.yml`. A single job on
   push/PR to `main`, on ubuntu-latest:
   - `actions/checkout@v4`, then `actions/setup-python@v5` with Python 3.13.
   - Install CPU-only torch first
     (`pip install torch --index-url https://download.pytorch.org/whl/cpu`).
     This avoids pulling the ~3 GB of CUDA wheels. Then run
     `pip install -e ".[test]"`. The editable install keeps coverage paths
     under `src/smaug/...`, so Coveralls can match them to repo files.
   - Test step, matching Yoke except for `-Werror` (see Decisions below):
     `pytest -v --cov-config=pyproject.toml
     --cov-report=lcov:./coverage/lcov.info --cov=smaug`
   - Coveralls upload with `coverallsapp/github-action`, reading
     `./coverage/lcov.info`. Same mechanism as Yoke. See Decisions below on
     the v1 vs v2 version.
   - Lint the whole repo (`ruff check`, `ruff check --preview`,
     `ruff format --check --diff`) with `continue-on-error: true`, as Yoke
     does.
   - A blocking `ruff check` step over the paths that are already clean
     (listed above), to stop regressions there. Format and preview checks
     are left out because those paths don't pass them yet.
2. **New** `.github/workflows/docbuild.yml`. Same shape as Yoke's: install
   CPU torch, the package, and the `docs` extra. Run
   `sphinx-build -b html docs docs/_build/html`, and on pushes to `main`
   deploy that folder to `gh-pages` with `peaceiris/actions-gh-pages@v3`.
3. **New** `.github/ISSUE_TEMPLATE/{code-change-idea.md,other.md,config.yml}`,
   copied from Yoke unchanged. The files contain nothing Yoke-specific.
4. **Edit** `pyproject.toml`. Add only these:
   ```toml
   [project.optional-dependencies]
   test = ["pytest-cov", "coverage"]
   docs = ["sphinx", "sphinx-rtd-theme", "myst-parser"]

   # Allow exclusion of specific lines in coverage report
   [tool.coverage.run]
   source = ["src"]

   [tool.coverage.report]
   exclude_lines = [
     "pragma: no cover",
     "if __name__ == .__main__.:",
   ]
   ```
   `pytest` and `ruff` are already main dependencies, so they are not
   repeated. These are new (optional) dependencies, and adding them needs
   your approval.
5. **Edit** `README.md`. Add Coveralls and Actions badges under the title,
   pointing at `hickmank/smaug`, as Yoke's README does.

## Decisions (defaults chosen; tell me if you want otherwise)

- **No `-Werror`.** Yoke uses it, but here it would fail on a third-party
  torch deprecation and on real unclosed-file leaks in the tests. Fixing
  those leaks is out of scope, so they are listed as a follow-up. The
  alternative is `-W error` plus an ignore filter for the torch warning, but
  that only works once the leaks are fixed.
- **Coveralls action version.** Yoke pins `@v1`, which is deprecated and
  runs on an old Node runtime. I'll use `@v2` with
  `file: ./coverage/lcov.info` and the default `GITHUB_TOKEN`. Same
  reporting path, current action. Say if you want `@v1` for exact parity.
- **Python version.** Only 3.13, since `requires-python` pins `<3.14`. No
  matrix.
- **Coverage scope.** `--cov=smaug`, mirroring `--cov=yoke`. `smaug_bridge`
  is mostly exercised through subprocesses, so measuring it would add little.

## Things you must do on GitHub (I can't)

- Enable the repo on coveralls.io, or no coverage will show up.
- For docs deploys: allow Actions write permission and set Pages to serve
  from `gh-pages`.

## Verification

- Parse both workflow YAML files with PyYAML from `.venv` to catch syntax
  errors.
- Run the CI test command locally with `smaug_public/.venv/bin/python`. This
  needs `pytest-cov` in `.venv`, and **installing it needs your approval**.
  Then confirm that `coverage/lcov.info` is written and has `SF:` paths under
  `src/smaug/`.
- Run the blocking `ruff check` step locally to confirm it passes.
- Not verifiable locally: the actual GitHub Actions run, the Coveralls
  upload, the CPU-torch install on ubuntu, and the docs build (Sphinx isn't
  installed in `.venv`). I'll say so in the summary.

## Follow-ups (out of scope, not fixing)

- Fix the unclosed-file leaks in the tests so `-Werror` can be enabled.
- Clean up ruff/format debt so more paths can get blocking lint steps.
- `coverage/` (lcov output) may need adding to `.gitignore`. I'll add it
  only if you want.
