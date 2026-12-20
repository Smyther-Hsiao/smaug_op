# Stage 10: skills-first onboarding

Track C, work package C3. It owns the user-experience goal in `00_overview.md`
and contract K5 (the user-facing settings list).

## Goal

Make the learning curve as gentle as possible. A scientist should be able to:
- install SMAUG and its skills;
- wrap their simulation as tools;
- connect the tools to SMAUG;
- check the setup;
- run, monitor, analyze, diagnose and resume a campaign;

mostly through an agent conversation using SMAUG's skills, and without making
any decisions about optimization internals.

## User journeys

Each journey has an owning skill, the CLI command underneath it (P6: nothing
works *only* through a skill), a docs page, and an acceptance test.

| # | Journey | Owning skill | CLI underneath | Status today |
|---|---|---|---|---|
| J1 | Install SMAUG, the bridge and the skills into **my own project** | **new:** `smaug-getting-started` | `pip install smaug`, **new:** `smaug skills install`, `smaug doctor` | Skills reach agents only through symlinks inside the SMAUG repo (`.claude/skills`, `.codex/skills` and `.opencode/skills`, all pointing to `agents/skills`). A user's own project doesn't get them. |
| J2 | Wrap my simulation as tools | `create-smaug-toolset` | **new:** `smaug new-toolset` (plain-function templates, stage 2) | The skill exists, and is written around `@tool` |
| J3 | My tools need packages SMAUG can't have | `smaug-bridge-setup` | `deploy_bridge.py install/check`, moving to `smaug bridge install/check` | Exists |
| J4 | Connect the tools and describe my problem | `smaug-optimization-setup` | **new:** `smaug validate` | Exists. It writes the YAML, but there's no machine check afterwards. |
| J5 | Check everything before using compute | `smaug-optimization-setup` (last step) | **new:** `smaug dry-run` (one real evaluation, end to end, in a scratch directory) | Missing |
| J6 | Run it, locally or as a batch job | `smaug-job-submission`, `smaug-submit-opt-setup` | `submit`, `submit-backend` | Exists. SLURM only until A2 lands. |
| J7 | How's it going? What did I find? | `smaug-run-analysis` | `status --json`, `export-csv`, `logs` | Exists |
| J8 | Is the optimizer healthy? What should I change? | `smaug-bo-health` | `diagnose --json` | Exists. It recommends `optimizer:` knobs directly. |
| J9 | Continue, extend or change a run | `smaug-resume-run` | `resume`, `resume-backend` | Exists |

## Design

### Skill distribution: `smaug skills install`

- **What it does:** copies, or symlinks with `--link`, the packaged skills
  into the user's harness directories:
  - **project scope** (default): `./.claude/skills`, `./.codex/skills` and
    `./.opencode/skills`;
  - **user scope** (`--user`): the harness's per-user location.
- **Packaging:** the skills are shipped inside the Python package (as package
  data), so the installed skills always match the installed SMAUG version.
  `smaug skills install` writes a `smaug-skills.json` manifest recording that
  version.
- **Staleness check:** `smaug doctor` warns when the installed skills don't
  match the installed version.
- **Harness specifics:** which directories each harness reads (Claude Code,
  Codex, opencode) is checked when this is built. The Claude Code plugin
  format is an option for later.

### Support commands for agents (deterministic, with `--json`)

- **`smaug doctor`:** checks Python and SMAUG versions, the optional extras,
  whether the skills are installed and current, the scheduler backend found
  (K6, after A2), the bridge venvs referenced, and write access to the
  workspace. Every finding has a plain-language fix.
- **`smaug validate --toolpack T --run-spec R`:** checks without running
  anything:
  - the tools import, and their signatures pass the `ToolAdapter` checks (K3);
  - `*_args` routing works;
  - the space is well formed;
  - objectives match the postprocess contract;
  - the bridge targets resolve;
  - no unknown keys, checked against K5.

  Errors point to the file and key.
- **`smaug dry-run --toolpack T --run-spec R`:** runs **one** evaluation end
  to end with the real tools in a scratch run directory (setup, submit, poll,
  postprocess), and reports each step's outcome. This catches most first-run
  failures, such as wrong paths, a missing module or a bad metric parse,
  before a campaign starts.
- **`smaug new-toolset NAME`:** writes plain-function tool templates (stage 2)
  with the contract arguments filled in, a matching toolpack and a minimal run
  spec, plus a `README` telling the user (or the skill) which three functions
  to fill in.
- **`--json` everywhere a skill reads output:** `status` and `diagnose`
  already, plus `validate`, `dry-run`, `doctor` and `export-csv --json`.
  Schemas are documented in `docs/file_formats.md` (K4).

### One set of files, two interfaces (P2, P6, K5)

- **K5, `docs/settings.md`:** lists every user-facing key in the toolpack, the
  run spec, the resume override and the submit config, marked *problem*
  (parameters, objectives, budget, concurrency, resources, tool arguments) or
  *optimizer override* (the `optimizer:` block, including
  `optimizer.feasibility.enabled`). `smaug validate` and the skills read this
  list from a single module, so it's enforced in code. It doubles as the
  reference for manual users.
- **Manual users keep full control.** Hand-written YAML and the CLI work
  exactly as today. `smaug validate` and `smaug dry-run` are just as useful
  without an agent.
