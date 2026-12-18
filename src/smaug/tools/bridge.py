"""Generic SMAUG tools that run their work in a secondary Python venv.

Some simulation tool code needs dependencies that cannot (or should not) be
installed in the SMAUG venv. Instead, that code lives in a *secondary* venv
together with the stdlib-only ``smaug_bridge`` worker package (see
``smaug_bridge/`` and ``deploy_bridge.py`` at the repository root). The tools in
this module are thin LangChain proxies. Each call launches
``<secondary python> -m smaug_bridge``, sends one JSON request naming the target
function and its kwargs, and validates the JSON result against the SMAUG tool
contract.

The tools are referenced directly from a toolpack::

    tools:
      setup: smaug.tools.bridge:setup_bridge
      submit: smaug.tools.bridge:submit_bridge
      job_status: smaug.tools.bridge:check_status_bridge
      postprocess: smaug.tools.bridge:post_bridge

and configured per tool through the run-spec ``*_args`` blocks with the
:data:`BRIDGE_CONTROL_KEYS`::

    setup_args:
      bridge_python: /path/to/sim_venv/bin/python   # required, absolute
      bridge_target: my_sim_tools.setup:make_deck   # required
      bridge_preamble: "module load mysim"          # optional shell snippet
      bridge_timeout_s: 600                         # optional

The control keys are removed before the call. Every other key, including the
standard contract arguments and the optimized parameters, is forwarded to the
target function as a keyword argument.

See ``docs/bridge.md`` for the full guide.
"""

import json
import os
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict

# Must match ``smaug_bridge.PROTOCOL_VERSION`` / ``RESPONSE_MARKER``. They are
# duplicated rather than imported because the worker package is not installed
# in the SMAUG venv; a test asserts the two copies agree.
PROTOCOL_VERSION = 1
RESPONSE_MARKER = "@@SMAUG_BRIDGE_RESPONSE@@ "

# Run-spec ``*_args`` keys consumed by the bridge tools themselves and never
# forwarded to the target function.
BRIDGE_CONTROL_KEYS: frozenset[str] = frozenset(
    {"bridge_python", "bridge_target", "bridge_preamble", "bridge_timeout_s"}
)

# Environment variable prefixes that describe the *current* SLURM allocation /
# job step. When SMAUG's orchestrator itself runs inside an allocation (e.g.
# `smaug submit-backend`), these would be inherited by the worker and then by
# any trial job it submits with `sbatch`. The trial's `srun` would then apply
# the orchestrator's (tiny) CPU-bind mask inside its own, differently-shaped
# allocation and fail with "CPU binding outside of job step allocation".
# Stripping them gives each trial a clean allocation, matching `smaug submit`
# from a login node.
_SLURM_ENV_PREFIXES: tuple[str, ...] = ("SLURM_", "SRUN_")

# Keep error messages readable: the end of stderr is where tracebacks are.
_STDERR_TAIL_CHARS = 4000


class BridgeError(RuntimeError):
    """Raised when a bridge call fails or returns an invalid payload."""


