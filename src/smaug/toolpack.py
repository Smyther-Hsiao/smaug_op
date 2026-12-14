"""Interface to standardized tools.

This module provides a small loader for a "toolpack" YAML file that declares
simulation tools (setup/submit/job_status/postprocess) and default parameters
for wiring an AsyncSimAgent (and optionally an AsyncSimOptAgent).

Features

- Load YAML from path or text.
- Import callables by dotted path (``module:attr`` or ``module.attr``).
- Validate that imported callables are LangChain tools and expose required
  args using the existing helpers from ``smaug.agents.utils``.
- Provide a small resolved object with the imported tools and defaults.
- Convenience factory to instantiate an AsyncSimAgent.
"""

import os
import importlib
from dataclasses import dataclass

import yaml

# Validation helpers from shared utilities
from smaug.agents.utils import (
    _ensure_decorated,
    _ensure_tool_has_required_args,
)

# Optional dependencies are imported lazily in helpers
@dataclass
class SimAgentDefaults:
    """Default initialization args for SimAgent."""
    workspace_subdir: str = "sim_agent"
    poll_interval: int = 60
    default_deck_filename: str = "input.in"
    default_output_filename: str = "sim.output"
    max_concurrent_jobs: int | None = None  # optional; not always provided


@dataclass
class ToolpackResolved:
    """Generator class for tools."""
    # Paths and defaults
    workspace: str
    sim_agent: SimAgentDefaults
    # Imported tools
    setup_tool: object
    submit_tool: object
    job_status_tool: object
    postprocess_tool: object | None
    # Optional cancel tool used by AsyncSimAgent.cancel_job to terminate
    # scheduler jobs. When None, the agent uses its built-in scancel fallback.
    cancel_tool: object | None
    # Extra section we keep verbatim for future sbatch integration
    slurm_orchestrator: dict
    # Raw parsed YAML
    raw: dict

    # ------------------------- Convenience factories ------------------------
    def create_async_simagent(
            self,
            ) -> object:
        """Instantiate an AsyncSimAgent using this toolpack."""
        from smaug.agents.async_simagent import AsyncSimAgent  # local import

        kwargs = dict(
            workspace=os.path.join(
                self.workspace, self.sim_agent.workspace_subdir
            ),
            setup_tool=self.setup_tool,
            submit_tool=self.submit_tool,
            job_status_tool=self.job_status_tool,
            postprocess_tool=self.postprocess_tool,
            cancel_tool=self.cancel_tool,
            poll_interval=self.sim_agent.poll_interval,
            default_deck_filename=self.sim_agent.default_deck_filename,
            default_output_filename=self.sim_agent.default_output_filename,
        )
        if self.sim_agent.max_concurrent_jobs is not None:
            kwargs["max_concurrent_jobs"] = int(self.sim_agent.max_concurrent_jobs)

        return AsyncSimAgent(**kwargs)


# ------------------------------- Load helpers ------------------------------
def _split_ref(ref: str) -> tuple[str, str]:
    """Split a reference string into (module, attr) parts.

    Supports "module:attr" and "module.attr" styles. Raises ValueError on
    malformed input.
    """
    if ":" in ref:
        mod, attr = ref.split(":", 1)
    else:
        # rsplit to handle nested attrs rarely used
        parts = ref.rsplit(".", 1)
        if len(parts) != 2:
            raise ValueError(
                f"Invalid reference '{ref}', expected module:attr "
                "or module.attr"
                )
        mod, attr = parts[0], parts[1]
    mod = mod.strip()
    attr = attr.strip()
    if not mod or not attr:
        raise ValueError(f"Invalid reference '{ref}', empty module or attribute")

    return mod, attr


def _import_ref(ref: str) -> object:
    mod, attr = _split_ref(ref)
    module = importlib.import_module(mod)
    try:
        return getattr(module, attr)
    except AttributeError as e:
        raise ImportError(
            f"Attribute '{attr}' not found in module '{mod}'"
        ) from e


def _validate_tools(
    *,
    setup_tool: object,
    submit_tool: object,
    job_status_tool: object,
    postprocess_tool: object | None,
    cancel_tool: object | None = None,
) -> None:
    # Setup tool must be decorated and require PATH_TO_DECK, DECK_FILE
    _ensure_decorated("setup", setup_tool)
    _ensure_tool_has_required_args(
        "setup", setup_tool, ["PATH_TO_DECK", "DECK_FILE"]
    )

    # Submit tool must be decorated and require PATH_TO_DECK, DECK_FILE
    _ensure_decorated("submit", submit_tool)
    _ensure_tool_has_required_args("submit", submit_tool, ["PATH_TO_DECK", "DECK_FILE"])

    # Job status must be decorated and require PATH_TO_OUTPUT, SIM_OUTPUT_FILE, job_id
    _ensure_decorated("job_status", job_status_tool)
    _ensure_tool_has_required_args(
        "job_status",
        job_status_tool,
        ["PATH_TO_OUTPUT", "SIM_OUTPUT_FILE", "job_id"],
    )

    # Postprocess tool (optional) must be decorated and require
    # PATH_TO_OUTPUT, SIM_OUTPUT_FILE
    if postprocess_tool is not None:
        _ensure_decorated("postprocess", postprocess_tool)
        _ensure_tool_has_required_args(
            "postprocess", postprocess_tool, ["PATH_TO_OUTPUT", "SIM_OUTPUT_FILE"]
        )

    # Cancel tool (optional) must be decorated and require job_id. Only job_id
    # is mandatory (sufficient for SLURM scancel); a tool MAY additionally
    # declare PATH_TO_OUTPUT / SIM_OUTPUT_FILE for other environments, which the
    # agent passes opportunistically.
    if cancel_tool is not None:
        _ensure_decorated("cancel", cancel_tool)
        _ensure_tool_has_required_args("cancel", cancel_tool, ["job_id"])


