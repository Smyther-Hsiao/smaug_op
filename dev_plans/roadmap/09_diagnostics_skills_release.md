# Stage 9: diagnostics, agent skills, docs, migration and release

> **Work package C4** (track C, continuous). Owns contract K4 (`docs/file_formats.md`).
> See `00_overview.md`, "Parallel tracks".

## Goal

Keep the parts that make SMAUG distinctive (diagnostics, agent skills, plain
files) in step with every stage, and ship each version with a migration path
and a clear message about where SMAUG fits. This stage runs **alongside** the
others, through the checklist below, and finishes with the 1.0 work.

## Checklist for every release

Each release (0.2 to 0.6) closes only when every item is done:

- [ ] **Schemas.** Every run-directory file whose shape changed has a version
      bump, readers for the previous version, and an entry in
      `docs/file_formats.md`. That page is new in 0.3: a single reference for
      `status.json`, `job_registry.json`, `run_spec.json`,
      `bo_diagnostics.json`, `events.log` event names, `stop.flag` and
      `stop.flag.handled`.
- [ ] **Resume across versions.** A run directory written by the previous
      release resumes, and there's a test fixture for it in
      `tests/fixtures/run_dirs/<version>/`.
- [ ] **Agent skills.** Updated for new settings, fields and diagnostics:
      `smaug-optimization-setup`, `smaug-submit-opt-setup`,
      `smaug-job-submission`, `smaug-run-analysis`, `smaug-bo-health`,
      `smaug-resume-run`, `create-smaug-toolset`, `smaug-bridge-setup`.
      `agents/skills/shared/reference/` is checked against the code, including
      the all-comments `module_loads:` example noted in Dec 2026.
- [ ] **Onboarding (stage 10).** The skill acceptance test for every journey
      passes. The packaged skills match the release (`smaug doctor` reports
      none stale). The setup skills don't raise `optimizer:` overrides
      unprompted. Every new user-facing key is in the K5 settings list,
      marked *problem* or *optimizer override*, with track C's sign-off.
- [ ] **Public and internal in sync.** After the release, an internal merge
      request brings public `main` into the internal default branch, and it
      merges with no conflicts in shared files (see "Public and internal
      repositories" in `00_overview.md`).
- [ ] **Manual interface. Every `examples/` configuration runs from the CLI
      with no agent. Every run-spec, toolpack, resume and submit-config key
      (including `optimizer:`) is documented. Any key that changed meaning has
      a manual-path test and a migration note.
- [ ] **Diagnostics.** `smaug diagnose` covers the new behavior, and each new
      diagnostic recommends a specific setting or action.
- [ ] **Docs.** `docs/ecosystem.md` is still accurate. The docs build passes
      with `-W`.
- [ ] **Release notes.** User-visible changes, deprecations with their removal
      versions, and migration steps.
- [ ] **CI.** The suite, the harness, and the e2e and benchmark smoke tests
      are green on 2-CPU Linux, across the supported Python versions.

## Work toward 1.0

1. **File-format stability promise.** From 1.0 on, the `docs/file_formats.md`
   schemas change only with a major or minor version bump and a reader for
   the previous version.
2. **Remove the deprecated APIs:**
   - the `@tool`-only validation helpers;
   - `sbatch_generator`;
   - the facades left by stage 3;
   - the legacy engine.
3. **Case studies.** Two or three real LANL campaigns (with permission), each
   showing simulations saved compared with a baseline, and a diagnostic that
   changed a decision. These feed the docs and a short paper.
4. **A paper.** A JOSS submission positioning SMAUG as in `00_overview.md`,
   with the benchmarks from stages 6-8.
5. **Distribution.** Publish to PyPI. A conda-forge feedstock is optional.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-09.1 [OPEN]** Is a JOSS paper in scope, and who is the corresponding author?
  - *Decision:* _(unanswered)_
- **OQ-09.2 [OPEN]** Which real campaigns can be used as public case studies?
  - *Decision:* _(unanswered)_

## Exit criteria (1.0)

- The checklist is done for every release.
- The deprecations are removed.
- The file-format promise is published.
- At least one public case study exists.
