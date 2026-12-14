"""Tests for the toy Branin toolset (``smaug.tools.toy.branin``).

These run the real local "simulation" subprocess end to end, since the toolset
is the public reference example and must work as shipped.
"""

import json
import math
import os
import tempfile
import time

from smaug.tools.toy.branin import (
    BRANIN_MIN,
    branin,
    branin_metric,
    cancel_branin_local,
    check_branin_status,
    setup_branin,
    submit_branin_local,
)


def _wait_until_done(run_dir: str, job_id: str, timeout: float = 30.0) -> str:
    """Poll the status tool until the job leaves RUNNING; return final status."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = check_branin_status.invoke(
            {
                "PATH_TO_OUTPUT": run_dir,
                "SIM_OUTPUT_FILE": "out.json",
                "job_id": int(job_id),
            }
        )["status"]
        if status != "RUNNING":
            return status
        time.sleep(0.1)
    raise AssertionError("toy job did not finish in time")


def test_branin_known_minimum() -> None:
    """The Branin function attains its known minimum at (pi, 2.275)."""
    assert math.isclose(branin(math.pi, 2.275), BRANIN_MIN, abs_tol=1e-5)


def test_full_lifecycle() -> None:
    """Setup, submit, status and postprocess produce the Branin value."""
    with tempfile.TemporaryDirectory() as tmp:
        deck = setup_branin.invoke(
            {
                "x1": 1.0,
                "x2": 2.0,
                "PATH_TO_DECK": tmp,
                "DECK_FILE": "deck.json",
                "sleep_seconds": 0.0,
            }
        )
        with open(deck, encoding="utf-8") as f:
            assert json.load(f)["x1"] == 1.0

        job_id = submit_branin_local.invoke(
            {
                "PATH_TO_DECK": tmp,
                "DECK_FILE": "deck.json",
                "SIM_OUTPUT_FILE": "out.json",
            }
        )
        assert _wait_until_done(tmp, job_id) == "COMPLETED"

        result = branin_metric.invoke(
            {"PATH_TO_OUTPUT": tmp, "SIM_OUTPUT_FILE": "out.json"}
        )
        assert math.isclose(result["metric"], branin(1.0, 2.0))


def test_cancel_marks_job_failed() -> None:
    """Cancelling a running job stops it before it writes output."""
    with tempfile.TemporaryDirectory() as tmp:
        setup_branin.invoke(
            {
                "x1": 0.0,
                "x2": 0.0,
                "PATH_TO_DECK": tmp,
                "DECK_FILE": "deck.json",
                "sleep_seconds": 30.0,
            }
        )
        job_id = submit_branin_local.invoke(
            {
                "PATH_TO_DECK": tmp,
                "DECK_FILE": "deck.json",
                "SIM_OUTPUT_FILE": "out.json",
            }
        )
        info = cancel_branin_local.invoke({"job_id": job_id})
        assert info["cancelled"] is True
        assert _wait_until_done(tmp, job_id) == "FAILED"
        assert not os.path.exists(os.path.join(tmp, "out.json"))
        # Cancelling again is a harmless no-op.
        assert cancel_branin_local.invoke({"job_id": job_id})["cancelled"] is True
