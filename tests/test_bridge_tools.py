"""Tests for the bridge tools (``smaug.tools.bridge``) and ``deploy_bridge.py``.

These run the real ``smaug_bridge`` worker as a subprocess. The "secondary venv"
is simulated with the current interpreter plus a ``bridge_preamble`` that exports
``PYTHONPATH`` to ``smaug_bridge/src`` and to a temporary directory of
plain-function fixture tools. This exercises the ``bash -lc`` preamble path that
HPC users rely on, without installing anything.
"""

import asyncio
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import textwrap
import venv
from pathlib import Path
from types import ModuleType

import pytest
from langchain_core.tools import BaseTool

from smaug.agents.async_simagent import JobStatus
from smaug.tools import bridge
from smaug.tools.bridge import (
    BRIDGE_CONTROL_KEYS,
    BridgeError,
    build_command,
    call_bridge,
    check_bridge,
    check_status_bridge,
    ping_bridge,
    post_bridge,
    sanitized_env,
    setup_bridge,
    submit_bridge,
)
from smaug.toolpack import load_toolpack

REPO_ROOT = Path(__file__).resolve().parents[1]
BRIDGE_SRC = REPO_ROOT / "smaug_bridge" / "src"

# Plain functions as a user would write them in the secondary venv: no SMAUG or
# LangChain imports, keyword arguments in, JSON-serializable values out.
FIXTURE_TOOLS = textwrap.dedent(
    """
    import json
    import os

    def make_deck(*, PATH_TO_DECK, DECK_FILE, **kwargs):
        print("setup noise on stdout")
        path = os.path.join(PATH_TO_DECK, DECK_FILE)
        with open(path, "w") as f:
            json.dump(kwargs, f)
        return path

    def submit(*, PATH_TO_DECK, DECK_FILE, **kwargs):
        with open(os.path.join(PATH_TO_DECK, "submit_kwargs.json"), "w") as f:
            json.dump(kwargs, f)
        return 4242

    def status(*, PATH_TO_OUTPUT, SIM_OUTPUT_FILE, job_id, **kwargs):
        return {"status": "COMPLETED", "exit_code": 0, "job_id": job_id}

    def metric(*, PATH_TO_OUTPUT, SIM_OUTPUT_FILE, **kwargs):
        with open(os.path.join(PATH_TO_OUTPUT, "deck.json")) as f:
            deck = json.load(f)
        return {"metric": deck["x1"] * 2.0}

    def echo(**kwargs):
        return kwargs

    def returns(value=None, **kwargs):
        return value

    def missing_deck(**kwargs):
        return "/definitely/not/a/real/deck/path.txt"

    def boom(**kwargs):
        raise RuntimeError("kaboom")

    def sleep(seconds, **kwargs):
        import time
        time.sleep(seconds)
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
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "fixture_tools.py").write_text(FIXTURE_TOOLS)
    return tools


@pytest.fixture
def preamble(tools_dir: Path) -> str:
    """Shell preamble making the worker and fixture tools importable.

    Args:
        tools_dir: Directory holding the fixture tools.

    Returns:
        A ``bridge_preamble`` value.
    """
    path = os.pathsep.join([str(BRIDGE_SRC), str(tools_dir)])
    return f"export PYTHONPATH={shlex.quote(path)}"


def _control(preamble: str, target: str) -> dict[str, object]:
    """Build the bridge control keys for one tool.

    Args:
        preamble: Preamble from the fixture.
        target: Fixture function name.

    Returns:
        A ``*_args``-style dict of control keys.
    """
    return {
        "bridge_python": sys.executable,
        "bridge_preamble": preamble,
        "bridge_target": f"fixture_tools:{target}",
    }


def _load_bridge_worker_package() -> ModuleType:
    """Import ``smaug_bridge/__init__.py`` from source, without installing it.

    Returns:
        The ``smaug_bridge`` package module.
    """
    spec = importlib.util.spec_from_file_location(
        "_smaug_bridge_src", BRIDGE_SRC / "smaug_bridge" / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_deploy_script() -> ModuleType:
    """Import the repo-root ``deploy_bridge.py`` as a module.

    Returns:
        The ``deploy_bridge`` module.
    """
    spec = importlib.util.spec_from_file_location(
        "deploy_bridge", REPO_ROOT / "deploy_bridge.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------
# Protocol and launcher
# --------------------------------------------------------------------------


def test_protocol_constants_match_worker() -> None:
    """The client's copies of the protocol constants match the worker's."""
    worker = _load_bridge_worker_package()
    assert bridge.PROTOCOL_VERSION == worker.PROTOCOL_VERSION
    assert bridge.RESPONSE_MARKER == worker.RESPONSE_MARKER


def test_build_command_without_and_with_preamble() -> None:
    """No preamble means no shell; a preamble uses bash -lc and silences it."""
    assert build_command("/v/bin/python", ["-m", "smaug_bridge"]) == [
        "/v/bin/python",
        "-m",
        "smaug_bridge",
    ]
    cmd = build_command("/v/bin/python", ["-m", "smaug_bridge"], "module load x")
    assert cmd[:2] == ["/bin/bash", "-lc"]
    assert "module load x" in cmd[2]
    assert "1>&2" in cmd[2]
    assert cmd[2].endswith("exec /v/bin/python -m smaug_bridge")


def test_sanitized_env_strips_slurm(monkeypatch: pytest.MonkeyPatch) -> None:
    """SLURM_/SRUN_ variables are removed; overlays still apply."""
    monkeypatch.setenv("SLURM_JOB_ID", "1")
    monkeypatch.setenv("SRUN_CPUS_PER_TASK", "2")
    monkeypatch.setenv("KEEP_ME", "yes")
    env = sanitized_env({"SLURM_OVERRIDE": "explicit"})
    assert "SLURM_JOB_ID" not in env
    assert "SRUN_CPUS_PER_TASK" not in env
    assert env["KEEP_ME"] == "yes"
    assert env["SLURM_OVERRIDE"] == "explicit"


def test_worker_does_not_inherit_slurm_vars(
    monkeypatch: pytest.MonkeyPatch, preamble: str
) -> None:
    """The worker process really runs without the orchestrator's SLURM vars."""
    monkeypatch.setenv("SLURM_JOB_ID", "999")
    result = call_bridge(
        sys.executable,
        "os:getenv",
        {"key": "SLURM_JOB_ID", "default": "absent"},
        preamble=preamble,
    )
    assert result == "absent"


def test_ping_and_check(preamble: str) -> None:
    """Ping reports the interpreter; check reports each target separately."""
    info = ping_bridge(sys.executable, preamble=preamble)
    assert info["protocol_version"] == bridge.PROTOCOL_VERSION

    report = check_bridge(
        sys.executable, ["fixture_tools:echo", "fixture_tools:nope"], preamble=preamble
    )
    assert [t["ok"] for t in report["targets"]] == [True, False]


def test_no_preamble_path() -> None:
    """Without a preamble the interpreter runs directly (no shell)."""
    # PYTHONPATH must come from the parent environment in this mode.
    env_path = os.pathsep.join([str(BRIDGE_SRC), os.environ.get("PYTHONPATH", "")])
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = env_path
    try:
        assert call_bridge(sys.executable, "json:dumps", {"obj": [1]}) == "[1]"
    finally:
        if old is None:
            del os.environ["PYTHONPATH"]
        else:
            os.environ["PYTHONPATH"] = old


def test_missing_worker_gives_install_hint(tmp_path: Path) -> None:
    """If smaug_bridge is not importable the error points at deploy_bridge.py."""
    # Probe a fresh process, not this one: other test modules put
    # smaug_bridge/src on this session's sys.path. Only a real install into the
    # test interpreter defeats the test.
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, sys; s = importlib.util.find_spec('smaug_bridge'); "
            "sys.exit(0 if s is not None and s.origin is not None else 1)",
        ],
        cwd=tmp_path,
        env=sanitized_env(),
    )
    if probe.returncode == 0:
        pytest.skip("smaug_bridge is installed in the test interpreter")
    with pytest.raises(BridgeError, match="deploy_bridge.py install"):
        # cwd without a smaug_bridge directory, so nothing can shadow-import it.
        bridge.run_bridge(sys.executable, {"method": "ping"}, cwd=str(tmp_path))


