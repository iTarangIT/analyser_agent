"""
The analyser LangGraph — corrected MVP topology (folds in the Fable-5 review).

    START
      -> manager_plan
      -> load_schema_context
      -> worker_generate_code        (increments loop_count)
      -> code_guard
           pass   -> jupyter_execute
           reject -> worker_generate_code     (Bug 2: guard has a real reject path)
      -> jupyter_execute
      -> worker_evaluate
           finalizing -> build_notebook
           failed     -> build_notebook       (notebook still built, marked failed)
           loop >= MAX -> mark_partial         (Bug 3: exhaustion != success)
           else       -> worker_generate_code
      -> mark_partial -> build_notebook
      -> build_notebook
      -> manager_final_review
      -> END

No approval subsystem for the read-only MVP (Fable-5 §4 — cut until a write role
exists). Checkpointer is PostgresSaver in the agent_ops schema, set up with .setup()
via the context manager in app/main.py (Bug 6).
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.config import get_settings
from app.db.schema_context import DEFAULT_ALLOWED_TABLES, load_schema_context
from app.nodes.executor import jupyter_execute
from app.nodes.guard import code_guard
from app.nodes.manager import manager_final_review, manager_plan
from app.nodes.notebook import build_notebook
from app.nodes.worker import mark_partial, worker_evaluate, worker_generate_code
from app.state import AnalysisState


def _load_schema_context_node(state: AnalysisState) -> dict:
    allowed = state.get("allowed_tables") or DEFAULT_ALLOWED_TABLES
    return {"allowed_tables": allowed, "db_schema_context": load_schema_context(allowed)}


def route_after_guard(state: AnalysisState) -> str:
    return "jupyter_execute" if state.get("guard_verdict") == "pass" else "worker_generate_code"


def route_after_worker(state: AnalysisState) -> str:
    status = state.get("status")
    if status == "finalizing":
        return "build_notebook"
    if status == "failed":
        return "build_notebook"
    if state.get("loop_count", 0) >= get_settings().max_loops:
        return "mark_partial"
    return "worker_generate_code"


def build_graph():
    g = StateGraph(AnalysisState)
    g.add_node("manager_plan", manager_plan)
    g.add_node("load_schema_context", _load_schema_context_node)
    g.add_node("worker_generate_code", worker_generate_code)
    g.add_node("code_guard", code_guard)
    g.add_node("jupyter_execute", jupyter_execute)
    g.add_node("worker_evaluate", worker_evaluate)
    g.add_node("mark_partial", mark_partial)
    g.add_node("build_notebook", build_notebook)
    g.add_node("manager_final_review", manager_final_review)

    g.add_edge(START, "manager_plan")
    g.add_edge("manager_plan", "load_schema_context")
    g.add_edge("load_schema_context", "worker_generate_code")
    g.add_edge("worker_generate_code", "code_guard")
    g.add_conditional_edges(
        "code_guard",
        route_after_guard,
        {"jupyter_execute": "jupyter_execute", "worker_generate_code": "worker_generate_code"},
    )
    g.add_edge("jupyter_execute", "worker_evaluate")
    g.add_conditional_edges(
        "worker_evaluate",
        route_after_worker,
        {
            "worker_generate_code": "worker_generate_code",
            "build_notebook": "build_notebook",
            "mark_partial": "mark_partial",
        },
    )
    g.add_edge("mark_partial", "build_notebook")
    g.add_edge("build_notebook", "manager_final_review")
    g.add_edge("manager_final_review", END)
    return g
