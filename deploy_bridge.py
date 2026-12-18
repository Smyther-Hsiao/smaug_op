#!/usr/bin/env python
r"""Install and verify the smaug_bridge worker in a secondary Python venv.

Run this script with the **SMAUG venv's** Python from a SMAUG source checkout. It
imports ``smaug.tools.bridge``, so ``install`` and ``check`` launch the worker
exactly as the bridge tools do at run time: optional preamble, ``bash -lc``, and
a SLURM-stripped environment.

Examples::

    # Install smaug_bridge into the venv that holds your simulation tools.
    python deploy_bridge.py install --python /path/to/sim_venv/bin/python \\
        --preamble "module load mysim"

    # Check that SMAUG can reach specific tool functions through the bridge.
    python deploy_bridge.py check --python /path/to/sim_venv/bin/python \\
        my_sim_tools.setup:make_deck my_sim_tools.post:metric

    # Check every bridge_target configured in a run-spec.
    python deploy_bridge.py check --run-spec my.run.yaml

See ``docs/bridge.md`` for the full guide.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
BRIDGE_DIR = REPO_ROOT / "smaug_bridge"
MIN_PYTHON = (3, 11)

# Run-spec blocks that may carry bridge control keys, in tool order.
RUN_SPEC_BLOCKS = ("setup_args", "submit_args", "check_status_args", "post_args")

# Probe executed in the secondary interpreter before installing. It prints one
# marked JSON line so login-shell noise on stdout cannot confuse the parser.
# The "{marker}" placeholder is filled in at run time.
_PROBE_SOURCE = (
    "import importlib.util, json, sys; "
    "print({marker!r} + json.dumps({{"
    "'version': list(sys.version_info[:3]), "
    "'in_venv': sys.prefix != sys.base_prefix, "
    "'has_pip': importlib.util.find_spec('pip') is not None, "
    "'prefix': sys.prefix}}))"
)

try:
    from smaug.tools.bridge import (
        RESPONSE_MARKER,
        BridgeError,
        build_command,
        check_bridge,
        ping_bridge,
        sanitized_env,
    )
except ImportError as _exc:  # pragma: no cover - depends on the caller's venv
    sys.exit(
        f"Could not import smaug.tools.bridge ({_exc}).\n"
        "Run deploy_bridge.py with the SMAUG venv's Python, e.g. "
        "`.venv/bin/python deploy_bridge.py ...`."
    )


class DeployError(RuntimeError):
    """Raised for user-facing deployment failures."""


def _normalize_python(python: str) -> str:
    """Expand ``~`` and require an existing, absolute interpreter path.

    Args:
        python: The ``--python`` value.

    Returns:
        The expanded absolute path.

    Raises:
        DeployError: If the path is relative or not an executable file.
    """
    expanded = os.path.expanduser(python)
    if not os.path.isabs(expanded):
        raise DeployError(f"--python must be an absolute path, got {python!r}")
    if not (os.path.isfile(expanded) and os.access(expanded, os.X_OK)):
        raise DeployError(f"Interpreter not found or not executable: {expanded}")
    return expanded


def _pip_install_args(editable: bool, pip_args: list[str]) -> list[str]:
    """Build the interpreter arguments for installing smaug_bridge.

    Args:
        editable: Install in editable (``-e``) mode.
        pip_args: Extra arguments passed through to ``pip install``.

    Returns:
        Arguments for the secondary interpreter.
    """
    target = ["-e", str(BRIDGE_DIR)] if editable else [str(BRIDGE_DIR)]
    return ["-m", "pip", "install", *target, *pip_args]


def probe_interpreter(python: str, preamble: str | None) -> dict[str, object]:
    """Inspect the secondary interpreter before installing into it.

    Args:
        python: Absolute interpreter path.
        preamble: Optional shell preamble.

    Returns:
        ``version``, ``in_venv``, ``has_pip``, and ``prefix``.

    Raises:
        DeployError: If the probe cannot run or prints no result.
    """
    source = _PROBE_SOURCE.format(marker=RESPONSE_MARKER)
    proc = subprocess.run(
        build_command(python, ["-c", source], preamble),
        capture_output=True,
        text=True,
        env=sanitized_env(),
        timeout=120,
    )
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(RESPONSE_MARKER):
            return json.loads(line[len(RESPONSE_MARKER) :])
    raise DeployError(
        f"Could not run {python} (returncode={proc.returncode}).\n"
        f"stderr:\n{proc.stderr[-4000:]}"
    )


def validate_probe(probe: dict[str, object]) -> None:
    """Enforce the deployment assumptions on a probe result.

    The bridge is installed into a writable venv that also holds the user's
    tool functions, so a non-venv interpreter is refused.

    Args:
        probe: Result of :func:`probe_interpreter`.

    Raises:
        DeployError: If the interpreter is too old, not a venv, or lacks pip.
    """
    version = tuple(probe["version"])
    if version < MIN_PYTHON:
        raise DeployError(
            f"smaug_bridge needs Python >= {'.'.join(map(str, MIN_PYTHON))}; "
            f"interpreter is {'.'.join(map(str, version))}"
        )
    if not probe["in_venv"]:
        raise DeployError(
            f"Interpreter at prefix {probe['prefix']} is not inside a venv. "
            "Install smaug_bridge into the venv that holds your tool functions."
        )
    if not probe["has_pip"]:
        raise DeployError(
            "pip is not available in that venv; run `<python> -m ensurepip` first."
        )


def yaml_snippet(python: str, preamble: str | None) -> str:
    """Render ready-to-paste run-spec ``*_args`` blocks for the bridge tools.

    Args:
        python: Absolute interpreter path.
        preamble: Optional shell preamble.

    Returns:
        A YAML fragment with placeholder targets.
    """
    lines = []
    for block in RUN_SPEC_BLOCKS:
        lines.append(f"{block}:")
        lines.append(f"  bridge_python: {json.dumps(python)}")
        if preamble:
            lines.append(f"  bridge_preamble: {json.dumps(preamble)}")
        lines.append("  bridge_target: my_sim_tools.module:function  # edit me")
    return "\n".join(lines)


def cmd_install(args: argparse.Namespace) -> int:
    """Install smaug_bridge into the secondary venv, then ping it.

    Args:
        args: Parsed ``install`` arguments.

    Returns:
        Process exit code.
    """
    python = _normalize_python(args.python)
    pip_cmd = build_command(
        python, _pip_install_args(args.editable, args.pip_arg), args.preamble
    )

    if args.dry_run:
        print("Would probe the interpreter, then run:")
        print(f"  {shlex.join(pip_cmd)}")
        print("and finally ping the installed worker.")
        return 0

    probe = probe_interpreter(python, args.preamble)
    validate_probe(probe)
    print(f"Installing smaug_bridge into {probe['prefix']} ...", flush=True)

    # Stream pip's output so the user sees progress and any build errors.
    proc = subprocess.run(pip_cmd, env=sanitized_env())
    if proc.returncode != 0:
        raise DeployError(
            f"pip install failed (returncode={proc.returncode}). On clusters "
            "without PyPI access, try --pip-arg=--no-build-isolation."
        )

    info = ping_bridge(python, preamble=args.preamble)
    print(
        f"\nsmaug_bridge {info['bridge_version']} (protocol "
        f"{info['protocol_version']}) is reachable on Python "
        f"{info['python_version']} at {info['executable']}."
    )
    print(
        "\nNext: install your tool package into the same venv (e.g. "
        "`pip install -e`), then add blocks like these to your run-spec and run "
        "`deploy_bridge.py check --run-spec <file>`:\n"
    )
    print(yaml_snippet(python, args.preamble))
    return 0


def collect_run_spec_targets(
    run_spec: Path,
) -> list[tuple[str, str | None, str | None, str]]:
    """Read the bridge targets configured in a run-spec.

    Args:
        run_spec: Path to the run-spec YAML.

    Returns:
        ``(block, python, preamble, target)`` for every ``*_args`` block that sets
        ``bridge_target``. ``python`` is None when the block omits it.

    Raises:
        DeployError: If the file cannot be read or has no bridge targets.
    """
    import yaml

    try:
        spec = yaml.safe_load(run_spec.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise DeployError(f"Cannot read run-spec {run_spec}: {exc}") from exc
    if not isinstance(spec, dict):
        raise DeployError(f"Run-spec {run_spec} is not a mapping")

    entries = []
    for block in RUN_SPEC_BLOCKS:
        cfg = spec.get(block)
        if isinstance(cfg, dict) and "bridge_target" in cfg:
            entries.append(
                (
                    block,
                    cfg.get("bridge_python"),
                    cfg.get("bridge_preamble"),
                    str(cfg["bridge_target"]),
                )
            )
    if not entries:
        raise DeployError(
            f"No *_args block in {run_spec} sets bridge_target; nothing to check."
        )
    return entries


def cmd_check(args: argparse.Namespace) -> int:
    """Verify that SMAUG can reach each tool target through the bridge.

    Targets sharing an interpreter and preamble are checked with one worker
    launch. Failures are reported per target and turn the exit code non-zero.

    Args:
        args: Parsed ``check`` arguments.

    Returns:
        0 if every target resolves, otherwise 1.
    """
    if args.run_spec:
        entries = collect_run_spec_targets(Path(args.run_spec))
    else:
        entries = [("target", args.python, args.preamble, t) for t in args.targets]

    # Group by launcher so each distinct (python, preamble) is launched once.
    groups: dict[tuple[str | None, str | None], list[tuple[str, str]]] = {}
    for label, python, preamble, target in entries:
        groups.setdefault((python, preamble), []).append((label, target))

    all_ok = True
    for (python, preamble), items in groups.items():
        results: dict[str, dict[str, object]] = {}
        try:
            if not python:
                raise DeployError("bridge_python is not set")
            python = _normalize_python(python)
            report = check_bridge(python, [t for _, t in items], preamble=preamble)
            info = report["bridge"]
            print(
                f"Bridge: {python} (smaug_bridge {info['bridge_version']}, "
                f"protocol {info['protocol_version']}, "
                f"Python {info['python_version']})"
            )
            results = {r["target"]: r for r in report["targets"]}
        except (BridgeError, DeployError) as exc:
            # The launcher itself failed, so every target in the group fails.
            print(f"Bridge: {python or '(bridge_python not set)'}\n  ERROR {exc}")
            results = {t: {"ok": False, "error": "bridge unreachable"} for _, t in items}

        for label, target in items:
            result = results.get(target, {"ok": False, "error": "no result"})
            status = "OK  " if result["ok"] else "FAIL"
            print(f"  {status}  {label:<18} {target}")
            if not result["ok"]:
                all_ok = False
                print(f"        {result['error']}")

    print("\nAll targets reachable." if all_ok else "\nSome targets failed.")
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        The configured parser.
    """
    parser = argparse.ArgumentParser(
        description="Install and verify smaug_bridge in a secondary Python venv.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    install = sub.add_parser("install", help="install smaug_bridge into a venv")
    install.add_argument(
        "--python", required=True, help="absolute path to the venv's python"
    )
    install.add_argument(
        "--preamble", help="shell snippet run first, e.g. 'module load mysim'"
    )
    install.add_argument(
        "--editable", action="store_true", help="install with pip -e (for development)"
    )
    install.add_argument(
        "--pip-arg",
        action="append",
        default=[],
        help="extra pip install argument; repeatable; use the '=' form for "
        "flags, e.g. --pip-arg=--no-build-isolation",
    )
    install.add_argument(
        "--dry-run", action="store_true", help="print the commands without running"
    )
    install.set_defaults(func=cmd_install)

    check = sub.add_parser("check", help="check tool targets through the bridge")
    check.add_argument("--run-spec", help="check every bridge_target in a run-spec")
    check.add_argument("--python", help="absolute path to the venv's python")
    check.add_argument("--preamble", help="shell snippet run first")
    check.add_argument("targets", nargs="*", help="pkg.mod:fn targets to check")
    check.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the deploy script.

    Args:
        argv: Command-line arguments, excluding the program name.

    Returns:
        Process exit code.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        if args.run_spec and (args.python or args.preamble or args.targets):
            parser.error(
                "--run-spec cannot be combined with --python/--preamble/targets"
            )
        if not args.run_spec and not (args.python and args.targets):
            parser.error("check needs --run-spec, or --python plus one or more targets")

    try:
        return args.func(args)
    except (DeployError, BridgeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
