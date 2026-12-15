"""The smaug_bridge worker: one JSON request in, one JSON response out.

Request mode (how SMAUG uses it): ``python -m smaug_bridge`` with no arguments
reads a single JSON object from stdin::

    {"protocol_version": 1, "method": "call",
     "target": "my_pkg.mod:fn", "kwargs": {...}}

and writes a single response line, prefixed with
:data:`smaug_bridge.RESPONSE_MARKER`, to stdout::

    {"ok": true, "result": <JSON value returned by fn>}
    {"ok": false, "error": {"type": "...", "message": "...", "traceback": "..."}}

Supported methods are ``call`` (the default), ``ping`` (report versions and the
interpreter), and ``check`` (report whether each of ``"targets"`` imports and is
callable).

CLI mode (for humans debugging inside the secondary venv)::

    python -m smaug_bridge ping
    python -m smaug_bridge check my_pkg.mod:fn [my_pkg.mod:other ...]

prints indented JSON without the marker.

In both modes, the real stdout is reserved for the response. Everything else
(``print()`` in user code, C extensions, child processes) is redirected to
stderr. See :func:`_reserve_stdout`.
"""

import importlib
import json
import os
import platform
import sys
import traceback
from collections.abc import Callable
from typing import TextIO

from smaug_bridge import PROTOCOL_VERSION, RESPONSE_MARKER, __version__


def resolve_target(ref: str) -> Callable[..., object]:
    """Import and return the callable named by a target reference.

    Accepts the same two forms as SMAUG toolpack references:
    ``"pkg.mod:attr"`` and ``"pkg.mod.attr"``. The attribute part may itself be
    dotted (e.g. ``"pkg.mod:Class.method"``).

    Args:
        ref: Target reference string.

    Returns:
        The resolved callable.

    Raises:
        ValueError: If ``ref`` is malformed.
        ImportError: If the module cannot be imported.
        AttributeError: If the attribute does not exist.
        TypeError: If the resolved object is not callable.
    """
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(f"Target must be a non-empty string, got {ref!r}")

    if ":" in ref:
        module_name, _, attr_path = ref.partition(":")
    else:
        module_name, _, attr_path = ref.rpartition(".")
    if not module_name or not attr_path:
        raise ValueError(
            f"Malformed target {ref!r}; expected 'pkg.mod:fn' or 'pkg.mod.fn'"
        )

    obj: object = importlib.import_module(module_name)
    for part in attr_path.split("."):
        obj = getattr(obj, part)

    if not callable(obj):
        raise TypeError(f"Target {ref!r} resolved to non-callable {obj!r}")
    return obj


def bridge_info() -> dict[str, object]:
    """Describe this bridge install and the interpreter it runs in.

    Returns:
        Versions, the interpreter path, its prefix, and whether it is in a venv.
    """
    return {
        "bridge_version": __version__,
        "protocol_version": PROTOCOL_VERSION,
        "python_version": platform.python_version(),
        "executable": sys.executable,
        "prefix": sys.prefix,
        "in_venv": sys.prefix != sys.base_prefix,
    }


def check_targets(targets: list[str]) -> list[dict[str, object]]:
    """Report whether each target imports and resolves to a callable.

    Failures are reported per target rather than raised, so one bad target does
    not hide the status of the others.

    Args:
        targets: Target reference strings.

    Returns:
        One ``{"target", "ok"[, "error"]}`` record per target, in order.
    """
    report: list[dict[str, object]] = []
    for ref in targets:
        try:
            resolve_target(ref)
        except Exception as exc:  # every failure is reportable
            report.append(
                {"target": ref, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
            )
        else:
            report.append({"target": ref, "ok": True})
    return report


def handle_request(request: object) -> dict[str, object]:
    """Execute one decoded request and return the success payload.

    Args:
        request: The decoded JSON request.

    Returns:
        ``{"ok": True, "result": ...}``.

    Raises:
        ValueError: If the request is malformed or the protocol version differs.
        TypeError: If a ``call`` target returns a non-JSON-serializable value.
        Exception: Anything raised by the target function itself.
    """
    if not isinstance(request, dict):
        raise ValueError("Request must be a JSON object")

    version = request.get("protocol_version")
    if version != PROTOCOL_VERSION:
        raise ValueError(
            f"Protocol version mismatch: request has {version!r}, this "
            f"smaug_bridge ({__version__}) speaks {PROTOCOL_VERSION}. Reinstall "
            "smaug_bridge from the same SMAUG checkout (deploy_bridge.py install)."
        )

    method = request.get("method", "call")

    if method == "ping":
        return {"ok": True, "result": bridge_info()}

    if method == "check":
        targets = request.get("targets")
        if not isinstance(targets, list) or not all(
            isinstance(t, str) for t in targets
        ):
            raise ValueError("'check' requires 'targets': a list of strings")
        return {
            "ok": True,
            "result": {"bridge": bridge_info(), "targets": check_targets(targets)},
        }

    if method == "call":
        kwargs = request.get("kwargs", {})
        if not isinstance(kwargs, dict):
            raise ValueError("'kwargs' must be a JSON object")
        fn = resolve_target(request.get("target"))
        result = fn(**kwargs)
        # Fail here, with a clear message, rather than while writing the response.
        try:
            json.dumps(result)
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"Target {request['target']!r} returned a non-JSON-serializable "
                f"value of type {type(result).__name__}: {exc}"
            ) from exc
        return {"ok": True, "result": result}

    raise ValueError(f"Unknown method {method!r}; expected call, ping, or check")


