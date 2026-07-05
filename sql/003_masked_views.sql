-- 003 — masked analytical views. PII minimisation (plan §5).
--
-- The analyser reads MASKED columns by default so raw PAN/Aadhaar/bank/phone never
-- reach the kernel or the LLM. Grant the read-only analysis role SELECT on these
-- views (and REVOKE its SELECT on the underlying base tables' PII columns).
--
-- Full PII is only ever obtained through the CRM's existing dual-approval path
-- (nbfc_pii_access_grants) — NOT by querying base tables from here.
--
-- Mask functions mirror src/lib/whatsapp/masking.ts (maskPan / maskAccount).
-- Column names are illustrative — adjust to the live schema (drizzle/schema.ts).

CREATE SCHEMA IF NOT EXISTS analyser_masked;

-- Generic middle-mask helper: keep first `keep_start` + last `keep_end`, star the rest.
CREATE OR REPLACE FUNCTION analyser_masked.mask_middle(v text, keep_start int, keep_end int)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE
    WHEN v IS NULL OR length(v) <= keep_start + keep_end THEN v
    ELSE left(v, keep_start) || repeat('*', length(v) - keep_start - keep_end) || right(v, keep_end)
  END
$$;

-- Example: masked loan view (adjust table/columns to the live schema).
-- Financial magnitudes (loan_amount, dpd) are analytically necessary and kept;
-- direct identifiers are masked.
CREATE OR REPLACE VIEW analyser_masked.nbfc_loans_v AS
SELECT
    tenant_id,
    loan_application_id,
    vehicleno,
    current_dpd,
    emi_amount,
    outstanding_amount,
    is_active
FROM public.nbfc_loans;

-- Example: masked co-borrower view — identifiers masked, never raw.
CREATE OR REPLACE VIEW analyser_masked.co_borrowers_v AS
SELECT
    tenant_id,
    id,
    analyser_masked.mask_middle(phone, 2, 2)      AS phone_masked,
    analyser_masked.mask_middle(pan_no, 2, 1)     AS pan_masked,
    analyser_masked.mask_middle(aadhaar_no, 0, 4) AS aadhaar_masked
FROM public.co_borrowers;

-- Grants: analysis role sees masked views only.
GRANT USAGE ON SCHEMA analyser_masked TO dashboard_ro;   -- or agent_readonly
GRANT SELECT ON ALL TABLES IN SCHEMA analyser_masked TO dashboard_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA analyser_masked
  GRANT SELECT ON TABLES TO dashboard_ro;

-- Tighten: remove direct SELECT on the PII base tables from the analysis role so
-- the masked views are the ONLY path. (Uncomment once the allowlist is confirmed.)
-- REVOKE SELECT ON public.co_borrowers FROM dashboard_ro;
-- REVOKE SELECT ON public.loan_files   FROM dashboard_ro;
