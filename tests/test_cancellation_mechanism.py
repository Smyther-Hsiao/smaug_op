"""Tests for the real job cancellation mechanism.

These cover the cancellation feature added per
``dev_plans/CANCELLATION_MECHANISM_PLAN.md``:

- ``AsyncSimAgent.cancel_job``: scheduler action (cancel_tool or scancel
  fallback), optimistic local marking, ``reason`` plumbing, and edge cases.
- ``cancel_tool`` validation (decorated + requires ``job_id``).
- Toolpack ``cancel:`` wiring and list-form rejection.
- ``JobInfo.cancel_reason`` registry round-trip.
- ``AsyncSimOptAgent.cancel_all_jobs`` reason plumbing.
- Resume gating: user-cancelled trials are NOT resubmitted; walltime/legacy
  ones are.

Fake LangChain ``@tool``s are defined locally so the tests do not depend on a
real scheduler being present.
"""

import asyncio
import os
import tempfile
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.tools import tool

import smaug.agents.async_simagent as sim_mod
from smaug.agents.async_simagent import AsyncSimAgent, JobInfo, JobStatus
from smaug.agents.async_simoptagent import AsyncSimOptAgent, TrialRecord
from smaug.toolpack import load_toolpack


# --------------------------------------------------------------------------- #
# Minimal fake tools (decorated, with the required standard arg schemas).
# --------------------------------------------------------------------------- #
@tool
def _setup_t(PATH_TO_DECK: str, DECK_FILE: str) -> str:
    """Fake setup tool."""
    return "deck"


@tool
def _submit_t(PATH_TO_DECK: str, DECK_FILE: str) -> str:
    """Fake submit tool."""
    return "1"


@tool
def _status_t(PATH_TO_OUTPUT: str, SIM_OUTPUT_FILE: str, job_id: int) -> dict:
    """Fake job-status tool."""
    return {"status": "RUNNING"}


# Records job_ids passed to the cancel tool so tests can assert invocation.
_CANCEL_CALLS: list[dict[str, object]] = []


@tool
def _cancel_t(job_id: str) -> str:
    """Fake cancel tool that only needs job_id."""
    _CANCEL_CALLS.append({"job_id": job_id})
    return "ok"


@tool
def _cancel_with_output(
    job_id: str, PATH_TO_OUTPUT: str = "", SIM_OUTPUT_FILE: str = ""
) -> str:
    """Fake cancel tool that also declares optional PATH_TO_OUTPUT."""
    _CANCEL_CALLS.append(
        {
            "job_id": job_id,
            "PATH_TO_OUTPUT": PATH_TO_OUTPUT,
            "SIM_OUTPUT_FILE": SIM_OUTPUT_FILE,
        }
    )
    return "ok"


@tool
def _bad_cancel(foo: str) -> str:
    """Fake cancel tool missing the required job_id."""
    return "x"


def _make_agent(workspace: str, *, cancel_tool: object | None = None) -> AsyncSimAgent:
    return AsyncSimAgent(
        setup_tool=_setup_t,
        submit_tool=_submit_t,
        job_status_tool=_status_t,
        workspace=workspace,
        cancel_tool=cancel_tool,
    )


# --------------------------------------------------------------------------- #
# cancel_job with an explicit cancel_tool
# --------------------------------------------------------------------------- #
def test_cancel_job_invokes_cancel_tool() -> None:
    """cancel_job invokes the cancel tool and marks state optimistically."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        agent._active_jobs["42"] = JobInfo(job_id="42", status=JobStatus.RUNNING)

        result = asyncio.run(agent.cancel_job("42", reason="orchestrator_walltime"))

        assert result is True
        # Cancel tool was invoked with the job id.
        assert _CANCEL_CALLS == [{"job_id": "42"}]
        ji = agent.get_job_info("42")
        assert ji.status == JobStatus.CANCELLED
        assert ji.end_time is not None
        assert ji.cancel_reason == "orchestrator_walltime"
        # Moved from active to completed.
        assert "42" not in agent._active_jobs
        assert "42" in agent._completed_jobs


def test_cancel_job_default_reason_is_user() -> None:
    """The default reason (backward-compatible positional call) is 'user'."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        agent._active_jobs["7"] = JobInfo(job_id="7", status=JobStatus.RUNNING)

        assert asyncio.run(agent.cancel_job("7")) is True
        assert agent.get_job_info("7").cancel_reason == "user"