def test_target_exception_is_reported(preamble: str) -> None:
    """A failing target surfaces its type, message, and remote traceback."""
    with pytest.raises(BridgeError, match="RuntimeError: kaboom") as excinfo:
        call_bridge(sys.executable, "fixture_tools:boom", {}, preamble=preamble)
    assert "worker traceback" in str(excinfo.value)


def test_timeout(preamble: str) -> None:
    """A hung worker is killed after the timeout."""
    with pytest.raises(BridgeError, match="timed out"):
        call_bridge(
            sys.executable,
            "fixture_tools:sleep",
            {"seconds": 30},
            preamble=preamble,
            timeout_s=1,
        )


# --------------------------------------------------------------------------
# LangChain tools
# --------------------------------------------------------------------------


def test_tools_are_langchain_tools() -> None:
    """The four bridge tools are LangChain tools with the expected names."""
    for t, name in [
        (setup_bridge, "setup_bridge"),
        (submit_bridge, "submit_bridge"),
        (check_status_bridge, "check_status_bridge"),
        (post_bridge, "post_bridge"),
    ]:
        assert isinstance(t, BaseTool)
        assert t.name == name


def test_setup_forwards_kwargs_and_strips_control_keys(
    tmp_path: Path, preamble: str
) -> None:
    """Extra kwargs survive LangChain; control keys never reach the target."""
    deck_dir = tmp_path / "new" / "deck_dir"  # does not exist yet
    deck = setup_bridge.invoke(
        {
            "PATH_TO_DECK": str(deck_dir),
            "DECK_FILE": "deck.json",
            "x1": 1.5,
            "title": "trial",
            "bridge_timeout_s": 60,
            **_control(preamble, "make_deck"),
        }
    )
    assert deck == str((deck_dir / "deck.json").resolve())
    written = json.loads(Path(deck).read_text())
    assert written == {"x1": 1.5, "title": "trial"}
    assert not BRIDGE_CONTROL_KEYS & written.keys()


