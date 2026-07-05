"""
build_notebook node — artifact generator.

Assembles a reproducible .ipynb from the cells/outputs the kernel captured under
/tmp/{run_id}, then uploads it to S3 from the ORCHESTRATOR (never the kernel — the
kernel holds no AWS creds). Returns the S3 key into state for the handoff contract.

The notebook is always built — even for partial/failed runs — with the status
surfaced in the title (Fable-5 Bug 3).
"""
from __future__ import annotations

import json
from pathlib import Path

import nbformat
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook, new_output

from app.config import get_settings
from app.state import AnalysisState
from app.storage.s3 import upload_notebook


def _run_dir(run_id: str) -> Path:
    return Path("/tmp") / run_id


def build_notebook(state: AnalysisState) -> dict:
    run_id = state["run_id"]
    status = state.get("status", "completed")
    plan = state.get("manager_plan", {})

    nb = new_notebook()
    cells = [
        new_markdown_cell(
            f"# Analysis — {plan.get('problem_statement', state.get('problem_statement',''))}\n\n"
            f"**Status:** `{status}`  \n"
            f"**Run:** `{run_id}`  \n"
            f"**Tenant:** `{state.get('tenant_id')}`\n\n"
            f"## Manager interpretation\n```json\n{json.dumps(plan, indent=2)}\n```\n\n"
            f"## Final answer\n{state.get('final_summary','(none)')}\n\n"
            f"## Manager confidence note\n{state.get('confidence_note','(none)')}\n"
        )
    ]

    # Replay captured cells from disk (code + outputs), in order.
    run_dir = _run_dir(run_id)
    cell_files = sorted(run_dir.glob("cell_*.json")) if run_dir.exists() else []
    for cf in cell_files:
        try:
            rec = json.loads(cf.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        code_cell = new_code_cell(source=rec.get("code", ""))
        outputs = []
        if rec.get("stdout"):
            outputs.append(new_output("stream", name="stdout", text=rec["stdout"]))
        for png_b64 in rec.get("plot_pngs", []):
            outputs.append(new_output("display_data", data={"image/png": png_b64}))
        if rec.get("error_traceback"):
            outputs.append(
                new_output(
                    "error",
                    ename="ExecutionError",
                    evalue="cell error",
                    traceback=[rec["error_traceback"]],
                )
            )
        code_cell.outputs = outputs
        cells.append(code_cell)

    cells.append(
        new_markdown_cell(
            "## Reproducibility metadata\n"
            f"- Model: `{get_settings().analyser_openai_model}`\n"
            f"- Iterations: {state.get('loop_count', 0)}\n"
            f"- Data source: read-only RDS (tenant-scoped), IoT telemetry (tenant-scoped)\n"
            "- PII: masked by default; full PII only via nbfc_pii_access_grants dual-approval.\n"
        )
    )
    nb.cells = cells

    local_path = run_dir / "notebook.ipynb"
    run_dir.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, str(local_path))

    s3_key = upload_notebook(run_id=run_id, local_path=str(local_path))
    return {"notebook_s3_key": s3_key}
