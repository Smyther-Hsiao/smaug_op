"""Toy SMAUG toolset: the Branin function run as a local "simulation".

This module is a self-contained, runnable template for wrapping a simulation code
in SMAUG's standard tool interface. Instead of an HPC code submitted to SLURM, the
"simulation" is the 2-D Branin test function evaluated in a background Python
process on the local machine, so a complete optimization loop can be run on a
laptop.

The lifecycle mirrors a real code:

1. ``setup_branin`` writes a JSON input deck holding the parameters.
2. ``submit_branin_local`` launches this module as a detached subprocess
   (``python -m smaug.tools.toy.branin <deck> <output>``) and returns its PID as
   the job id.
3. ``check_branin_status`` reports PENDING/RUNNING/COMPLETED/FAILED from the
   process state and the presence of the output file.
4. ``branin_metric`` reads the output file and returns ``{"metric": value}``.
5. ``cancel_branin_local`` terminates the process.

The Branin function has three global minima with value ~0.397887 on the domain
``x1 in [-5, 10]``, ``x2 in [0, 15]``, so it is used with ``goal: min``.
"""

import json
import math
import os
import signal
import subprocess
import sys
import time

from langchain_core.tools import tool

# Known global minimum of the Branin function, useful for checking results.
BRANIN_MIN = 0.397887

# Handles for processes launched by this Python process, keyed by PID. Polling
# a handle reaps the child when it exits, so finished jobs don't linger as
# zombies (which ``os.kill(pid, 0)`` would still report as alive). PIDs missing
# from this map, e.g. after the orchestrator is restarted on resume, fall back
# to an ``os.kill`` liveness probe.
_PROCESSES: dict[int, subprocess.Popen] = {}


def branin(x1: float, x2: float) -> float:
    """Evaluate the Branin function.

    Args:
        x1: First coordinate, nominally in ``[-5, 10]``.
        x2: Second coordinate, nominally in ``[0, 15]``.

    Returns:
        The Branin function value at ``(x1, x2)``.
    """
    a = 1.0
    b = 5.1 / (4.0 * math.pi**2)
    c = 5.0 / math.pi
    r = 6.0
    s = 10.0
    t = 1.0 / (8.0 * math.pi)
    return a * (x2 - b * x1**2 + c * x1 - r) ** 2 + s * (1.0 - t) * math.cos(x1) + s


@tool
def setup_branin(
    x1: float,
    x2: float,
    PATH_TO_DECK: str,
    DECK_FILE: str,
    sleep_seconds: float = 2.0,
) -> str:
    """Write a JSON input deck for one Branin "simulation".

    Args:
        x1: First Branin coordinate.
        x2: Second Branin coordinate.
        PATH_TO_DECK: Directory where the deck is written (created if missing).
        DECK_FILE: Name of the deck file.
        sleep_seconds: Artificial runtime of the simulation, so the asynchronous
            monitoring loop has something to wait for.

    Returns:
        Absolute path to the written deck file.
    """
    abs_dir = os.path.abspath(PATH_TO_DECK)
    os.makedirs(abs_dir, exist_ok=True)
    deck_path = os.path.join(abs_dir, DECK_FILE)
    deck = {"x1": float(x1), "x2": float(x2), "sleep_seconds": float(sleep_seconds)}
    with open(deck_path, "w", encoding="utf-8") as f:
        json.dump(deck, f, indent=2)
    return deck_path


@tool
def submit_branin_local(
    PATH_TO_DECK: str,
    DECK_FILE: str,
    SIM_OUTPUT_FILE: str = "branin_output.json",
) -> str:
    """Launch the Branin "simulation" as a local background process.

    Args:
        PATH_TO_DECK: Run directory containing the deck; output is written here.
        DECK_FILE: Name of the deck file written by ``setup_branin``.
        SIM_OUTPUT_FILE: Name of the output file the simulation writes.

    Returns:
        The PID of the launched process, as a string job id.
    """
    abs_dir = os.path.abspath(PATH_TO_DECK)
    deck_path = os.path.join(abs_dir, DECK_FILE)
    if not os.path.exists(deck_path):
        raise RuntimeError(f"Deck file not found: {deck_path}")
    output_path = os.path.join(abs_dir, SIM_OUTPUT_FILE)

    # Log stdout/stderr to the run directory, as a batch job would. The child
    # runs in its own session so it is not killed by signals sent to the
    # orchestrator's terminal (e.g. Ctrl-C), matching scheduler semantics.
    log_path = os.path.join(abs_dir, "branin.log")
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "smaug.tools.toy.branin", deck_path, output_path],
            cwd=abs_dir,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    _PROCESSES[proc.pid] = proc
    return str(proc.pid)


