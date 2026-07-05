-- 002 — the READ boundary. This is the actual security control (not the SQL guard).
--
-- The existing dashboard_ro role (iot_stack/schema.sql) has SELECT grants but is
-- MISSING the session-level read-only flag, a statement timeout, and the
-- REVOKE TEMPORARY/CREATE hardening. Add them. If you prefer a dedicated
-- principal for the analyser, create `agent_readonly` here instead and grant it
-- SELECT only on the masked views from 003 (recommended for PII minimisation).
--
-- Apply to the CRM database (database-1 sandbox first). Replace <db>/CHANGE_ME.

-- Option A: harden the existing dashboard_ro (reuse).
-- Option B (recommended for PII): a dedicated analyser role that can only see
--           masked views. Uncomment to use.
-- DO $$ BEGIN
--   IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='agent_readonly') THEN
--     CREATE ROLE agent_readonly LOGIN PASSWORD 'CHANGE_ME';
--   END IF;
-- END$$;

-- --- The hardening that actually matters ------------------------------------
-- (Replace `dashboard_ro` with `agent_readonly` if you took Option B above.)
ALTER ROLE dashboard_ro SET default_transaction_read_only = on;
ALTER ROLE dashboard_ro SET statement_timeout = '60s';
ALTER ROLE dashboard_ro SET idle_in_transaction_session_timeout = '30s';

-- Remove the ability to create temp tables or objects in public.
REVOKE TEMPORARY ON DATABASE postgres FROM dashboard_ro;   -- edit db name if not `postgres`
REVOKE CREATE ON SCHEMA public FROM dashboard_ro;

-- With no write grants + read-only session + timeout, a malicious or confused
-- query cannot mutate anything or hang the DB regardless of what the guard missed.