def sanitized_env(overlay: dict[str, str] | None = None) -> dict[str, str]:
    """Build the worker's environment: the current one minus SLURM job vars.

    Args:
        overlay: Optional variables applied after stripping, so they always win.

    Returns:
        The environment for the worker subprocess.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(_SLURM_ENV_PREFIXES)
    }
    if overlay:
        env.update(overlay)
    return env


def build_command(
    python: str,
    python_args: Sequence[str],
    preamble: str | None = None,
) -> list[str]:
    """Build the argv that runs ``python`` (after an optional shell preamble).

    Without a preamble the interpreter is executed directly, with no shell.
    With one, ``bash -lc`` is used. The login shell matters on HPC systems,
    where it defines the ``module`` command. The preamble's stdout is sent to
    stderr so it cannot be mistaken for a response, and its stdin is closed so
    it cannot swallow the JSON request meant for the worker.

    Args:
        python: Path to the secondary interpreter.
        python_args: Arguments for the interpreter, e.g. ``["-m", "smaug_bridge"]``.
        preamble: Optional shell snippet, e.g. ``"module load mysim"``.

    Returns:
        The argv list for :func:`subprocess.run`.
    """
    if not preamble:
        return [python, *python_args]
    invocation = shlex.join([python, *python_args])
    # The newline (rather than "; }") lets the preamble end with a comment or
    # its own semicolon without breaking the brace group.
    script = f"{{ {preamble}\n}} </dev/null 1>&2 && exec {invocation}"
    return ["/bin/bash", "-lc", script]


def run_bridge(
    python: str,
    request: dict[str, object],
    *,
    preamble: str | None = None,
    timeout_s: float | None = None,
    cwd: str | None = None,
) -> object:
    """Send one request to ``python -m smaug_bridge`` and return its result.

    Args:
        python: Path to the secondary interpreter that has smaug_bridge installed.
        request: Request fields (``method`` plus method-specific fields).
            ``protocol_version`` is added automatically.
        preamble: Optional shell snippet run before the interpreter.
        timeout_s: Optional subprocess timeout in seconds.
        cwd: Optional working directory for the worker.

    Returns:
        The ``result`` field of a successful response.

    Raises:
        BridgeError: If the worker cannot be launched, times out, produces no
            response, or reports a failure.
    """
    full_request = {"protocol_version": PROTOCOL_VERSION, **request}
    method = full_request.get("method", "call")
    context = f"python={python!r} method={method!r}"
    if "target" in full_request:
        context += f" target={full_request['target']!r}"

    try:
        payload = json.dumps(full_request)
    except (TypeError, ValueError) as exc:
        raise BridgeError(
            f"Bridge request is not JSON-serializable ({context}): {exc}"
        ) from exc

    try:
        proc = subprocess.run(
            build_command(python, ["-m", "smaug_bridge"], preamble),
            input=payload,
            capture_output=True,
            text=True,
            cwd=cwd,
            env=sanitized_env(),
            timeout=timeout_s,
        )
    except FileNotFoundError as exc:
        raise BridgeError(f"Bridge interpreter not found ({context}): {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise BridgeError(
            f"Bridge call timed out after {timeout_s}s ({context})"
        ) from exc

    stderr_tail = proc.stderr[-_STDERR_TAIL_CHARS:]
    response = _parse_response(proc.stdout)

    if response is None:
        hint = ""
        if "No module named smaug_bridge" in proc.stderr:
            hint = (
                "\nsmaug_bridge is not installed in this interpreter; run "
                "`python deploy_bridge.py install --python <it>`."
            )
        raise BridgeError(
            f"Bridge worker produced no response ({context}, "
            f"returncode={proc.returncode}).{hint}\nstderr:\n{stderr_tail}"
        )

    if response.get("ok") is not True:
        err = response.get("error")
        err = err if isinstance(err, dict) else {}
        raise BridgeError(
            f"Bridge call failed ({context}): "
            f"{err.get('type')}: {err.get('message')}\n"
            f"worker traceback:\n{err.get('traceback', '')}\n"
            f"stderr:\n{stderr_tail}"
        )

    return response.get("result")


def _parse_response(stdout: str) -> dict[str, object] | None:
    """Extract the last marked response line from the worker's stdout.

    Args:
        stdout: The worker's captured stdout.

    Returns:
        The decoded response, or None if no valid marked line is present.
    """
    for line in reversed(stdout.splitlines()):
        if line.startswith(RESPONSE_MARKER):
            try:
                decoded = json.loads(line[len(RESPONSE_MARKER) :])
            except json.JSONDecodeError:
                return None
            return decoded if isinstance(decoded, dict) else None
    return None


def call_bridge(
    python: str,
    target: str,
    kwargs: dict[str, object],
    *,
    preamble: str | None = None,
    timeout_s: float | None = None,
    cwd: str | None = None,
) -> object:
    """Call ``target(**kwargs)`` in the secondary venv and return its result.

    Args:
        python: Path to the secondary interpreter.
        target: ``"pkg.mod:fn"`` importable in the secondary venv.
        kwargs: JSON-serializable keyword arguments for the target.
        preamble: Optional shell snippet run before the interpreter.
        timeout_s: Optional subprocess timeout in seconds.
        cwd: Optional working directory for the worker.

    Returns:
        The target's JSON-decoded return value.

    Raises:
        BridgeError: On any bridge or target failure.
    """
    return run_bridge(
        python,
        {"method": "call", "target": target, "kwargs": kwargs},
        preamble=preamble,
        timeout_s=timeout_s,
        cwd=cwd,
    )


def ping_bridge(
    python: str,
    *,
    preamble: str | None = None,
    timeout_s: float | None = 120.0,
) -> dict[str, object]:
    """Ask the worker for its bridge/protocol/Python versions and interpreter.

    Args:
        python: Path to the secondary interpreter.
        preamble: Optional shell snippet run before the interpreter.
        timeout_s: Subprocess timeout in seconds.

    Returns:
        The worker's info dict.

    Raises:
        BridgeError: If the worker cannot be reached.
    """
    result = run_bridge(
        python, {"method": "ping"}, preamble=preamble, timeout_s=timeout_s
    )
    if not isinstance(result, dict):
        raise BridgeError(f"Unexpected ping result: {result!r}")
    return result


def check_bridge(
    python: str,
    targets: Sequence[str],
    *,
    preamble: str | None = None,
    timeout_s: float | None = 120.0,
) -> dict[str, object]:
    """Check that each target imports and is callable in the secondary venv.

    This goes through the same launcher as the tools (preamble, ``bash -lc``,
    SLURM-stripped environment), so it verifies exactly what a run will do.

    Args:
        python: Path to the secondary interpreter.
        targets: ``"pkg.mod:fn"`` references.
        preamble: Optional shell snippet run before the interpreter.
        timeout_s: Subprocess timeout in seconds.

    Returns:
        ``{"bridge": <ping info>, "targets": [{"target", "ok"[, "error"]}, ...]}``.

    Raises:
        BridgeError: If the worker cannot be reached.
    """
    result = run_bridge(
        python,
        {"method": "check", "targets": list(targets)},
        preamble=preamble,
        timeout_s=timeout_s,
    )
    if not isinstance(result, dict) or not isinstance(result.get("targets"), list):
        raise BridgeError(f"Unexpected check result: {result!r}")
    return result


# ---------------------------------------------------------------------------
# LangChain tools
# ---------------------------------------------------------------------------


class _BridgeArgs(BaseModel):
    """Bridge control keys shared by every bridge tool.

    ``extra="allow"`` is essential: LangChain's ``@tool`` silently drops kwargs
    that its args schema does not declare. Allowing extras lets arbitrary
    simulation kwargs (optimized parameters, ``job_script``, ...) through to the
    target function.
    """

    model_config = ConfigDict(extra="allow")
    bridge_python: str
    bridge_target: str
    bridge_preamble: str | None = None
    bridge_timeout_s: float | None = None


class SetupBridgeArgs(_BridgeArgs):
    """Arguments for :func:`setup_bridge`."""

    PATH_TO_DECK: str
    DECK_FILE: str


class SubmitBridgeArgs(_BridgeArgs):
    """Arguments for :func:`submit_bridge`."""

    PATH_TO_DECK: str
    DECK_FILE: str


class CheckStatusBridgeArgs(_BridgeArgs):
    """Arguments for :func:`check_status_bridge`."""

    PATH_TO_OUTPUT: str
    SIM_OUTPUT_FILE: str
    job_id: str


class PostBridgeArgs(_BridgeArgs):
    """Arguments for :func:`post_bridge`."""

    PATH_TO_OUTPUT: str
    SIM_OUTPUT_FILE: str


def _call_from_tool_kwargs(kwargs: dict[str, object]) -> object:
    """Split control keys from tool kwargs and forward the rest to the target.

    Args:
        kwargs: Validated tool kwargs (control keys plus target kwargs).

    Returns:
        The target's JSON-decoded return value.

    Raises:
        BridgeError: If ``bridge_python`` is not an absolute path, or the call
            fails.
    """
    python = os.path.expanduser(str(kwargs["bridge_python"]))
    if not os.path.isabs(python):
        raise BridgeError(
            f"bridge_python must be an absolute path, got {kwargs['bridge_python']!r}"
        )
    timeout = kwargs.get("bridge_timeout_s")
    target_kwargs = {k: v for k, v in kwargs.items() if k not in BRIDGE_CONTROL_KEYS}
    return call_bridge(
        python,
        str(kwargs["bridge_target"]),
        target_kwargs,
        preamble=kwargs.get("bridge_preamble") or None,
        timeout_s=float(timeout) if timeout is not None else None,
    )


def _ensure_deck_dir(kwargs: dict[str, object]) -> dict[str, object]:
    """Normalize PATH_TO_DECK to an absolute path and make sure it exists.

    Args:
        kwargs: Tool kwargs containing ``PATH_TO_DECK``.

    Returns:
        A copy of ``kwargs`` with ``PATH_TO_DECK`` absolute.
    """
    deck_dir = Path(str(kwargs["PATH_TO_DECK"])).expanduser().resolve()
    deck_dir.mkdir(parents=True, exist_ok=True)
    return {**kwargs, "PATH_TO_DECK": str(deck_dir)}


@tool(args_schema=SetupBridgeArgs)
def setup_bridge(**kwargs: object) -> str:
    """Create a simulation input deck by calling a function in a secondary venv.

    The target (``bridge_target``) receives ``PATH_TO_DECK``, ``DECK_FILE``, the
    optimized parameters, and any other ``setup_args``. It must return the path
    to the deck it wrote. The path is returned as an absolute, existing path.
    """
    result = _call_from_tool_kwargs(_ensure_deck_dir(kwargs))
    if not isinstance(result, str) or not result.strip():
        raise BridgeError(f"Setup target must return a deck path string, got {result!r}")
    try:
        deck_path = Path(result).expanduser().resolve(strict=True)
    except FileNotFoundError as exc:
        raise BridgeError(
            f"Deck path returned by setup does not exist: {result!r}"
        ) from exc
    return str(deck_path)


@tool(args_schema=SubmitBridgeArgs)
def submit_bridge(**kwargs: object) -> str:
    """Submit a simulation job by calling a function in a secondary venv.

    The target receives ``PATH_TO_DECK``, ``DECK_FILE``, and any other
    ``submit_args``. It must return the scheduler job id; an integer is converted
    to a string.
    """
    result = _call_from_tool_kwargs(_ensure_deck_dir(kwargs))
    # bool is an int subclass but never a meaningful job id.
    if isinstance(result, int) and not isinstance(result, bool):
        result = str(result)
    if not isinstance(result, str) or not result.strip():
        raise BridgeError(f"Submit target must return a job id string, got {result!r}")
    return result


@tool(args_schema=CheckStatusBridgeArgs)
def check_status_bridge(**kwargs: object) -> dict[str, object]:
    """Check a job's status by calling a function in a secondary venv.

    The target receives ``PATH_TO_OUTPUT``, ``SIM_OUTPUT_FILE``, ``job_id``, and
    any other ``check_status_args``. It must return a dict with ``status`` and
    ``exit_code`` keys.
    """
    result = _call_from_tool_kwargs(kwargs)
    if not isinstance(result, dict) or not {"status", "exit_code"} <= result.keys():
        raise BridgeError(
            "Status target must return a dict with 'status' and 'exit_code', "
            f"got {result!r}"
        )
    return result


@tool(args_schema=PostBridgeArgs)
def post_bridge(**kwargs: object) -> dict[str, object]:
    """Extract a simulation metric by calling a function in a secondary venv.

    The target receives ``PATH_TO_OUTPUT``, ``SIM_OUTPUT_FILE``, and any other
    ``post_args``. It must return a dict holding a numeric ``metric``. SMAUG
    validates the metric itself.
    """
    result = _call_from_tool_kwargs(kwargs)
    if not isinstance(result, dict):
        raise BridgeError(f"Postprocess target must return a dict, got {result!r}")
    return result
