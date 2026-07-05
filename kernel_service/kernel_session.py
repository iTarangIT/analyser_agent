"""
One persistent IPython kernel per analysis run.

Why a real kernel (jupyter_client + ipykernel) rather than exec(): we get
`display_data` (matplotlib plots, rich tables) captured for free, which the
notebook builder needs. An exec()-based executor silently loses every chart
(Fable-5 §3, executor implementation note).

Lifecycle rule from the plan: one run -> one kernel session -> save notebook ->
kill kernel. No shared long-lived kernels across runs (data-leakage risk).

The kernel bootstraps a `query_rds()` helper bound to the read-only DSN. That DSN
is the ONLY credential in the kernel. It holds no AWS creds; S3 upload happens in
the orchestrator after the kernel dies.
"""
from __future__ import annotations

import json
import queue
from pathlib import Path
from typing import Any

from jupyter_client.manager import KernelManager

# Bootstrap code executed once per kernel: imports + the injected read-only helper.
# query_rds runs inside the kernel against AGENT_RDS_DSN_RO, forcing a read-only
# session and capping rows — the same guarantees as app/db/readonly.py.
_BOOTSTRAP = r"""
import os, json
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import psycopg
from psycopg.rows import dict_row

_RO_DSN = os.environ["AGENT_RDS_DSN_RO"]
_MAX_ROWS = int(os.environ.get("MAX_ROWS_PER_QUERY", "50000"))
_TIMEOUT_S = int(os.environ.get("MAX_CELL_RUNTIME_SECONDS", "120"))

class _QueryResult:
    def __init__(self, rows, columns, truncated):
        self.rows = rows
        self.columns = columns
        self.row_count = len(rows)
        self.truncated = truncated
    def to_df(self):
        return pd.DataFrame(self.rows, columns=self.columns)

def query_rds(sql, params=None):
    conn = psycopg.connect(_RO_DSN, row_factory=dict_row, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW is_superuser")
            if str((cur.fetchone() or {}).get("is_superuser")).lower() in ("on","true","yes","1"):
                raise RuntimeError("read connection is a superuser session; refusing")
            cur.execute("SET default_transaction_read_only = on")
            cur.execute("SET statement_timeout = '%ds'" % _TIMEOUT_S)
        with conn.cursor(name="k_ro") as cur:
            cur.execute(sql, params or {})
            fetched = cur.fetchmany(_MAX_ROWS + 1)
            truncated = len(fetched) > _MAX_ROWS
            rows = fetched[:_MAX_ROWS]
            cols = [d.name for d in cur.description] if cur.description else []
        return _QueryResult(rows, cols, truncated)
    finally:
        conn.close()
"""


class KernelSession:
    def __init__(self, run_id: str, env: dict[str, str], timeout_s: int) -> None:
        self.run_id = run_id
        self.timeout_s = timeout_s
        self.run_dir = Path("/tmp") / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._km = KernelManager()
        self._km.start_kernel(env={**env})
        self._kc = self._km.client()
        self._kc.start_channels()
        self._kc.wait_for_ready(timeout=30)
        self._run_code(_BOOTSTRAP)  # prime the helper; ignore its (empty) output

    def execute(self, cell_id: str, code: str) -> dict[str, Any]:
        result = self._run_code(code)
        # Persist the full cell record to /tmp/{run_id}/cell_xxx.json for the
        # notebook builder. State only ever sees references + previews.
        record = {"cell_id": cell_id, "code": code, **result}
        (self.run_dir / f"{cell_id}.json").write_text(json.dumps(record))

        table_preview = ""
        if result.get("stdout"):
            table_preview = result["stdout"][:2000]
        return {
            "status": "error" if result.get("error_traceback") else "success",
            "stdout": result.get("stdout", ""),
            "table_preview": table_preview,
            "row_count": 0,
            "truncated": False,
            "error_traceback": result.get("error_traceback"),
            "runtime_seconds": result.get("runtime_seconds", 0.0),
            "artifact_refs": [
                {"kind": "cell", "cell_id": cell_id, "path": str(self.run_dir / f"{cell_id}.json"),
                 "preview": table_preview}
            ],
        }

    def _run_code(self, code: str) -> dict[str, Any]:
        msg_id = self._kc.execute(code)
        stdout_parts: list[str] = []
        plot_pngs: list[str] = []
        error_tb: str | None = None
        elapsed = 0.0

        while True:
            try:
                msg = self._kc.get_iopub_msg(timeout=self.timeout_s)
            except queue.Empty:
                error_tb = f"cell timed out after {self.timeout_s}s"
                break
            if msg["parent_header"].get("msg_id") != msg_id:
                continue
            mtype = msg["msg_type"]
            content = msg["content"]
            if mtype == "stream":
                stdout_parts.append(content.get("text", ""))
            elif mtype in ("display_data", "execute_result"):
                data = content.get("data", {})
                if "image/png" in data:
                    plot_pngs.append(data["image/png"])
                elif "text/plain" in data:
                    stdout_parts.append(data["text/plain"] + "\n")
            elif mtype == "error":
                error_tb = "\n".join(content.get("traceback", []))
            elif mtype == "status" and content.get("execution_state") == "idle":
                break

        return {
            "stdout": "".join(stdout_parts),
            "plot_pngs": plot_pngs,
            "error_traceback": error_tb,
            "runtime_seconds": elapsed,
        }

    def shutdown(self) -> None:
        try:
            self._kc.stop_channels()
        finally:
            self._km.shutdown_kernel(now=True)