def test_setup_rejects_bad_results(tmp_path: Path, preamble: str) -> None:
    """Setup must return an existing deck path."""
    base = {"PATH_TO_DECK": str(tmp_path), "DECK_FILE": "d"}
    with pytest.raises(BridgeError, match="does not exist"):
        setup_bridge.invoke({**base, **_control(preamble, "missing_deck")})
    with pytest.raises(BridgeError, match="deck path string"):
        setup_bridge.invoke({**base, "value": 3, **_control(preamble, "returns")})


def test_submit_converts_int_job_id(tmp_path: Path, preamble: str) -> None:
    """An integer job id becomes a string; submit kwargs pass through."""
    job_id = submit_bridge.invoke(
        {
            "PATH_TO_DECK": str(tmp_path),
            "DECK_FILE": "d",
            "job_script": "run.sh",
            **_control(preamble, "submit"),
        }
    )
    assert job_id == "4242"
    sent = json.loads((tmp_path / "submit_kwargs.json").read_text())
    assert sent == {"job_script": "run.sh"}


@pytest.mark.parametrize("value", [None, True, ""])
def test_submit_rejects_bad_job_ids(
    tmp_path: Path, preamble: str, value: object
) -> None:
    """None, bools, and empty strings are not job ids."""
    with pytest.raises(BridgeError, match="job id"):
        submit_bridge.invoke(
            {
                "PATH_TO_DECK": str(tmp_path),
                "DECK_FILE": "d",
                "value": value,
                **_control(preamble, "returns"),
            }
        )


