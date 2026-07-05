"""
Worker nodes — analyst / code writer / evaluator.

The Worker owns the loop:
    Think -> write code -> execute -> observe -> fix/continue -> verify -> finalize.

Key Fable-5 fixes wired here:
- loop_count is incremented in worker_generate_code (Bug 4): one iteration == one
  generated cell, so guard rejections and execution errors both consume budget.
- worker_evaluate sets status = "finalizing" / "failed" and never lets an exhausted
  loop silently ship a successful-looking notebook (Bug 3 handled in routing + mark_partial).
"""
from __future__ import annotations

import json

from app.llm import make_model
from app.state import AnalysisState

_GEN_SYSTEM = """You are the analyst (Worker). You write ONE Python cell at a time to
make progress on the assignment. A helper `query_rds(sql, params=None)` is injected
into the kernel — it runs a READ-ONLY, tenant-scoped SELECT and returns an object with
.rows (list of dicts), .columns, .row_count, .truncated. Always filter by the tenant:
include `WHERE tenant_id = %(tenant_id)s` and pass params={'tenant_id': TENANT_ID}.

Rules:
- Only SELECT/WITH. No INSERT/UPDATE/DDL. No os/subprocess/network/file access.
- Use pandas (pd) and matplotlib (plt) — already imported. For a chart, call
  plt.savefig-free display: just create the figure; the executor captures it.
- Print concise results; don't dump huge frames.
- Return ONLY the Python code for this next cell, no prose, no markdown fences."""


def worker_generate_code(state: AnalysisState) -> dict:
    model = make_model()
    observations = "\n".join(state.get("observations", [])[-8:])
    prev = state.get("execution_preview", {})
    user = (
        f"Assignment: {json.dumps(state.get('manager_plan', {}))}\n"
        f"TENANT_ID = {state.get('tenant_id')}\n"
        f"Schema:\n{state.get('db_schema_context','')}\n\n"
        f"Recent observations:\n{observations}\n\n"
        f"Last execution: {json.dumps(prev)[:1500]}\n\n"
        "Write the next cell."
    )
    resp = model.invoke([{"role": "system", "content": _GEN_SYSTEM}, {"role": "user", "content": user}])
    code = str(resp.content or "").strip()
    # Strip accidental markdown fences.
    if code.startswith("```"):
        code = code.split("```", 2)[1]
        code = code[len("python"):] if code.lstrip().startswith("python") else code
    return {"current_code": code.strip(), "loop_count": state.get("loop_count", 0) + 1}


_EVAL_SYSTEM = """You are the analyst deciding what to do after running a cell. Return ONLY JSON:
{
  "decision": "continue" | "finalize" | "fail",
  "observation": "1-2 sentences on what the last output showed",
  "final_summary": "if finalize: the analytical answer; else empty"
}
Finalize only when the assignment's success criteria are met."""


def worker_evaluate(state: AnalysisState) -> dict:
    model = make_model()
    prev = state.get("execution_preview", {})
    resp = model.invoke(
        [
            {"role": "system", "content": _EVAL_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"Assignment: {json.dumps(state.get('manager_plan', {}))}\n"
                    f"Last execution: {json.dumps(prev)[:2000]}\n"
                    f"Iteration {state.get('loop_count')}."
                ),
            },
        ]
    )
    text = str(resp.content or "")
    decision, observation, summary = "continue", "", ""
    try:
        parsed = json.loads(text[text.index("{") : text.rindex("}") + 1])
        decision = parsed.get("decision", "continue")
        observation = parsed.get("observation", "")
        summary = parsed.get("final_summary", "")
    except (ValueError, json.JSONDecodeError):
        observation = "Could not parse evaluator output; continuing."

    out: dict = {"observations": [observation]} if observation else {}
    if decision == "finalize":
        out["status"] = "finalizing"
        out["final_summary"] = summary or "Analysis complete."
    elif decision == "fail":
        out["status"] = "failed"
        out["final_summary"] = summary or "Analysis could not be completed."
    else:
        out["status"] = "executing"
    return out


def mark_partial(state: AnalysisState) -> dict:
    """Fable-5 Bug 3: iteration budget exhausted != success."""
    return {
        "status": "partial",
        "final_summary": (
            state.get("final_summary")
            or "Iteration budget exhausted before the analysis converged. Partial results only."
        ),
        "observations": ["Iteration budget exhausted before convergence."],
    }
