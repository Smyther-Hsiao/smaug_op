# Plan: CI follow-ups (Werror, ruff debt, Sphinx warnings)

## Goal

Make the GitHub CI added in `.github/workflows/` (see `github_ci_plan.md`)
strict. That covers three things:

1. Run pytest with warnings as errors, as Yoke does.
2. Make the ruff lint steps blocking for the whole repo.
3. Build the docs with Sphinx warnings as errors.

Each part below is independent and can land as its own PR. The order is
cheapest first.

All counts and locations were measured on `smaug_ci` at commit `71a960c`,
using `smaug_public/.venv`.

---

## Part 1: enable warnings-as-errors in pytest

### Current state

Running `pytest -W error` fails for two reasons:

- **Third-party torch deprecation, which we cannot fix.**
  `FutureWarning: torch.jit.script is deprecated` is raised when botorch is
  imported. It comes from inside `linear_operator`
  (`linear_operator/utils/linear_cg.py:17` and
  `linear_operator/utils/contour_integral_quad.py:9`). It causes 11 errors at
  collection time.
- **Unclosed files in our tests, which we should fix.** Once the torch warning
  is filtered out, 13 tests still fail on
  `ResourceWarning: unclosed file`, which pytest reports as
  `PytestUnraisableExceptionWarning`. Every failure traces back to a
  `json.dump(obj, open(path, "w"))` call that never closes its file handle:
  - `tests/test_bo_health.py:40,42,44,46`, in the `_write_run` helper. This
    is the cause of 12 failures.
  - `tests/test_bo_diagnostics_persistence.py:~184`, in
    `test_resume_generation_continuity_from_existing_file`. This is the cause
    of 1 failure.

A grep found no other `json.dump(..., open(...))` or bare
`open(...).read/write` patterns in `src/`, `tests/`, `smaug_bridge/`, or
`deploy_bridge.py`.

### Steps

1. Replace each leaking call with a `with open(...) as f: json.dump(obj, f)`
   block, or with `Path(...).write_text(json.dumps(obj))`.
2. In `pyproject.toml`, add a pytest config that turns warnings into errors
   and ignores only the upstream torch warning. The ignore is narrow, so any
   new warning still fails:
   ```toml
   [tool.pytest.ini_options]
   filterwarnings = [
       "error",
       # Upstream: linear_operator calls torch.jit.script at import time.
       "ignore:`torch.jit.script` is deprecated:FutureWarning",
   ]
   ```
   Putting this in `pyproject.toml` applies it locally too. The alternative
   is to put `-W` flags only on the CI command line. Decide which during
   review.
3. If the filter stays CI-only, add `-Werror` (plus the ignore) to the
   pytest step in `smaug_install_test_lint.yml`.
4. Revisit the ignore when botorch, gpytorch, or linear_operator drop
   `torch.jit.script`.

### Verification

- `pytest` passes with the filters in place: 184 passed, 1 skipped.
- Temporarily reintroduce a leak and check that pytest fails.

---

## Part 2: clear the ruff debt and make linting blocking

### Current state

- `ruff check`: 309 errors. About 286 are in `tests/` and about 23 in
  `src/` and `docs/`. `ruff check --preview` adds a few more. The most
  common rules:
  - `ANN001` (83), `ANN201` (72), `ANN202` (30), `ANN003` (8),
    `ANN204` (4), `ANN401` (1): missing type annotations, almost all in
    tests.
  - `D103` (60), `D102` (14): missing docstrings, almost all in tests.
  - `D205` (9), `D209` (9), `D412` (1): docstring formatting.
  - `F401` (8): unused imports. `E501` (4), `W292` (2), `E402` (1).
  - 20 errors are auto-fixable with `--fix`. 84 more can be fixed with
    `--unsafe-fixes`, which need review.
- Errors by area: `src/smaug/agents` 13, `src/smaug/reporting` 8,
  `src/smaug/tools` 1 (missing newline at end of `tools/__init__.py`),
  `docs/conf.py` 1 (unused `types` import), `tests` 286. With `--preview`,
  `src/smaug/orchestrator` has 2 and `src/smaug/toolpack.py` has 1.
- `ruff format --check`: 29 files would be reformatted, across `src/`,
  `tests/`, `smaug_bridge/`, and `deploy_bridge.py`.
- Already blocking in CI (`ruff check` only): `src/smaug/cli.py`,
  `src/smaug/toolpack.py`, `src/smaug/orchestrator`, `smaug_bridge`,
  `deploy_bridge.py`.

### Steps

Each step should be a separate commit, so the reformat doesn't hide real
changes.

1. **Format commit.** Run `ruff format .`. Formatting only, so it is easy to
   review as a single pass. Record it in `.git-blame-ignore-revs`, if we
   want `git blame` to skip that commit.
2. **Safe auto-fixes.** Run `ruff check --fix .` and review the diff.
3. **Source fixes by hand**: `src/smaug/agents`, `src/smaug/reporting`,
   `src/smaug/tools`, `docs/conf.py`, plus the preview-only findings in
   `orchestrator` and `toolpack.py`. As each directory reaches zero errors,
   add it to the blocking "Lint clean paths" CI step, with `--preview` and
   `format --check` included.