def test_status_and_post(tmp_path: Path, preamble: str) -> None:
    """Status needs status/exit_code; post needs a dict."""
    out = {"PATH_TO_OUTPUT": str(tmp_path), "SIM_OUTPUT_FILE": "o"}
    status = check_status_bridge.invoke(
        {**out, "job_id": "7", **_control(preamble, "status")}
    )
    assert status == {"status": "COMPLETED", "exit_code": 0, "job_id": "7"}

    with pytest.raises(BridgeError, match="'status' and 'exit_code'"):
        check_status_bridge.invoke(
            {
                **out,
                "job_id": "7",
                "value": {"status": "X"},
                **_control(preamble, "returns"),
            }
        )
    with pytest.raises(BridgeError, match="must return a dict"):
        post_bridge.invoke({**out, "value": 1.0, **_control(preamble, "returns")})


def test_relative_bridge_python_rejected(tmp_path: Path) -> None:
    """bridge_python must be absolute so runs do not depend on the cwd."""
    with pytest.raises(BridgeError, match="absolute path"):
        post_bridge.invoke(
            {
                "PATH_TO_OUTPUT": str(tmp_path),
                "SIM_OUTPUT_FILE": "o",
                "bridge_python": "venv/bin/python",
                "bridge_target": "fixture_tools:echo",
            }
        )


def test_missing_control_key_is_a_validation_error(tmp_path: Path) -> None:
    """Forgetting bridge_target fails schema validation before any launch."""
    with pytest.raises(Exception, match="bridge_target"):
        post_bridge.invoke(
            {
                "PATH_TO_OUTPUT": str(tmp_path),
                "SIM_OUTPUT_FILE": "o",
                "bridge_python": sys.executable,
            }
        )


# --------------------------------------------------------------------------
# End to end: toolpack + AsyncSimAgent
# --------------------------------------------------------------------------


def test_end_to_end_through_toolpack_and_agent(tmp_path: Path, preamble: str) -> None:
    """A toolpack of bridge tools runs a full trial through AsyncSimAgent."""
    toolpack = tmp_path / "bridge.toolpack.yaml"
    toolpack.write_text(
        textwrap.dedent(
            f"""
            version: 1
            workspace: {tmp_path / "ws"}
            sim_agent:
              workspace_subdir: .
              poll_interval: 0
              default_deck_filename: deck.json
              default_output_filename: out.txt
            tools:
              setup: smaug.tools.bridge:setup_bridge
              submit: smaug.tools.bridge:submit_bridge
              job_status: smaug.tools.bridge:check_status_bridge
              postprocess: smaug.tools.bridge:post_bridge
            """
        )
    )
    agent = load_toolpack(str(toolpack)).create_async_simagent()

    async def _run() -> str:
        job_id = await agent.submit_job(
            setup_tool_name="setup_bridge",
            params={"x1": 3.0},
            run_dir="trial_0000",
            deck_filename="deck.json",
            sim_output_file="out.txt",
            postprocess_tool_name="post_bridge",
            setup_args=_control(preamble, "make_deck"),
            submit_args=_control(preamble, "submit"),
            check_status_args=_control(preamble, "status"),
            post_args=_control(preamble, "metric"),
        )
        if agent._job_monitor_task is not None:
            await agent._job_monitor_task
        return job_id

    job_id = asyncio.run(_run())
    assert job_id == "4242"
    info = agent.get_job_info(job_id)
    assert info.status == JobStatus.COMPLETED
    assert info.metric_value == pytest.approx(6.0)


# --------------------------------------------------------------------------
# deploy_bridge.py
# --------------------------------------------------------------------------