# ------------------------------- Public API --------------------------------
def load_toolpack(path: str) -> ToolpackResolved:
    """Load and resolve a toolpack YAML file.

    The expected YAML structure is approximately::

        version: 1
        workspace: ./async_opt_branin
        sim_agent:
          workspace_subdir: sim_agent
          poll_interval: 10
          default_deck_filename: branin_deck.json
          default_output_filename: branin_output.json
        tools:
          setup: smaug.tools.toy.branin:setup_branin
          submit: smaug.tools.toy.branin:submit_branin_local
          job_status: smaug.tools.toy.branin:check_branin_status
          postprocess: smaug.tools.toy.branin:branin_metric
          # Optional. When omitted, cancellation uses a built-in SLURM scancel
          # fallback (or local-only bookkeeping if scancel is unavailable).
          cancel: smaug.tools.toy.branin:cancel_branin_local
        slurm_orchestrator:
          partition: standard
          time: "72:00:00"
          cpus_per_task: 1
          mem: "4G"

    Returns:
        ToolpackResolved with imported, validated tools and defaults.

    Raises:
        FileNotFoundError, yaml.YAMLError, ImportError, ValueError
    """
    if not os.path.exists(path):
        raise FileNotFoundError(path)

    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    if not isinstance(data, dict):
        raise ValueError("toolpack YAML must be a mapping at the top level")

    # version (optional, default 1)
    version = int(data.get("version", 1))
    if version != 1:
        raise ValueError(f"Unsupported toolpack version: {version}")

    # workspace
    workspace = data.get("workspace")
    if not workspace:
        raise ValueError("'workspace' must be provided in toolpack YAML")
    workspace_abs = os.path.abspath(workspace)

    # sim_agent defaults (optional)
    sim_node = data.get("sim_agent") or {}
    if not isinstance(sim_node, dict):
        raise ValueError("'sim_agent' must be a mapping if provided")
    sim_defaults = SimAgentDefaults(
        workspace_subdir=str(sim_node.get("workspace_subdir", "sim_agent")),
        poll_interval=int(sim_node.get("poll_interval", 60)),
        default_deck_filename=str(sim_node.get("default_deck_filename", "input.in")),
        default_output_filename=str(
            sim_node.get("default_output_filename", "sim.output")
            ),
        max_concurrent_jobs=(
            int(sim_node["max_concurrent_jobs"])
            if "max_concurrent_jobs" in sim_node
            else None
        ),
    )

    # tools block (required)
    tools_node = data.get("tools")
    if not isinstance(tools_node, dict):
        raise ValueError("'tools' section is required and must be a mapping")

    if (
        "setup" not in tools_node
        or "submit" not in tools_node
        or "job_status" not in tools_node
    ):
        raise ValueError("'tools' must contain 'setup', 'submit', and 'job_status'")

    # Setup ref (required, scalar). Reject lists under the single-tool model.
    setup_ref = tools_node.get("setup")
    if isinstance(setup_ref, (list, tuple, set)):
        raise ValueError(
            "'tools.setup' must be a single tool reference, not a list. "
            "Each run uses exactly one setup tool; supply a single ref "
            "(e.g. 'module:function_name')."
        )

    # Postprocess ref (optional, scalar). Reject lists.
    post_ref = tools_node.get("postprocess")
    if isinstance(post_ref, (list, tuple, set)):
        raise ValueError(
            "'tools.postprocess' must be a single tool reference, not a list. "
            "Each run uses exactly one postprocess tool; supply a single ref "
            "(e.g. 'module:function_name')."
        )

    # Cancel ref (optional, scalar). Reject lists like setup/postprocess: a run
    # uses at most one cancel tool.
    cancel_ref = tools_node.get("cancel")
    if isinstance(cancel_ref, (list, tuple, set)):
        raise ValueError(
            "'tools.cancel' must be a single tool reference, not a list. "
            "Each run uses at most one cancel tool; supply a single ref "
            "(e.g. 'module:function_name')."
        )

    # Import tools
    setup_tool = _import_ref(str(setup_ref))
    submit_tool = _import_ref(str(tools_node["submit"]))
    job_status_tool = _import_ref(str(tools_node["job_status"]))
    postprocess_tool = (
        _import_ref(str(post_ref)) if post_ref is not None else None
    )
    cancel_tool = (
        _import_ref(str(cancel_ref)) if cancel_ref is not None else None
    )

    # Validate tools with required args
    _validate_tools(
        setup_tool=setup_tool,
        submit_tool=submit_tool,
        job_status_tool=job_status_tool,
        postprocess_tool=postprocess_tool,
        cancel_tool=cancel_tool,
    )

    # slurm_orchestrator (optional; keep as-is)
    slurm_orch = tools_node.get("slurm_orchestrator")
    # The example nests slurm_orchestrator at the top level, not under tools
    # so prefer top-level if present
    if "slurm_orchestrator" in data:
        slurm_orch = data.get("slurm_orchestrator")
    if slurm_orch is None:
        slurm_orch = {}
    if not isinstance(slurm_orch, dict):
        raise ValueError("'slurm_orchestrator' must be a mapping if provided")

    return ToolpackResolved(
        workspace=workspace_abs,
        sim_agent=sim_defaults,
        setup_tool=setup_tool,
        submit_tool=submit_tool,
        job_status_tool=job_status_tool,
        postprocess_tool=postprocess_tool,
        cancel_tool=cancel_tool,
        slurm_orchestrator=slurm_orch,
        raw=data,
    )
