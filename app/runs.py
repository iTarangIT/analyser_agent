"""
Run-tracking persistence in the agent_ops schema (separate from LangGraph
checkpoints and separate from the CRM's Drizzle-owned tables).

This is the analyser's own audit/status store. The CRM keeps its OWN linkage row
(nbfc_analysis_runs) via Drizzle when it proxies a run — we do not write CRM tables
from here (schema ownership stays with the CRM).
"""
from __future__ import annotations

import json
from typing import Any

import psycopg

from app.config import get_settings

_DDL = """
CREATE SCHEMA IF NOT EXISTS agent_ops;
CREATE TABLE IF NOT EXISTS agent_ops.analysis_runs (
    run_id            uuid PRIMARY KEY,
    tenant_id         text NOT NULL,
    user_id           text NOT NULL,
    problem_statement text NOT NULL,
    seed_context      jsonb,
    status            text NOT NULL DEFAULT 'queued',
    final_summary     text,
    confidence_note   text,
    notebook_s3_key   text,
    error_message     text,
    started_at        timestamptz NOT NULL DEFAULT now(),
    completed_at      timestamptz
);
"""


def _connect() -> psycopg.Connection:
    return psycopg.connect(get_settings().agent_ops_dsn, autocommit=True)


def init_runs_table() -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(_DDL)


def create_run(run_id: str, tenant_id: str, user_id: str, problem: str, seed: dict | None) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO agent_ops.analysis_runs
               (run_id, tenant_id, user_id, problem_statement, seed_context, status)
               VALUES (%s, %s, %s, %s, %s, 'queued')""",
            (run_id, tenant_id, user_id, problem, json.dumps(seed) if seed else None),
        )


def finish_run(run_id: str, state: dict[str, Any]) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE agent_ops.analysis_runs
               SET status=%s, final_summary=%s, confidence_note=%s,
                   notebook_s3_key=%s, completed_at=now()
               WHERE run_id=%s""",
            (
                state.get("status", "completed"),
                state.get("final_summary"),
                state.get("confidence_note"),
                state.get("notebook_s3_key"),
                run_id,
            ),
        )


def fail_run(run_id: str, message: str) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE agent_ops.analysis_runs SET status='failed', error_message=%s, "
            "completed_at=now() WHERE run_id=%s",
            (message, run_id),
        )


def get_run(run_id: str) -> dict[str, Any] | None:
    from psycopg.rows import dict_row

    with psycopg.connect(get_settings().agent_ops_dsn, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM agent_ops.analysis_runs WHERE run_id=%s", (run_id,))
        return cur.fetchone()
