"""
jupyter_execute node — the deterministic execution TOOL, not an agent.

It POSTs the current cell to the Jupyter kernel executor service (kernel_service.py,
one persistent ipykernel per run) and stores REFERENCES to the full outputs plus a
truncated preview into state. Full stdout/tables/plots are written under /tmp/{run_id}
by the executor service and read back only by the notebook builder — keeping the
LangGraph checkpoint small (Fable-5 Bug 5).

The kernel — not this process — holds the read-only DB DSN and runs query_rds().
This process never holds AWS creds; S3 upload happens in the notebook builder.
"""
from __future__ import annotations

import httpx

from app.config import get_settings
from app.state import AnalysisState


def jupyter_execute(state: AnalysisState) -> dict:
    settings = get_settings()
    run_id = state["run_id"]
    cell_id = f"cell_{state.get('loop_count', 0):03d}"

    try:
        resp = httpx.post(
            f"{settings.kernel_executor_url}/execute",
            json={
                "run_id": run_id,
                "tenant_id": state["tenant_id"],
                "cell_id": cell_id,
                "code": state.get("current_code", ""),
            },
            timeout=settings.max_cell_runtime_seconds + 10,
        )
        resp.raise_for_status()
        result = resp.json()
    except httpx.HTTPError as e:
        return {
            "execution_preview": {
                "status": "error",
                "cell_id": cell_id,
                "error_traceback": f"executor transport error: {e}",
            },
            "observations": [f"Kernel executor unreachable: {e}"],
            "errors": [{"cell_id": cell_id, "error": str(e)}],
        }

    preview = {
        "status": result.get("status", "error"),
        "cell_id": cell_id,
        "stdout_preview": (result.get("stdout") or "")[:2000],
        "table_preview": (result.get("table_preview") or "")[:2000],
        "row_count": result.get("row_count", 0),
        "truncated": result.get("truncated", False),
        "error_traceback": result.get("error_traceback"),
        "runtime_seconds": result.get("runtime_seconds", 0.0),
    }
    # Only references come back into state; payloads stay on disk under /tmp/{run_id}.
    refs = result.get("artifact_refs", [])
    out: dict = {"execution_preview": preview}
    if refs:
        out["artifact_refs"] = refs
    if preview["status"] == "error" and preview["error_traceback"]:
        out["observations"] = [f"Cell {cell_id} errored: {preview['error_traceback'][:400]}"]
    return out
