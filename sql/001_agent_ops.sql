-- 001 — agent_ops schema + writable role scoped to it.
-- Hosts LangGraph checkpoints (created by PostgresSaver.setup()) and the
-- analyser's own run-tracking table. Kept separate from the CRM's Drizzle-owned
-- tables so the two schemas' migrations never collide.
--
-- Run against database-1 (sandbox) first. Replace CHANGE_ME before applying.

CREATE SCHEMA IF NOT EXISTS agent_ops;

-- Writable role, scoped to agent_ops ONLY. This is the AGENT_OPS_DSN principal.
-- It must NOT have any grants on the public (CRM) schema.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ops') THEN
    CREATE ROLE agent_ops LOGIN PASSWORD 'CHANGE_ME';
  END IF;
END$$;

GRANT USAGE, CREATE ON SCHEMA agent_ops TO agent_ops;
ALTER DEFAULT PRIVILEGES IN SCHEMA agent_ops
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agent_ops;
ALTER DEFAULT PRIVILEGES IN SCHEMA agent_ops
  GRANT USAGE, SELECT ON SEQUENCES TO agent_ops;

-- Give the agent_ops role a safe default search_path (no public).
ALTER ROLE agent_ops SET search_path = agent_ops;

-- Run-tracking table (also created idempotently by app/runs.py init_runs_table()).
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

CREATE INDEX IF NOT EXISTS analysis_runs_tenant_idx
  ON agent_ops.analysis_runs (tenant_id, started_at DESC);