def test_deploy_install_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    """--dry-run prints the pip command and installs nothing."""
    deploy = _load_deploy_script()
    code = deploy.main(
        [
            "install",
            "--python",
            sys.executable,
            "--editable",
            "--pip-arg=--no-build-isolation",
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "-m pip install -e" in out
    assert str(REPO_ROOT / "smaug_bridge") in out
    assert "--no-build-isolation" in out


def test_deploy_validate_probe() -> None:
    """Old interpreters, non-venvs, and missing pip are refused."""
    deploy = _load_deploy_script()
    good = {"version": [3, 11, 0], "in_venv": True, "has_pip": True, "prefix": "/v"}
    deploy.validate_probe(good)
    with pytest.raises(deploy.DeployError, match="Python >= 3.11"):
        deploy.validate_probe({**good, "version": [3, 10, 9]})
    with pytest.raises(deploy.DeployError, match="not inside a venv"):
        deploy.validate_probe({**good, "in_venv": False})
    with pytest.raises(deploy.DeployError, match="pip"):
        deploy.validate_probe({**good, "has_pip": False})


def test_deploy_probe_current_interpreter() -> None:
    """The probe reads the version and venv status of a real interpreter."""
    deploy = _load_deploy_script()
    probe = deploy.probe_interpreter(sys.executable, None)
    assert tuple(probe["version"]) == tuple(sys.version_info[:3])
    assert probe["in_venv"] == (sys.prefix != sys.base_prefix)


def test_deploy_rejects_relative_python() -> None:
    """--python must be absolute."""
    deploy = _load_deploy_script()
    assert deploy.main(["install", "--python", "bin/python", "--dry-run"]) == 1


def test_deploy_check_targets(capsys: pytest.CaptureFixture[str], preamble: str) -> None:
    """Check with explicit targets reports each one and sets the exit code."""
    deploy = _load_deploy_script()
    base = ["check", "--python", sys.executable, "--preamble", preamble]
    assert deploy.main([*base, "fixture_tools:echo"]) == 0
    assert deploy.main([*base, "fixture_tools:echo", "no_such_mod_xyz:fn"]) == 1
    out = capsys.readouterr().out
    assert "OK" in out and "FAIL" in out and "ModuleNotFoundError" in out


def test_deploy_check_run_spec(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], preamble: str
) -> None:
    """Check --run-spec verifies each *_args block's target with its own config."""
    deploy = _load_deploy_script()
    spec = {
        "setup_args": _control(preamble, "make_deck"),
        "submit_args": {**_control(preamble, "submit"), "job_script": "run.sh"},
        "check_status_args": _control(preamble, "status"),
        "post_args": _control(preamble, "metric"),
    }
    run_spec = tmp_path / "ok.run.yaml"
    run_spec.write_text(json.dumps(spec))  # JSON is valid YAML
    assert deploy.main(["check", "--run-spec", str(run_spec)]) == 0
    assert capsys.readouterr().out.count("OK  ") == 4

    spec["post_args"] = {"bridge_target": "fixture_tools:metric"}  # no python
    spec["submit_args"]["bridge_target"] = "fixture_tools:not_there"
    run_spec.write_text(json.dumps(spec))
    assert deploy.main(["check", "--run-spec", str(run_spec)]) == 1
    out = capsys.readouterr().out
    assert "bridge_python is not set" in out
    assert "not_there" in out

    empty = tmp_path / "empty.run.yaml"
    empty.write_text("goal: max\n")
    assert deploy.main(["check", "--run-spec", str(empty)]) == 1


def test_deploy_check_usage_errors() -> None:
    """Check needs either --run-spec or --python plus targets, not both."""
    deploy = _load_deploy_script()
    with pytest.raises(SystemExit):
        deploy.main(["check", "fixture_tools:echo"])
    with pytest.raises(SystemExit):
        deploy.main(["check", "--run-spec", "x.yaml", "--python", sys.executable])


@pytest.mark.skipif(
    os.environ.get("SMAUG_BRIDGE_TEST_INSTALL") != "1",
    reason="real pip install needs network access; set SMAUG_BRIDGE_TEST_INSTALL=1",
)
def test_deploy_real_install_into_fresh_venv(tmp_path: Path) -> None:
    """Install into a brand-new venv, then ping and check through the bridge."""
    venv.create(tmp_path / "sim_venv", with_pip=True)
    python = str(tmp_path / "sim_venv" / "bin" / "python")
    deploy = REPO_ROOT / "deploy_bridge.py"

    proc = subprocess.run(
        [sys.executable, str(deploy), "install", "--python", python],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    proc = subprocess.run(
        [sys.executable, str(deploy), "check", "--python", python, "json:dumps"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
