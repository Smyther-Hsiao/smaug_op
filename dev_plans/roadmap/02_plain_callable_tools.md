# Stage 2: plain-callable tools (LangChain optional)

> **Work package C2** (track C). Owns contract K3 (`ToolAdapter`), which track A
> consumes in stage 3. The scaffolding command `smaug new-toolset` that builds on it is
> in stage 10. See `00_overview.md`, "Parallel tracks".

## Goal

Let users write SMAUG tools (setup, submit, status, postprocess, cancel) as
**plain Python functions**. LangChain `@tool` objects keep working, but
LangChain is no longer required. This removes the most visible point of
friction in the tool contract, and the last reason to depend on LangChain at
runtime.

## Scope

In scope:
- An internal tool adapter.
- Tool validation and invocation going through that adapter.
- The shipped tools (toy, bridge) rewritten as plain functions.
- Updated docs and agent skills.

Out of scope:
- Changing the tool contract itself: the argument names (`PATH_TO_DECK`,
  `DECK_FILE`, `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id`) and the return
  types stay the same.
- Async tool functions. That can be a later addition once stage 3's event
  loop exists.

## Current coupling (verified in the code)

- **Decoration required.** `agents/utils.py:_ensure_decorated` raises
  `TypeError` unless the object is a LangChain tool exposing `.invoke`.
- **Arguments read from `args_schema`.** `_ensure_tool_has_required_args` and
  `_field_list_from_args_schema` read the required arguments from a Pydantic
  v2 `args_schema`.
- **Called through `.invoke(dict)`** in `async_simagent.py` at
  `:656`/`:799` (setup and submit, in worker threads), `:918` (status),
  `:1032` (postprocess) and `:1463` (cancel).
- **Optional arguments are probed** through `args_schema`. These are the
  postprocess `analysis_type`/`return_numeric` hints, and the cancel tool's
  optional `PATH_TO_OUTPUT`/`SIM_OUTPUT_FILE`/extras.
- **Toolpack resolution** (`toolpack.py:112-137`) imports `module:function`
  and runs the same validation.
- **Shipped tools** (`tools/toy/branin.py`, `tools/bridge.py`) and the docs
  (`docs/tool_interface.md`, `agents/skills/create-smaug-toolset/`) are written
  as `@tool`.

## Design

### A `ToolAdapter` (new `src/smaug/tools/adapter.py`)

```python
@dataclass(frozen=True)
class ToolAdapter:
    name: str
    params: Mapping[str, ParamInfo]   # name -> (required, default, annotation)
    accepts_var_kwargs: bool
    _call: Callable[[dict[str, object]], object]

    def accepts(self, arg: str) -> bool: ...
    def require(self, role: str, args: Sequence[str]) -> None: ...  # ValueError
    def invoke(self, kwargs: Mapping[str, object]) -> object: ...
```

Built by `adapt_tool(role, obj)`:
- **A LangChain tool,** recognized by duck typing (it has both `.invoke` and
  `.args_schema`), so `langchain_core` is not imported: parameters come from
  `args_schema` through the existing JSON-schema reader, and calls go through
  `.invoke`.
- **A plain callable** (a function, a bound method, or a `functools.partial`):
  parameters come from `inspect.signature`, and calls are `fn(**kwargs)`.
  `**kwargs` in the signature means "accepts any extra argument".
- **Anything else** raises `TypeError` with a message showing both supported
  forms.

All the probing and validation listed above goes through the adapter:
- `_ensure_decorated` and `_ensure_tool_has_required_args` become
  `adapter.require(...)`;
- `"x" in field_names` becomes `adapter.accepts("x")`;
- `.invoke(...)` becomes `adapter.invoke(...)`.

The adapters are built once, in `AsyncSimAgent.__init__` and in toolpack
resolution, so error messages still name the role (`setup_tool`, and so on).

### Shipped tools

- Rewrite the toy and bridge tools as plain functions. The run-spec argument
  routing (`setup_args`, `submit_args`, and so on) is unchanged.
- Keep one LangChain example and test, to prove backward compatibility.

### Dependencies

`langchain-core` moves to the optional extra `langchain` (see stage 1). The
adapter never imports it. If a user passes a LangChain tool, the user already
has it installed.

## Files to change

- `src/smaug/tools/adapter.py` (new).
- `src/smaug/agents/utils.py`: keep its functions, implemented on top of the
  adapter, for one deprecation cycle.
- `src/smaug/agents/async_simagent.py`: the 5 call sites and the probes.
- `src/smaug/toolpack.py`.
- `src/smaug/tools/toy/branin.py` and `src/smaug/tools/bridge.py`.
- `docs/tool_interface.md`, `docs/tools.md`, `docs/toolpack.md`,
  `examples/toy_cli/`.
- `agents/skills/create-smaug-toolset/SKILL.md` and any shared skill reference
  that shows `@tool`.
- `pyproject.toml`: `langchain-core` moves to an extra.

## Steps

1. Write the adapter and its unit tests: a plain function, `**kwargs`,
   defaults, a `partial`, a bound method, a LangChain tool (only if installed),
   and rejected objects.
2. Route the agent and the toolpack through the adapter, with no behavior
   change. The full suite must pass unchanged.
3. Convert the shipped tools to plain functions, and keep one LangChain-style
   test.
4. Update the docs and skills: plain functions first, LangChain as "also
   supported".
5. Make `langchain-core` optional. CI also runs one job **without** it
   installed.

## Verification

- Full suite in both environments: with `langchain-core` installed and
  without it.
- The toy Branin end-to-end tests run with plain-function tools.
- `deploy_bridge.py check` still validates bridge targets.

## Risks

- **Signature edge cases.** Positional-only parameters are rejected with a
  clear error. A decorated wrapper without `functools.wraps` hides the real
  signature; this is documented.
- **LangChain argument coercion.** LangChain validates and coerces arguments
  through Pydantic; plain functions receive the raw values. Document that
  run-spec values arrive as their YAML types.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-02.1 [OPEN]** Should LangChain `@tool` objects stay supported indefinitely, or get
  a deprecation warning and a removal date?
  - *Recommendation:* Support them indefinitely through the adapter. It costs little, and
    existing toolpacks keep working.
  - *Decision:* _(unanswered)_
- **OQ-02.2 [OPEN]** Should async (`async def`) tool functions be supported once the
  stage 3 event loop exists?
  - *Recommendation:* Yes, as a follow-up in stage 3 or later. Not needed for 0.2.
  - *Decision:* _(unanswered)_

## Exit criteria

- A toolpack made only of plain functions runs end to end.
- Existing `@tool` toolpacks run unchanged.
- SMAUG installs and runs without any LangChain package.