def _is_running(pid: int) -> bool:
    """Return whether the process with ``pid`` is still running.

    Args:
        pid: Process id returned by ``submit_branin_local``.

    Returns:
        True if the process has not yet exited.
    """
    proc = _PROCESSES.get(pid)
    if proc is not None:
        return proc.poll() is None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # The PID exists but belongs to another user; it cannot be ours.
        return False
    return True


@tool
def check_branin_status(
    PATH_TO_OUTPUT: str,
    SIM_OUTPUT_FILE: str,
    job_id: int,
) -> dict[str, object]:
    """Report the status of a local Branin "simulation".

    Args:
        PATH_TO_OUTPUT: Run directory of the job.
        SIM_OUTPUT_FILE: Name of the output file the simulation writes.
        job_id: PID returned by ``submit_branin_local``.

    Returns:
        A dict with ``"status"`` (one of ``"RUNNING"``, ``"COMPLETED"``,
        ``"FAILED"``) and ``"exit_code"``.
    """
    output_path = os.path.join(os.path.abspath(PATH_TO_OUTPUT), SIM_OUTPUT_FILE)
    if _is_running(int(job_id)):
        return {"status": "RUNNING", "exit_code": 0}
    # The simulation writes its output atomically at the very end, so the file
    # existing means the run finished successfully.
    if os.path.exists(output_path):
        return {"status": "COMPLETED", "exit_code": 0}
    return {"status": "FAILED", "exit_code": 1}


@tool
def branin_metric(
    PATH_TO_OUTPUT: str,
    SIM_OUTPUT_FILE: str,
) -> dict[str, object]:
    """Read the Branin value from a finished run.

    Args:
        PATH_TO_OUTPUT: Run directory of the job.
        SIM_OUTPUT_FILE: Name of the output file the simulation wrote.

    Returns:
        A dict ``{"metric": value}`` as required by SMAUG postprocess tools.
    """
    output_path = os.path.join(os.path.abspath(PATH_TO_OUTPUT), SIM_OUTPUT_FILE)
    with open(output_path, encoding="utf-8") as f:
        result = json.load(f)
    return {"metric": float(result["value"])}


@tool
def cancel_branin_local(job_id: str) -> dict[str, object]:
    """Terminate a local Branin "simulation".

    Cancellation is best-effort and idempotent: a process that has already
    exited is reported as cancelled without error.

    Args:
        job_id: PID returned by ``submit_branin_local``.

    Returns:
        A dict with ``"job_id"``, ``"cancelled"`` and ``"error"`` for logging.
    """
    pid = int(job_id)
    info: dict[str, object] = {"job_id": str(job_id), "cancelled": True, "error": ""}
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except Exception as e:
        info["cancelled"] = False
        info["error"] = str(e)
    proc = _PROCESSES.pop(pid, None)
    if proc is not None:
        # Reap the child so it doesn't remain as a zombie.
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    return info


def _run_simulation(deck_path: str, output_path: str) -> None:
    """Run one Branin "simulation" from a deck and write its output.

    Args:
        deck_path: Path to the JSON deck written by ``setup_branin``.
        output_path: Path of the JSON output file to write.
    """
    with open(deck_path, encoding="utf-8") as f:
        deck = json.load(f)
    time.sleep(float(deck.get("sleep_seconds", 0.0)))
    value = branin(float(deck["x1"]), float(deck["x2"]))
    # Write to a temporary file and rename, so the status tool never sees a
    # partially written output file.
    tmp_path = output_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"x1": deck["x1"], "x2": deck["x2"], "value": value}, f, indent=2)
    os.replace(tmp_path, output_path)
    print(f"branin({deck['x1']}, {deck['x2']}) = {value}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m smaug.tools.toy.branin <deck.json> <output.json>")
    _run_simulation(sys.argv[1], sys.argv[2])
