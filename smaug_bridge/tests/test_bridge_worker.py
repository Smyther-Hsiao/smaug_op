"""Tests for the smaug_bridge worker, run as a real subprocess.

The worker is launched with ``PYTHONPATH`` pointing at ``smaug_bridge/src`` and
at a temporary directory of fixture tool modules, so no install is needed. This
also exercises the stdout isolation, which can only be observed across a real
process boundary.
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

BRIDGE_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(BRIDGE_SRC))

from smaug_bridge import PROTOCOL_VERSION, RESPONSE_MARKER  # noqa: E402

FIXTURE_MODULE = textwrap.dedent(
    """
    import os

    NOT_CALLABLE = 3

    def add(*, a, b, **kwargs):
        return {"sum": a + b, "extra": sorted(kwargs)}

    def noisy(**kwargs):
        print("python print noise")
        os.system("echo child process noise")
        return "clean"

    def boom(**kwargs):
        raise RuntimeError("kaboom")

    def unserializable(**kwargs):
        return object()
    """
)


@pytest.fixture
def tools_dir(tmp_path: Path) -> Path:
    """Write the fixture tool module into a temporary import directory.

    Args:
        tmp_path: pytest temporary directory.

    Returns:
        The directory containing ``fixture_tools.py``.
    """
    (tmp_path / "fixture_tools.py").write_text(FIXTURE_MODULE)
    return tmp_path


def _run(
    tools_dir: Path,
    *,
    stdin: str = "",
    args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the worker with the bridge source and fixture tools importable.

    Args:
        tools_dir: Directory holding fixture tool modules.
        stdin: Text written to the worker's stdin.
        args: Extra command-line arguments (CLI mode).

    Returns:
        The completed process, with text stdout/stderr.
    """
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(BRIDGE_SRC), str(tools_dir)]))
    return subprocess.run(
        [sys.executable, "-m", "smaug_bridge", *(args or [])],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def _request(
    tools_dir: Path, **fields: object
) -> tuple[dict, subprocess.CompletedProcess]:
    """Send one request in stdin mode and decode the marked response.

    Args:
        tools_dir: Directory holding fixture tool modules.
        **fields: Request fields; ``protocol_version`` defaults to the current one.

    Returns:
        The decoded response and the completed process.
    """
    request = {"protocol_version": PROTOCOL_VERSION, **fields}
    proc = _run(tools_dir, stdin=json.dumps(request))
    lines = proc.stdout.splitlines()
    # Stdout must hold exactly the one marked response line and nothing else.
    assert len(lines) == 1, proc.stdout
    assert lines[0].startswith(RESPONSE_MARKER)
    return json.loads(lines[0][len(RESPONSE_MARKER) :]), proc


def test_call_passes_kwargs_and_returns_result(tools_dir: Path) -> None:
    """A successful call returns the function's JSON result and exit code 0."""
    resp, proc = _request(
        tools_dir,
        method="call",
        target="fixture_tools:add",
        kwargs={"a": 2, "b": 3, "zeta": 1},
    )
    assert resp == {"ok": True, "result": {"sum": 5, "extra": ["zeta"]}}
    assert proc.returncode == 0


def test_method_defaults_to_call_and_dotted_target(tools_dir: Path) -> None:
    """``method`` defaults to call, and the ``pkg.mod.fn`` form also resolves."""
    resp, _ = _request(tools_dir, target="fixture_tools.add", kwargs={"a": 1, "b": 1})
    assert resp["result"]["sum"] == 2


def test_noise_goes_to_stderr(tools_dir: Path) -> None:
    """Python prints and child-process output never reach the response stdout."""
    resp, proc = _request(tools_dir, target="fixture_tools:noisy")
    assert resp == {"ok": True, "result": "clean"}
    assert "python print noise" in proc.stderr
    assert "child process noise" in proc.stderr


def test_exception_becomes_error_response(tools_dir: Path) -> None:
    """Exceptions in the target come back as structured errors, exit code 1."""
    resp, proc = _request(tools_dir, target="fixture_tools:boom")
    assert resp["ok"] is False
    assert resp["error"]["type"] == "RuntimeError"
    assert resp["error"]["message"] == "kaboom"
    assert "kaboom" in resp["error"]["traceback"]
    assert proc.returncode == 1


@pytest.mark.parametrize(
    ("target", "error_type"),
    [
        ("no_such_module_xyz:fn", "ModuleNotFoundError"),
        ("fixture_tools:missing", "AttributeError"),
        ("fixture_tools:NOT_CALLABLE", "TypeError"),
        ("fixture_tools", "ValueError"),
    ],
)
def test_bad_targets(tools_dir: Path, target: str, error_type: str) -> None:
    """Unimportable, missing, non-callable, and malformed targets are reported."""
    resp, _ = _request(tools_dir, target=target)
    assert resp["ok"] is False
    assert resp["error"]["type"] == error_type


def test_unserializable_result(tools_dir: Path) -> None:
    """A non-JSON return value is reported as a TypeError, not a crash."""
    resp, _ = _request(tools_dir, target="fixture_tools:unserializable")
    assert resp["ok"] is False
    assert resp["error"]["type"] == "TypeError"
    assert "non-JSON-serializable" in resp["error"]["message"]


def test_protocol_mismatch(tools_dir: Path) -> None:
    """A request from a different protocol version is rejected."""
    resp, _ = _request(tools_dir, protocol_version=999, target="fixture_tools:add")
    assert resp["ok"] is False
    assert "Protocol version mismatch" in resp["error"]["message"]


def test_bad_json_and_empty_stdin(tools_dir: Path) -> None:
    """Malformed or empty input still yields one marked error response."""
    for stdin in ["{not json", ""]:
        proc = _run(tools_dir, stdin=stdin)
        assert proc.stdout.startswith(RESPONSE_MARKER)
        resp = json.loads(proc.stdout[len(RESPONSE_MARKER) :])
        assert resp["ok"] is False
        assert proc.returncode == 1


def test_ping_request(tools_dir: Path) -> None:
    """``ping`` reports the bridge and interpreter."""
    resp, _ = _request(tools_dir, method="ping")
    info = resp["result"]
    assert info["protocol_version"] == PROTOCOL_VERSION
    assert info["executable"] == sys.executable
    assert isinstance(info["in_venv"], bool)


def test_check_request(tools_dir: Path) -> None:
    """``check`` reports each target separately."""
    resp, _ = _request(
        tools_dir,
        method="check",
        targets=["fixture_tools:add", "fixture_tools:missing"],
    )
    targets = resp["result"]["targets"]
    assert targets[0] == {"target": "fixture_tools:add", "ok": True}
    assert targets[1]["ok"] is False
    assert "AttributeError" in targets[1]["error"]


def test_cli_ping_and_check(tools_dir: Path) -> None:
    """The human-facing CLI prints plain JSON and signals failures by exit code."""
    proc = _run(tools_dir, args=["ping"])
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["protocol_version"] == PROTOCOL_VERSION

    proc = _run(tools_dir, args=["check", "fixture_tools:add"])
    assert proc.returncode == 0

    proc = _run(tools_dir, args=["check", "fixture_tools:add", "nope_xyz:fn"])
    assert proc.returncode == 1
    assert [t["ok"] for t in json.loads(proc.stdout)["targets"]] == [True, False]

    proc = _run(tools_dir, args=["bogus"])
    assert proc.returncode == 2