def test_cancel_job_passes_optional_args_when_declared() -> None:
    """A cancel tool declaring PATH_TO_OUTPUT receives it opportunistically."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_with_output)
        agent._active_jobs["9"] = JobInfo(
            job_id="9",
            status=JobStatus.RUNNING,
            run_dir="/some/run/dir",
            sim_output_file="out.txt",
        )

        asyncio.run(agent.cancel_job("9"))

        assert len(_CANCEL_CALLS) == 1
        call = _CANCEL_CALLS[0]
        assert call["job_id"] == "9"
        assert call["PATH_TO_OUTPUT"] == "/some/run/dir"
        assert call["SIM_OUTPUT_FILE"] == "out.txt"


def test_cancel_job_does_not_pass_optional_args_when_absent() -> None:
    """A cancel tool without PATH_TO_OUTPUT does not receive it."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        agent._active_jobs["3"] = JobInfo(
            job_id="3", status=JobStatus.RUNNING, run_dir="/x"
        )
        asyncio.run(agent.cancel_job("3"))
        assert _CANCEL_CALLS == [{"job_id": "3"}]


def test_cancel_job_unknown_returns_false() -> None:
    """Cancelling an unknown job returns False and does not call the tool."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        assert asyncio.run(agent.cancel_job("nope")) is False
        assert _CANCEL_CALLS == []


def test_cancel_job_already_terminal_returns_true_no_call() -> None:
    """An already-terminal job returns True and issues no scheduler call."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        agent._completed_jobs["5"] = JobInfo(job_id="5", status=JobStatus.COMPLETED)
        assert asyncio.run(agent.cancel_job("5")) is True
        assert _CANCEL_CALLS == []


# --------------------------------------------------------------------------- #
# scancel fallback (no explicit cancel_tool)
# --------------------------------------------------------------------------- #
def test_scancel_fallback_invoked_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When scancel is on PATH, the fallback runs it."""
    calls: dict[str, Any] = {}

    def fake_which(name: str) -> str | None:
        return "/usr/bin/scancel" if name == "scancel" else None

    class _Result:
        returncode = 0
        stderr = ""
        stdout = ""

    def fake_run(cmd: list[str], **kwargs: object) -> _Result:
        calls["cmd"] = cmd
        return _Result()

    monkeypatch.setattr(sim_mod.shutil, "which", fake_which)
    monkeypatch.setattr(sim_mod.subprocess, "run", fake_run)

    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp)  # no cancel_tool -> fallback
        agent._active_jobs["11"] = JobInfo(job_id="11", status=JobStatus.RUNNING)
        assert asyncio.run(agent.cancel_job("11")) is True
        assert calls["cmd"] == ["/usr/bin/scancel", "11"]
        assert agent.get_job_info("11").status == JobStatus.CANCELLED


def test_scancel_fallback_local_only_when_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When scancel is not on PATH, no subprocess runs but state is marked."""
    ran = {"called": False}

    monkeypatch.setattr(sim_mod.shutil, "which", lambda name: None)

    def fake_run(cmd: list[str], **kwargs: object) -> None:  # pragma: no cover
        ran["called"] = True

    monkeypatch.setattr(sim_mod.subprocess, "run", fake_run)

    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp)
        agent._active_jobs["12"] = JobInfo(job_id="12", status=JobStatus.RUNNING)
        assert asyncio.run(agent.cancel_job("12")) is True
        assert ran["called"] is False
        assert agent.get_job_info("12").status == JobStatus.CANCELLED


# --------------------------------------------------------------------------- #
# cancel_tool validation
# --------------------------------------------------------------------------- #
def test_cancel_tool_missing_job_id_raises() -> None:
    """A cancel tool without job_id in its schema raises ValueError."""
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ValueError, match="job_id"):
            _make_agent(tmp, cancel_tool=_bad_cancel)


