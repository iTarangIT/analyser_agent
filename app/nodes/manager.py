"""
Manager nodes — business owner / planner.

The Manager converts the business question into an analytical assignment and, at
the end, judges (advisory only, no retry loop for MVP — Fable-5 Bug 7) whether the
result answers the original problem.
"""
from __future__ import annotations

import json

from app.llm import make_model
from app.state import AnalysisState

_PLAN_SYSTEM = """You are the Manager of a data-analysis run for an NBFC that finances
IoT-instrumented e-rickshaws in India. Convert the user's question into a crisp
analytical assignment. You do NOT write SQL or Python.

Return ONLY a JSON object:
{
  "problem_statement": "restated, unambiguous",
  "business_context": "one line",
  "success_criteria": ["...", "..."],
  "risk_level": "readonly",
  "output_format": "summary + notebook"
}"""


def manager_plan(state: AnalysisState) -> dict:
    model = make_model()
    seed = state.get("seed_context")
    seed_line = f"\nRisk-card seed context: {json.dumps(seed)}" if seed else ""
    resp = model.invoke(
        [
            {"role": "system", "content": _PLAN_SYSTEM},
            {
                "role": "user",
                "content": f"Question: {state.get('problem_statement', '')}{seed_line}",
            },
        ]
    )
    text = str(resp.content or "")
    try:
        match = text[text.index("{") : text.rindex("}") + 1]
        plan = json.loads(match)
    except (ValueError, json.JSONDecodeError):
        plan = {
            "problem_statement": state.get("problem_statement", ""),
            "risk_level": "readonly",
            "output_format": "summary + notebook",
        }
    return {"manager_plan": plan, "status": "executing", "loop_count": 0}


_REVIEW_SYSTEM = """You are the Manager reviewing the analyst's final result. Judge
whether it answers the original problem. Return ONLY JSON:
{ "confidence_note": "1-2 sentences on how well this answers the question and any caveat" }"""


def manager_final_review(state: AnalysisState) -> dict:
    # Advisory only — no edge back into the loop for the MVP.
    model = make_model()
    resp = model.invoke(
        [
            {"role": "system", "content": _REVIEW_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"Original problem: {state.get('problem_statement','')}\n"
                    f"Final summary: {state.get('final_summary','')}\n"
                    f"Run status: {state.get('status','')}"
                ),
            },
        ]
    )
    text = str(resp.content or "")
    note = text
    try:
        match = text[text.index("{") : text.rindex("}") + 1]
        note = json.loads(match).get("confidence_note", text)
    except (ValueError, json.JSONDecodeError):
        pass
    final_status = state.get("status")
    if final_status not in ("partial", "failed"):
        final_status = "completed"
    return {"confidence_note": note, "status": final_status}