4. **Tests.** Most of the work is adding annotations and docstrings to test
   functions. There are two options:
   - (a) Fix them all, which means about 250 mostly mechanical edits.
   - (b) Add `[tool.ruff.lint.per-file-ignores]` for `tests/**`, covering
     `ANN` and `D10x`. Tests rarely benefit from these rules.

   This is a policy choice for you. Option (b) is much cheaper, but it
   changes the lint contract for tests.
5. Once the repo is clean, make the "Lint SMAUG" step blocking by removing
   `continue-on-error: true`. Then drop the per-path step, which becomes
   redundant.

### Verification

- `ruff check`, `ruff check --preview`, and `ruff format --check` all exit 0.
- `pytest` still passes after every commit, since auto-fixes can remove
  imports that tests rely on.

---

## Part 3: clean up Sphinx warnings and build with `-W`

### Current state

`sphinx-build -b html docs <out>` succeeds, but it reports these problems:

- **Docstring markup in `src/smaug/agents/async_simoptagent.py`.** There are
  5 ERRORs and 4 WARNINGs from docutils, all "Unexpected indentation" or
  "Definition list / Block quote ends without a blank line". They are almost
  certainly indented continuation lines, or lists in docstrings that are
  missing a blank line before them:
  - `AcquisitionConfig` (class at line 222), docstring lines 14 and 16
  - `LengthscalePriorConfig.resolve` (line 378), docstring lines 8 and 9
  - `ModelConfig` (class at line 415), docstring lines 11, 13, 15, and 17
  - `SobolConfig` (class at line 485), docstring line 6
- `html_static_path entry '_static' does not exist` (`docs/conf.py:83`).
  Either create `docs/_static/` with a `.gitkeep` file, or drop the setting.
- `docs/index.md:60`: the toctree glob `internal/*` matches nothing. This is
  intentional, since it is a hook for site-specific docs, but it fails under
  `-W`. Options are a `suppress_warnings` entry, or a conditional toctree
  built in `conf.py`.
- Intersphinx could not fetch `docs.python.org/3/objects.inv`. Locally this
  was an SSL or proxy problem, so it may not happen on GitHub runners. Check
  in CI before deciding whether anything needs to change.

### Steps

1. Fix the docstrings listed above. Keep the Google style that ruff enforces,
   so ruff and napoleon agree.
2. Resolve `_static` and the `internal/*` glob.
3. Change the `docbuild.yml` build to
   `sphinx-build -W --keep-going -b html docs docs/_build/html`. That matches
   `make html SPHINXOPTS="-W --keep-going"`, which the README already
   recommends for CI.

### Verification

- The local build with `-W --keep-going` exits 0.
- The rendered pages for the four config classes look correct.

---

## Decisions (resolved 2026-12-18)

- Part 1: the pytest warning filters go in `pyproject.toml`, so they apply
  locally and in CI. Step 3 of Part 1 (CI-only flags) is dropped.
- Part 2: annotate and document all of the tests (option a). There are no
  per-file ignores for `tests/**`.
- Part 2: add `.git-blame-ignore-revs` for the format commit.

## Execution order

The work is on `smaug_ci`, starting from the merged `4390f49`.

1. **Format pass alone.** Run `ruff format .`, then run `pytest` and stop.
   The user commits this change by itself.
2. Add that commit's SHA to `.git-blame-ignore-revs`.
3. Part 1: fix the unclosed-file leaks and add the pytest
   `filterwarnings` config.
4. Part 2: run `ruff check --fix`, then fix `src/`, `docs/conf.py` and the
   preview findings by hand. Then annotate and document `tests/` and
   `smaug_bridge/tests/`.
5. Part 3: fix the Sphinx docstrings, `_static`, and the `internal/*`
   glob, and add `-W --keep-going` to `docbuild.yml`.
6. CI: make "Lint SMAUG" blocking and remove the "Lint clean paths" step.
7. Verify: `pytest`, all three ruff commands, and
   `sphinx-build -W --keep-going` all exit 0.

## Implementation notes (deviations from the plan)

- **Sphinx docstrings.** The root cause was that napoleon does not recognize
  the `Fields:` heading. Five dataclass docstrings in `async_simoptagent.py`
  were renamed from `Fields:` to `Attributes:`, and `napoleon_use_ivar = True`
  was set in `docs/conf.py`. Without that setting, `Attributes:` produces
  "duplicate object description" warnings against autodoc's own
  dataclass-field entries. Two more fixes:
  - The formula in `LengthscalePriorConfig.resolve` became a literal block.
  - The module docstring's `Notes:` body was indented.
- **Empty `internal/*` glob.** Sphinx emits this warning without a `type`, so
  `suppress_warnings` cannot match it. `docs/conf.py` instead adds a logging
  filter that drops only the empty-glob warning for `internal/*`. `index.md`
  is unchanged, so the private repo's `docs/internal/` hook still works.
- **`_static`.** Added `docs/_static/.gitkeep` rather than removing
  `html_static_path`.
- **Intersphinx.** This could not be verified locally, because the proxy
  returns 403 for docs.python.org. If the GitHub runners can't reach it
  either, the strict docs build will fail on that warning.