def test_cancel_tool_not_decorated_raises() -> None:
    """A non-decorated cancel tool raises TypeError."""

    def plain_cancel(job_id: str) -> str:  # not a LangChain tool
        return "x"

    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(TypeError):
            _make_agent(tmp, cancel_tool=plain_cancel)


# --------------------------------------------------------------------------- #
# JobInfo.cancel_reason registry round-trip
# --------------------------------------------------------------------------- #
def test_cancel_reason_survives_registry_roundtrip() -> None:
    """cancel_reason persists through save + reload of the registry."""
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, cancel_tool=_cancel_t)
        agent._active_jobs["21"] = JobInfo(job_id="21", status=JobStatus.RUNNING)
        asyncio.run(agent.cancel_job("21", reason="orchestrator_walltime"))

        # New agent instance reading the same registry file.
        agent2 = _make_agent(tmp, cancel_tool=_cancel_t)
        ji = agent2.get_job_info("21")
        assert ji is not None
        assert ji.status == JobStatus.CANCELLED
        assert ji.cancel_reason == "orchestrator_walltime"


# --------------------------------------------------------------------------- #
# get_tool_registry cancel group
# --------------------------------------------------------------------------- #
def test_registry_cancel_group() -> None:
    """The tool registry exposes a 'cancel' group (empty without a tool)."""
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp)
        assert agent.get_tool_registry()["cancel"] == {}

        agent2 = _make_agent(tmp, cancel_tool=_cancel_t)
        assert list(agent2.get_tool_registry()["cancel"].keys()) == [_cancel_t.name]


# --------------------------------------------------------------------------- #
# Toolpack cancel: wiring
# --------------------------------------------------------------------------- #
def _write_toolpack(path: str, workspace: str, *, cancel_line: str = "") -> None:
    lines = [
        "version: 1",
        f"workspace: {workspace}",
        "tools:",
        "  setup: smaug.tools.toy.branin:setup_branin",
        "  submit: smaug.tools.toy.branin:submit_branin_local",
        "  job_status: smaug.tools.toy.branin:check_branin_status",
        "  postprocess: smaug.tools.toy.branin:branin_metric",
    ]
    if cancel_line:
        lines.append(cancel_line)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def test_toolpack_missing_cancel_is_none() -> None:
    """Toolpacks without a cancel key still load; cancel_tool is None."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(tp_path, tmp)
        tp = load_toolpack(tp_path)
        assert tp.cancel_tool is None
        # Agent constructs fine with no cancel tool.
        agent = tp.create_async_simagent()
        assert agent.get_tool_registry()["cancel"] == {}


def test_toolpack_cancel_loads() -> None:
    """A scalar cancel ref loads into a single cancel_tool."""
    from smaug.tools.toy.branin import cancel_branin_local

    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(
            tp_path,
            tmp,
            cancel_line="  cancel: smaug.tools.toy.branin:cancel_branin_local",
        )
        tp = load_toolpack(tp_path)
        assert tp.cancel_tool is cancel_branin_local


def test_toolpack_rejects_list_cancel() -> None:
    """A list-valued cancel ref is rejected with a clear error."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(
            tp_path,
            tmp,
            cancel_line=("  cancel:\n    - smaug.tools.toy.branin:cancel_branin_local"),
        )
        with pytest.raises(ValueError, match="single tool reference"):
            load_toolpack(tp_path)


# --------------------------------------------------------------------------- #
# AsyncSimOptAgent.cancel_all_jobs reason plumbing
# --------------------------------------------------------------------------- #
def _make_opt_agent(tmp: str, sub_ws: str) -> AsyncSimOptAgent:
    """Build a minimal AsyncSimOptAgent backed by a real subagent."""
    sub = AsyncSimAgent(
        setup_tool=_setup_t,
        submit_tool=_submit_t,
        job_status_tool=_status_t,
        workspace=sub_ws,
        cancel_tool=_cancel_t,
    )
    return AsyncSimOptAgent(workspace=os.path.join(tmp, "opt"), sim_agent=sub)


