"""
Jupyter kernel executor service — the deterministic execution tool.

Runs INSIDE the hardened container (non-root, read-only FS except /tmp/{run_id},
egress locked to RDS + IoT only). One kernel per run_id, created lazily and killed
on /shutdown. This service holds ONLY the read-only DB DSN — never AWS creds.

Endpoints:
  POST /execute    {run_id, tenant_id, cell_id, code} -> {status, stdout, plot refs...}
  POST /shutdown   {run_id} -> kills that run's kernel
  GET  /healthz
"""
from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from kernel_service.kernel_session import KernelSession

app = FastAPI(title="analyser-kernel-executor")

# run_id -> KernelSession. In production, one run per container is safest; this
# in-process map supports the low-concurrency MVP.
_sessions: dict[str, KernelSession] = {}

# Only these vars are forwarded into the kernel. AWS creds are deliberately absent.
_KERNEL_ENV_KEYS = ("AGENT_RDS_DSN_RO", "MAX_ROWS_PER_QUERY", "MAX_CELL_RUNTIME_SECONDS")


class ExecuteRequest(BaseModel):
    run_id: str
    tenant_id: str
    cell_id: str
    code: str


class ShutdownRequest(BaseModel):
    run_id: str


def _kernel_env() -> dict[str, str]:
    return {k: os.environ[k] for k in _KERNEL_ENV_KEYS if k in os.environ}


@app.post("/execute")
def execute(req: ExecuteRequest) -> dict[str, Any]:
    session = _sessions.get(req.run_id)
    if session is None:
        timeout = int(os.environ.get("MAX_CELL_RUNTIME_SECONDS", "120"))
        session = KernelSession(req.run_id, env=_kernel_env(), timeout_s=timeout)
        _sessions[req.run_id] = session
    return session.execute(req.cell_id, req.code)


@app.post("/shutdown")
def shutdown(req: ShutdownRequest) -> dict[str, str]:
    session = _sessions.pop(req.run_id, None)
    if session is not None:
        session.shutdown()
    return {"status": "shutdown"}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