def _error_response(exc: BaseException) -> dict[str, object]:
    """Build the failure payload for an exception.

    Args:
        exc: The exception raised while handling the request.

    Returns:
        ``{"ok": False, "error": {...}}`` including the formatted traceback.
    """
    return {
        "ok": False,
        "error": {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": "".join(traceback.format_exception(exc)),
        },
    }


def _reserve_stdout() -> TextIO:
    """Keep the real stdout for the response and send everything else to stderr.

    Duplicating file descriptor 1 and then pointing fd 1 at stderr (instead of
    only swapping ``sys.stdout``) also catches output from C extensions and child
    processes, which write to fd 1 directly. ``sys.stdout`` still wraps fd 1, so
    Python-level ``print()`` follows it to stderr too.

    Returns:
        A text stream on the original stdout, for the response only.
    """
    sys.stdout.flush()
    response_fd = os.dup(1)
    os.dup2(2, 1)
    # stdout was block-buffered (it was a pipe); line-buffer it now that it feeds
    # stderr, so user prints interleave in order with child-process output.
    sys.stdout.reconfigure(line_buffering=True)
    return os.fdopen(response_fd, "w", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Run the worker in request mode (no args) or CLI mode (``ping``/``check``).

    Args:
        argv: Command-line arguments, excluding the program name. Defaults to
            ``sys.argv[1:]``.

    Returns:
        Process exit code: 0 on success; 1 on failure, or when ``check`` finds a
        target that does not resolve; 2 on CLI usage errors.
    """
    args = sys.argv[1:] if argv is None else argv
    out = _reserve_stdout()

    if args:
        return _cli(args, out)

    try:
        raw = sys.stdin.read()
        if not raw.strip():
            raise ValueError("Empty request on stdin")
        response = handle_request(json.loads(raw))
    except BaseException as exc:  # always answer with JSON
        response = _error_response(exc)

    # The response may still be unserializable in exotic cases (e.g. a target
    # that raised an exception whose str() fails); degrade to an error payload
    # rather than dying without a response.
    try:
        line = json.dumps(response)
    except (TypeError, ValueError) as exc:
        line = json.dumps(_error_response(exc))
    out.write(RESPONSE_MARKER + line + "\n")
    out.flush()
    return 0 if response.get("ok") is True else 1


def _cli(args: list[str], out: TextIO) -> int:
    """Handle the human-facing ``ping`` and ``check`` subcommands.

    Args:
        args: Command-line arguments, excluding the program name.
        out: The reserved real stdout.

    Returns:
        Process exit code.
    """
    command, rest = args[0], args[1:]
    if command == "ping" and not rest:
        payload: dict[str, object] = bridge_info()
        code = 0
    elif command == "check" and rest:
        report = check_targets(rest)
        payload = {"bridge": bridge_info(), "targets": report}
        code = 0 if all(r["ok"] for r in report) else 1
    else:
        print(
            "usage: python -m smaug_bridge            (JSON request on stdin)\n"
            "       python -m smaug_bridge ping\n"
            "       python -m smaug_bridge check pkg.mod:fn [pkg.mod:fn ...]",
            file=sys.stderr,
        )
        return 2

    out.write(json.dumps(payload, indent=2) + "\n")
    out.flush()
    return code