def test_cancel_all_jobs_threads_reason() -> None:
    """cancel_all_jobs sets tr.cancel_reason and JobInfo.cancel_reason."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        sub_ws = os.path.join(tmp, "sub")
        opt = _make_opt_agent(tmp, sub_ws)
        owning = opt._subagent

        # Register two active jobs in the subagent + matching trials.
        owning._active_jobs["100"] = JobInfo(job_id="100", status=JobStatus.RUNNING)
        owning._active_jobs["101"] = JobInfo(job_id="101", status=JobStatus.PENDING)
        trials = [
            TrialRecord(
                trial_id=0, params={}, x_normalized=[], job_id="100", status="RUNNING"
            ),
            TrialRecord(
                trial_id=1, params={}, x_normalized=[], job_id="101", status="PENDING"
            ),
        ]
        # cancel_all_jobs only accesses run.trials and run.owning_agent.
        run = SimpleNamespace(trials=trials, owning_agent=owning)

        asyncio.run(opt.cancel_all_jobs(run, reason="orchestrator_walltime"))

        for tr in trials:
            assert tr.status == "CANCELLED"
            assert tr.cancel_reason == "orchestrator_walltime"
        for jid in ("100", "101"):
            ji = owning.get_job_info(jid)
            assert ji.status == JobStatus.CANCELLED
            assert ji.cancel_reason == "orchestrator_walltime"


def test_cancel_all_jobs_default_reason_user() -> None:
    """cancel_all_jobs defaults to reason='user'."""
    _CANCEL_CALLS.clear()
    with tempfile.TemporaryDirectory() as tmp:
        sub_ws = os.path.join(tmp, "sub")
        opt = _make_opt_agent(tmp, sub_ws)
        owning = opt._subagent
        owning._active_jobs["200"] = JobInfo(job_id="200", status=JobStatus.RUNNING)
        trials = [
            TrialRecord(
                trial_id=0, params={}, x_normalized=[], job_id="200", status="RUNNING"
            ),
        ]
        run = SimpleNamespace(trials=trials, owning_agent=owning)

        asyncio.run(opt.cancel_all_jobs(run))

        assert trials[0].cancel_reason == "user"
        assert owning.get_job_info("200").cancel_reason == "user"


# --------------------------------------------------------------------------- #
# Resume gating selection predicate
# --------------------------------------------------------------------------- #
def _resubmit_selection(trials: list[TrialRecord]) -> tuple[list[int], list[int]]:
    """Mirror the resume gating predicate from AsyncSimOptAgent.resume_run.

    The production predicate lives inline in ``resume_run`` (see
    ``src/smaug/agents/async_simoptagent.py``, the "Resubmit cancelled trials"
    block). It is not independently callable without heavy run-directory
    scaffolding + a background orchestration thread, so we duplicate the exact
    rule here to document and lock it in. If the production predicate changes,
    this test should change with it.

    Returns (to_resubmit_ids, skipped_user_ids).
    """
    to_resubmit = [
        tr.trial_id
        for tr in trials
        if tr.status == "CANCELLED" and tr.cancel_reason != "user"
    ]
    skipped = [
        tr.trial_id
        for tr in trials
        if tr.status == "CANCELLED" and tr.cancel_reason == "user"
    ]
    return to_resubmit, skipped


def test_resume_gating_user_vs_walltime_vs_legacy() -> None:
    """User-cancelled trials are skipped; walltime and legacy None are resubmitted."""
    trials = [
        TrialRecord(
            trial_id=0,
            params={},
            x_normalized=[],
            status="CANCELLED",
            cancel_reason="user",
        ),
        TrialRecord(
            trial_id=1,
            params={},
            x_normalized=[],
            status="CANCELLED",
            cancel_reason="orchestrator_walltime",
        ),
        TrialRecord(
            trial_id=2,
            params={},
            x_normalized=[],
            status="CANCELLED",
            cancel_reason=None,
        ),  # legacy
        TrialRecord(
            trial_id=3, params={}, x_normalized=[], status="COMPLETED", metric=1.0
        ),
    ]
    to_resubmit, skipped = _resubmit_selection(trials)
    assert to_resubmit == [1, 2]
    assert skipped == [0]
