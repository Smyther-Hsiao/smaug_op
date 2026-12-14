"""Tests for the scalar (single-tool) API of the async agents and toolpack.

These cover the single-tool refactor: AsyncSimAgent and AsyncSimOptAgent accept
exactly one setup tool, one optional postprocess tool, and (for the optimizer) a
single sim_agent. The toolpack loader rejects list-valued setup/postprocess refs.
"""

import os
import tempfile

import pytest

from smaug.agents.async_simagent import AsyncSimAgent
from smaug.agents.async_simoptagent import AsyncSimOptAgent
from smaug.toolpack import load_toolpack
from smaug.tools.toy.branin import (
    setup_branin,
    submit_branin_local,
    check_branin_status,
    branin_metric,
)


def _make_agent(workspace: str, *, with_post: bool = True) -> AsyncSimAgent:
    return AsyncSimAgent(
        setup_tool=setup_branin,
        submit_tool=submit_branin_local,
        job_status_tool=check_branin_status,
        workspace=workspace,
        postprocess_tool=branin_metric if with_post else None,
    )


def test_async_simagent_scalar_registry() -> None:
    """AsyncSimAgent exposes single-entry setup/postprocess registries."""
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp)
        reg = agent.get_tool_registry()

        assert list(reg["setup"].keys()) == [setup_branin.name]
        assert list(reg["submit"].keys()) == [submit_branin_local.name]
        assert list(reg["job_status"].keys()) == [check_branin_status.name]
        assert list(reg["postprocess"].keys()) == [branin_metric.name]

        assert agent._setup_name == setup_branin.name
        assert agent._postprocess_name == branin_metric.name
        assert agent._postprocess_tool is branin_metric


def test_async_simagent_no_postprocess() -> None:
    """A run may have no postprocess tool."""
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp, with_post=False)
        reg = agent.get_tool_registry()

        assert reg["postprocess"] == {}
        assert agent._postprocess_tool is None
        assert agent._postprocess_name is None


def test_async_simoptagent_requires_sim_agent() -> None:
    """AsyncSimOptAgent raises ValueError when sim_agent is None."""
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(ValueError):
            AsyncSimOptAgent(workspace=tmp, sim_agent=None)


def test_async_simoptagent_derives_tool_names() -> None:
    """AsyncSimOptAgent derives single setup/postprocess names from sim_agent."""
    with tempfile.TemporaryDirectory() as tmp:
        sub_ws = os.path.join(tmp, "sub")
        agent = _make_agent(sub_ws)
        opt = AsyncSimOptAgent(
            workspace=os.path.join(tmp, "opt"),
            sim_agent=agent,
        )

        assert opt._setup_name == setup_branin.name
        assert opt._postprocess_name == branin_metric.name
        assert opt._subagent is agent


def _write_toolpack(path: str, workspace: str, *, postprocess: str) -> None:
    lines = [
        "version: 1",
        f"workspace: {workspace}",
        "tools:",
        "  setup: smaug.tools.toy.branin:setup_branin",
        "  submit: smaug.tools.toy.branin:submit_branin_local",
        "  job_status: smaug.tools.toy.branin:check_branin_status",
    ]
    lines.append(postprocess)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def test_toolpack_scalar_postprocess_loads() -> None:
    """A scalar postprocess ref loads into a single postprocess_tool."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(
            tp_path,
            tmp,
            postprocess=(
                "  postprocess: smaug.tools.toy.branin:branin_metric"
            ),
        )
        tp = load_toolpack(tp_path)

        assert tp.setup_tool is setup_branin
        assert tp.submit_tool is submit_branin_local
        assert tp.job_status_tool is check_branin_status
        assert tp.postprocess_tool is branin_metric


def test_toolpack_missing_postprocess_is_none() -> None:
    """Postprocess is optional; absence yields None."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(tp_path, tmp, postprocess="")
        tp = load_toolpack(tp_path)

        assert tp.postprocess_tool is None


def test_toolpack_rejects_list_setup() -> None:
    """A list-valued setup ref is rejected with a clear error."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        with open(tp_path, "w", encoding="utf-8") as f:
            f.write(
                "version: 1\n"
                f"workspace: {tmp}\n"
                "tools:\n"
                "  setup:\n"
                "    - smaug.tools.toy.branin:setup_branin\n"
                "  submit: smaug.tools.toy.branin:submit_branin_local\n"
                "  job_status: smaug.tools.toy.branin:check_branin_status\n"
            )
        with pytest.raises(ValueError, match="single tool reference"):
            load_toolpack(tp_path)


def test_toolpack_rejects_list_postprocess() -> None:
    """A list-valued postprocess ref is rejected with a clear error."""
    with tempfile.TemporaryDirectory() as tmp:
        tp_path = os.path.join(tmp, "tp.yaml")
        _write_toolpack(
            tp_path,
            tmp,
            postprocess=(
                "  postprocess:\n"
                "    - smaug.tools.toy.branin:branin_metric"
            ),
        )
        with pytest.raises(ValueError, match="single tool reference"):
            load_toolpack(tp_path)