- **The agent path doesn't push optimizer overrides.**
  - `smaug-optimization-setup` writes no `optimizer:` block unless the user
    asks for a setting.
  - `smaug-bo-health` proposes a change when `diagnose` recommends one,
    explains it in plain language, gets the user's agreement, and applies it
    through a resume. Its "no new knobs" guardrail stays.
  - A user who asks for an override by name gets it, with a short explanation
    of what it does.
- **Docs:** the optimizer material (`docs/surrogate_model.md`, the `optimizer:`
  reference, `docs/surrogate_model_diagnostics.md`) sits in the "Manual
  configuration reference" next to the rest of the run-spec reference. It's
  linked from the getting-started path but not required reading.

### Documentation organized by journey

- **Quickstart in 15 minutes:** install SMAUG and the skills, then run the toy
  Branin campaign from the skills conversation, then read the results.
- **Bring your own simulation:** J2-J5, with plain-function tools, the bridge
  where needed, then `validate` and `dry-run`.
- **Run on a cluster:** SLURM and Flux (after A2).
- **Understand results and health:** J7-J8.
- **Manual configuration reference:** every toolpack, run-spec, resume and
  submit-config key (K5), including the `optimizer:` overrides; the CLI
  commands; and a "drive SMAUG without an agent" walkthrough using the
  `examples/` configurations.
- **Internals:** the file formats (K4) and the architecture.

## Files to change

- **New:**
  - `src/smaug/cli_support/{doctor,validate,dry_run,scaffold,skills}.py`, with
    subcommands wired into `cli.py`;
  - `src/smaug/settings_registry.py` (K5);
  - `agents/skills/smaug-getting-started/`;
  - `src/smaug/_skills/` (package data) or a build step that copies
    `agents/skills`;
  - `docs/settings.md`, `docs/quickstart.md` (rewritten), and
    `docs/bring_your_own_simulation.md`.
- **Changed:**
  - all skills: plain-function tools, the `validate`/`dry-run` steps, no
    unrequested `optimizer:` settings in setup, and plain-language
    explanations;
  - `pyproject.toml` (package data);
  - `docs/index.md`, reorganized by journey;
  - `README.md`.

## Steps

The order follows user impact, and allows partial releases (0.2 ships 1-3).

1. **`smaug skills install` and `smaug-getting-started`** (J1), so users
   outside the repo get the skills.
2. **`smaug validate` and K5's `settings_registry`**: the shared check that
   skills and users both run.
3. **`smaug doctor`.** Scheduler detection is added after A2.
4. **`smaug new-toolset`,** after C2 (plain-function tools), and the
   `create-smaug-toolset` update.
5. **`smaug dry-run`.**
6. **Skill pass:** the journey map is complete; the setup skills don't raise
   `optimizer:` overrides unprompted; each skill ends with a `--json` check
   rather than a guess.
7. **Docs reorganized by journey,** with a complete manual configuration
   reference alongside.
8. **The usability study** (Verification).

## Verification

- **Skill acceptance tests:** a scripted conversation per journey, with a
  checkable outcome (files written, commands run, the `--json` results).
  These run with the harness's evaluation tooling, where available (Claude
  Code has a plugin-evaluation command, to be checked when this is built),
  and are otherwise checked manually by a fixed checklist each release (stage
  9).
- **Fresh-user study:** before 1.0, two or three people new to SMAUG do J1-J7
  on the toy problem and on one real simulation, from the docs and skills
  alone. Record the time to the first successful toy run (target under 15
  minutes), the time to the first real-simulation dry run, every point where
  they got stuck, and whether they ever had to edit an optimization setting
  (target: never).
- **Unit and e2e tests** for each new command, including `--json` schema
  tests.

## Risks

- **Harness differences** (skill locations, metadata formats). The install
  command is per harness and tested for each.
- **Skills drifting from the code.** Packaging skills with the release,
  `doctor`'s staleness check, and the checklist in stage 9 guard against it.
- **`dry-run` cost on a real cluster:** one real evaluation might queue for a
  long time. It offers `--timeout`, and a `--no-submit` mode that stops after
  setup.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-10.1 [OPEN]** Which agent harnesses must be supported at first: Claude
  Code only, or also Codex and opencode, which the repo already links?
  - *Recommendation:* All three, since the skills are plain Markdown, but test
    Claude Code most thoroughly.
  - *Decision:* _(unanswered)_
- **OQ-10.2 [OPEN]** Should `smaug skills install` default to project scope
  (into the user's project) or user scope (all projects)?
  - *Recommendation:* Project scope, so skill versions follow each project's
    SMAUG version.
  - *Decision:* _(unanswered)_
- **OQ-10.3 [OPEN]** Who can take part in the fresh-user study before 1.0?
  - *Decision:* _(unanswered)_

## Exit criteria

- Every journey J1-J9 has a skill, a CLI command, a docs page and an
  acceptance test.
- A user outside the SMAUG repo can install and use the skills.
- The setup skills don't raise `optimizer:` overrides unprompted.
- A manual-only walkthrough (no agent) gets from install to results on the toy
  problem, using only the docs, the `examples/` and the CLI.
- The fresh-user study meets its targets, or its findings are filed as work.
