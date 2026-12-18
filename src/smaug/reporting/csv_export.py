"""Export completed-trial parameters and metric values from a run to CSV."""

import os
import json
import csv
from typing import Any


def export_params_metrics_csv(run_dir: str, out_path: str | None = None) -> str:
    """Write a CSV of params and metric values for completed jobs in run_dir.

    Columns:
      - job_id
      - <sorted union of parameter keys>
      - metric

    Args:
        run_dir: Path to the run directory containing job_registry.json
        out_path: Optional explicit path for the CSV (defaults to run_dir/metrics.csv)

    Returns:
        The absolute path to the written CSV.

    Raises:
        FileNotFoundError: if job_registry.json is not found.
        ValueError: for malformed registry content.
    """
    run_dir = os.path.abspath(run_dir)
    registry_path = os.path.join(run_dir, "job_registry.json")
    if not os.path.exists(registry_path):
        raise FileNotFoundError(registry_path)

    with open(registry_path, encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict):
        raise ValueError("job_registry.json must be a mapping at the top level")

    completed = data.get("completed_jobs", {})
    # tolerate legacy formats (list) or missing
    if isinstance(completed, list):
        rows_raw = completed
    elif isinstance(completed, dict):
        rows_raw = list(completed.values())
    else:
        rows_raw = []

    # Collect union of parameter keys
    param_keys: set[str] = set()
    normalized_rows: list[dict[str, Any]] = []
    for j in rows_raw:
        if not isinstance(j, dict):
            continue
        job_id = str(j.get("job_id", "")).strip()
        params = j.get("params", {})
        metric = j.get("metric_value", None)
        if not isinstance(params, dict):
            params = {}

        normalized_rows.append({"job_id": job_id, "params": params, "metric": metric})
        param_keys.update(params.keys())

    # Deterministic column order
    param_cols = sorted(param_keys)
    header = ["job_id"] + param_cols + ["metric"]

    if out_path is None:
        out_path = os.path.join(run_dir, "metrics.csv")
    out_path = os.path.abspath(out_path)

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in normalized_rows:
            vals = [row["job_id"]]
            p = row["params"]
            for k in param_cols:
                v = p.get(k, "")
                # render dict/list scalars as JSON for readability
                if isinstance(v, (dict, list)):
                    try:
                        v = json.dumps(v, separators=(",", ":"))
                    except Exception:
                        v = str(v)
                vals.append(v)
            vals.append("" if row["metric"] is None else row["metric"])
            writer.writerow(vals)

    return out_path
