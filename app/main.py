"""
FastAPI entry point for the analyser service.

Endpoints (peer to the CRM's POST /api/nbfc/risk/run):
  POST /analysis-runs        -> enqueue a run (background task), return run_id
  GET  /analysis-runs/{id}   -> poll status + presigned notebook URL when done
  GET  /healthz              -> liveness

Auth: every request must present the ANALYSER_SERVICE_TOKEN (the CRM proxy holds it;
the browser never calls this service directly).

Checkpointer: PostgresSaver in the agent_ops schema, opened as a context manager and
.setup() at startup (Fable-5 Bug 6). The compiled graph is stored on app.state.
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from langgraph.checkpoint.postgres import PostgresSaver
from pydantic import BaseModel

from app.config import get_settings
from app.graph import build_graph
from app.runs import create_run, fail_run, finish_run, get_run, init_runs_table
from app.storage.s3 import presigned_url

# Held for the process lifetime so the checkpointer connection stays open.
_checkpointer_cm: Any = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _checkpointer_cm
    get_settings()  # triggers fail-closed validation at startup
    init_runs_table()
    _checkpointer_cm = PostgresSaver.from_conn_string(get_settings().agent_ops_dsn)
    checkpointer = _checkpointer_cm.__enter__()
    checkpointer.setup()  # Bug 6: create checkpoint tables
    app.state.graph = build_graph().compile(checkpointer=checkpointer)
    try:
        yield
    finally:
        if _checkpointer_cm is not None:
            _checkpointer_cm.__exit__(None, None, None)


app = FastAPI(title="iTarang Data-Analyser Agent", lifespan=lifespan)


def require_service_token(authorization: str = Header(default="")) -> None:
    expected = f"Bearer {get_settings().analyser_service_token}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="invalid service token")


class RunRequest(BaseModel):
    tenant_id: str
    user_id: str
    problem_statement: str
    seed_context: dict[str, Any] | None = None
    allowed_tables: list[str] | None = None


def _execute_run(run_id: str, req: RunRequest) -> None:
    try:
        initial: dict[str, Any] = {
            "run_id": run_id,
            "tenant_id": req.tenant_id,
            "user_id": req.user_id,
            "problem_statement": req.problem_statement,
            "seed_context": req.seed_context,
            "allowed_tables": req.allowed_tables or [],
            "loop_count": 0,
            "status": "executing",
        }
        config = {"configurable": {"thread_id": run_id}}
        final_state = app.state.graph.invoke(initial, config=config)
        finish_run(run_id, final_state)
    except Exception as e:  # noqa: BLE001 — background task boundary
        fail_run(run_id, str(e))
    finally:
        # One run -> one kernel session -> kill kernel (no long-lived shared kernels).
        try:
            httpx.post(
                f"{get_settings().kernel_executor_url}/shutdown",
                json={"run_id": run_id},
                timeout=10,
            )
        except httpx.HTTPError:
            pass


@app.post("/analysis-runs", dependencies=[Depends(require_service_token)])
def create_analysis_run(req: RunRequest, background: BackgroundTasks) -> dict[str, str]:
    run_id = str(uuid.uuid4())
    create_run(run_id, req.tenant_id, req.user_id, req.problem_statement, req.seed_context)
    background.add_task(_execute_run, run_id, req)
    return {"run_id": run_id, "status": "queued"}


@app.get("/analysis-runs/{run_id}", dependencies=[Depends(require_service_token)])
def read_analysis_run(run_id: str) -> dict[str, Any]:
    row = get_run(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="run not found")
    notebook_url = None
    if row.get("notebook_s3_key"):
        notebook_url = presigned_url(row["notebook_s3_key"])
    return {
        "run_id": str(row["run_id"]),
        "status": row["status"],
        "final_summary": row.get("final_summary"),
        "confidence_note": row.get("confidence_note"),
        "notebook_s3_key": row.get("notebook_s3_key"),
        "notebook_url": notebook_url,
        "error_message": row.get("error_message"),
    }


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
