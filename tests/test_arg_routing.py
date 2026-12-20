"""Tests that per-tool static args are routed to the correct tool.

Run-specs may carry static ``setup_args``, ``submit_args``,
``check_status_args``, and ``post_args``. These must be delivered ONLY to
their corresponding tool:

- setup_args        -> the SETUP tool (alongside optimizer params)
- submit_args       -> the SUBMIT tool
- check_status_args -> the JOB-STATUS tool
- post_args         -> the POSTPROCESS tool

Crucially, the setup tool is the ONLY tool that should receive the
optimizer-proposed params (e.g. ``lr``, ``steps``). The submit / job-status /
postprocess tools must never be *offered* the optimizer params or each other's
args. This guards against a regression where all four arg dicts (plus the
optimizer params) were merged into a single ``params`` dict passed to the
setup tool.

Note on methodology: LangChain's ``@tool`` silently drops kwargs that are not
declared in a tool's ``args_schema``. That schema-filtering is exactly what
masked the original ``merged_params`` bug at runtime. To detect leakage
regardless of filtering, these tests intercept ``tool.invoke`` and record the
*raw* payload dict the agent hands to each tool, then assert on those raw
keys. The fake tools' signatures also model reality: only the setup tool
declares the optimizer params; the other tools do not.
"""

import asyncio
import tempfile

from langchain_core.tools import tool

from smaug.agents.async_simagent import AsyncSimAgent


# Raw invocation payloads captured per tool role (what the agent passed to
# ``tool.invoke``, before any schema filtering by LangChain).
_invocations: dict[str, dict] = {}


class _RecordingTool:
    """Thin proxy around a LangChain tool that records the raw invoke payload.

    The agent interacts with tools through ``.name``, ``.args_schema``, and
    ``.invoke``. We forward attribute access to the wrapped tool and only
    intercept ``.invoke`` to record the exact dict the agent offers, *before*
    LangChain coerces it against the tool's schema (which would silently drop
    any leaked keys). This lets us assert on what each tool was actually
    offered, not merely what survived schema filtering.
    """

    def __init__(self, role: str, wrapped: object) -> None:
        self._role = role
        self._wrapped = wrapped

    def __getattr__(self, item: str) -> object:
        # Delegate everything (name, args_schema, ...) to the wrapped tool.
        return getattr(self._wrapped, item)

    def invoke(self, payload: object, *args: object, **kwargs: object) -> object:
        """Record the payload under this role, then delegate to the wrapped tool."""
        _invocations[self._role] = (
            dict(payload) if isinstance(payload, dict) else payload
        )
        return self._wrapped.invoke(payload, *args, **kwargs)


@tool
def _setup_capture(
    PATH_TO_DECK: str,
    DECK_FILE: str,
    lr: float | None = None,
    steps: int | None = None,
    sim_title: str | None = None,
) -> str:
    """Fake setup tool.

    Declares the optimizer params (``lr``, ``steps``) plus its own static arg
    (``sim_title``), mirroring a real setup tool that needs both.
    """
    import os

    return os.path.join(PATH_TO_DECK, DECK_FILE)


@tool
def _submit_capture(
    PATH_TO_DECK: str,
    DECK_FILE: str,
    partition: str | None = None,
) -> str:
    """Fake submit tool. Declares only its own static arg (``partition``)."""
    return "2002"


@tool
def _status_capture(
    PATH_TO_OUTPUT: str,
    SIM_OUTPUT_FILE: str,
    job_id: int,
    cluster: str | None = None,
) -> dict:
    """Fake status tool. Declares only its own static arg (``cluster``)."""
    return {"status": "COMPLETED"}


@tool
def _post_capture(
    PATH_TO_OUTPUT: str,
    SIM_OUTPUT_FILE: str,
    metric_name: str | None = None,
) -> dict:
    """Fake postprocess tool. Declares only its own static arg."""
    return {"metric": 1.23}


def _record_invocations(agent: AsyncSimAgent) -> None:
    """Wrap each of the agent's tools in a recording proxy in-place.

    The agent stores tools on private attributes; we swap each for a
    :class:`_RecordingTool` so that every ``invoke`` call records its raw
    payload into ``_invocations`` keyed by role.
    """
    agent._setup_tool = _RecordingTool("setup", agent._setup_tool)
    # setup tool is also indexed by name in a registry used by setup_job.
    agent._setup_registry = {agent._setup_name: agent._setup_tool}
    agent._submit = _RecordingTool("submit", agent._submit)
    agent._job_status_tool = _RecordingTool("status", agent._job_status_tool)
    agent._postprocess_tool = _RecordingTool("post", agent._postprocess_tool)


def _make_agent(workspace: str) -> AsyncSimAgent:
    return AsyncSimAgent(
        setup_tool=_setup_capture,
        submit_tool=_submit_capture,
        job_status_tool=_status_capture,
        postprocess_tool=_post_capture,
        workspace=workspace,
        # A small non-zero poll keeps the job monitor from spinning: with 0 it
        # hogs the GIL and, on Linux, starves the tool worker threads (a
        # 0.6 s test took 50-280 s on 2-CPU CI runners).
        poll_interval=0.01,
    )


def test_submit_job_routes_args_to_correct_tools() -> None:
    """Static args reach only their own tool; optimizer params reach setup only."""
    _invocations.clear()
    with tempfile.TemporaryDirectory() as tmp:
        agent = _make_agent(tmp)
        _record_invocations(agent)

        params = {"lr": 0.1, "steps": 20}
        setup_args = {"sim_title": "trialX"}
        submit_args = {"partition": "gpu"}
        check_status_args = {"cluster": "clusterA"}
        post_args = {"metric_name": "yield"}

        async def _run() -> None:
            await agent.submit_job(
                setup_tool_name="_setup_capture",
                params=params,
                run_dir="trial_0000",
                deck_filename="input.in",
                sim_output_file="sim.output",
                postprocess_tool_name="_post_capture",
                setup_args=setup_args,
                submit_args=submit_args,
                check_status_args=check_status_args,
                post_args=post_args,
            )
            # Let the background monitor run one poll so status/post are invoked.
            if agent._job_monitor_task is not None:
                await agent._job_monitor_task

        asyncio.run(_run())

        # --- Setup tool: optimizer params + setup_args, and nothing else. ---
        setup_call = _invocations["setup"]
        assert setup_call["lr"] == 0.1
        assert setup_call["steps"] == 20
        assert setup_call["sim_title"] == "trialX"
        # Other tools' static args must NOT be offered to the setup tool.
        assert "partition" not in setup_call
        assert "cluster" not in setup_call
        assert "metric_name" not in setup_call

        # --- Submit tool: submit_args only. It must NOT be offered the
        #     optimizer params or any other tool's args. ---
        submit_call = _invocations["submit"]
        assert submit_call["partition"] == "gpu"
        assert "lr" not in submit_call
        assert "steps" not in submit_call
        assert "sim_title" not in submit_call
        assert "cluster" not in submit_call
        assert "metric_name" not in submit_call

        # --- Status tool: check_status_args only, no optimizer params. ---
        status_call = _invocations["status"]
        assert status_call["cluster"] == "clusterA"
        assert "lr" not in status_call
        assert "steps" not in status_call
        assert "sim_title" not in status_call
        assert "partition" not in status_call
        assert "metric_name" not in status_call

        # --- Postprocess tool: post_args only, no optimizer params. ---
        post_call = _invocations["post"]
        assert post_call["metric_name"] == "yield"
        assert "lr" not in post_call
        assert "steps" not in post_call
        assert "sim_title" not in post_call
        assert "partition" not in post_call
        assert "cluster" not in post_call
