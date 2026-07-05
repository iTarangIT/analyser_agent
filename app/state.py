"""
Shared graph state.

Fable-5 fix (Bug 5): state holds REFERENCES and truncated previews, never full
tables or base64 plots — otherwise every checkpoint row in Postgres carries every
result produced so far. Full outputs live under /tmp/{run_id} (written by the
kernel executor) and are read by the notebook builder at the end.

Accumulating list fields use `operator.add` reducers, because plain TypedDict list
fields are overwritten (not appended) between node returns.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, TypedDict

Status = Literal["executing", "finalizing", "partial", "failed", "completed"]
GuardVerdict = Literal["pass", "reject"]


class ArtifactRef(TypedDict):
    """Pointer to a full output on disk — NOT the payload itself."""
    kind: Literal["table", "plot", "stdout", "cell"]
    cell_id: str
    path: str          # under /tmp/{run_id}
    preview: str       # truncated text preview safe to hand back to the LLM


class ExecutionPreview(TypedDict, total=False):
    status: Literal["success", "error"]
    stdout_preview: str
    table_preview: str          # first ~20 rows, stringified
    row_count: int
    truncated: bool
    error_traceback: str | None
    cell_id: str
    runtime_seconds: float


class AnalysisState(TypedDict, total=False):
    # Identity / handoff contract inputs
    run_id: str
    tenant_id: str
    user_id: str
    problem_statement: str
    seed_context: dict[str, Any] | None      # optional risk-card deep-dive seed

    # Manager output
    manager_plan: dict[str, Any]

    # Schema context (compact text summary, not raw dumps)
    db_schema_context: str
    allowed_tables: list[str]

    # Worker loop
    current_code: str
    guard_verdict: GuardVerdict
    guard_reason: str
    execution_preview: ExecutionPreview
    observations: Annotated[list[str], operator.add]

    # Artifacts (references only)
    artifact_refs: Annotated[list[ArtifactRef], operator.add]

    # Control
    loop_count: int
    status: Status
    final_summary: str
    confidence_note: str
    notebook_s3_key: str
    errors: Annotated[list[dict[str, Any]], operator.add]
