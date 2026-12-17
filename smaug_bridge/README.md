# smaug_bridge

A stdlib-only JSON worker that lets SMAUG call tool functions living in a
**secondary Python venv**. That venv holds the simulation dependencies that
cannot (or should not) be installed alongside SMAUG.

You install `smaug_bridge` into the secondary venv, next to your own package of
tool functions. SMAUG then runs `<secondary python> -m smaug_bridge` once per tool
call. It sends one JSON request on stdin and reads one JSON response from stdout.

Install it with the deploy script at the root of the SMAUG checkout, using the
SMAUG venv's Python:

```bash
python deploy_bridge.py install --python /path/to/sim_venv/bin/python
python deploy_bridge.py check --run-spec my.run.yaml
```

The full guide is in `docs/bridge.md` in the SMAUG repository.

## Debugging inside the secondary venv

```bash
/path/to/sim_venv/bin/python -m smaug_bridge ping
/path/to/sim_venv/bin/python -m smaug_bridge check my_sim_tools.setup:make_deck
```

## Tests

```bash
python -m pytest smaug_bridge/tests
```
