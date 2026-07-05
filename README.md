# iTarang Data-Analyser Agent

A governed, standalone Python analysis service that plugs into the existing NBFC risk
workflow as a **peer** (not a subgraph). Manager plans → Worker writes/runs code in an
isolated Jupyter kernel against a **read-only** DB → reproducible `.ipynb` + summary.

Design + integration rationale: `~/.claude/plans/i-have-to-build-cozy-knuth.md`.

## Architecture

```
CRM (Next.js, test_main)                    THIS SERVICE (Python)
─────────────────────────                   ─────────────────────────────
POST /api/nbfc/analysis/run  ──service──▶   orchestrator (FastAPI + LangGraph)
  (auth: requireNbfcAccess)    token         POST /analysis-runs, GET /analysis-runs/{id}
  UI: (dashboard)/nbfc/analysis                    │
  table: nbfc_analysis_runs                        │ HTTP (cell at a time)
                                                   ▼
                                           kernel executor (hardened container)
                                             one ipykernel per run, query_rds() only
                                                   │
                              read-only ◀──────────┤ AGENT_RDS_DSN_RO (CRM data, masked)
                              telemetry ◀──────────┘ IOT_DATABASE_URL (tenant-scoped)
                                                   │
                                    S3 (notebook.ipynb) ◀── orchestrator uploads after kernel dies
                                    agent_ops schema  ◀── PostgresSaver checkpoints + analysis_runs
```

### The LangGraph (corrected MVP — folds in the Fable-5 review)

```
manager_plan → load_schema_context → worker_generate_code → code_guard
   ├─ pass   → jupyter_execute → worker_evaluate ─┬─ finalize   → build_notebook
   └─ reject → worker_generate_code               ├─ fail       → build_notebook
                                                  ├─ loop≥MAX   → mark_partial → build_notebook
                                                  └─ else       → worker_generate_code
build_notebook → manager_final_review → END
```

Fixes vs. the original draft: guard has a real **reject** edge (`app/nodes/guard.py`);
loop exhaustion → **partial**, never silent success (`mark_partial`); `loop_count`
increments in `worker_generate_code` so rejects consume budget; state holds
**references + previews**, not full tables/plots; PostgresSaver opened as a context
manager with `.setup()` (`app/main.py`); **no approval subsystem** (read-only MVP).

## Safety boundaries (not optional)

- **Read-only is the role, not the parser.** `app/config.py` refuses to start if
  `AGENT_RDS_DSN_RO` is a superuser/admin role; `app/db/readonly.py` and the kernel
  re-assert `SHOW is_superuser` + `default_transaction_read_only` + `statement_timeout`
  on every connection. Apply `sql/002_harden_readonly_role.sql`.
- **The kernel container is the sandbox.** Non-root, read-only FS, cap_drop ALL,
  no-new-privileges, egress-locked network (`docker-compose.yml`). In prod, replace
  `internal: true` with a firewall/SG rule allowing egress only to RDS + IoT.
- **Credentials.** Kernel holds ONLY the read-only DSN. AWS creds live in the
  orchestrator; S3 upload happens after the kernel dies. Enforced by the env allowlist
  in `docker-compose.yml`.
- **PII / DPDP.** Analyser reads masked views by default (`sql/003_masked_views.sql`);
  full PII only via the CRM's existing `nbfc_pii_access_grants` dual-approval path.
  LLM stays on the CRM's OpenAI DPA provider — **no DeepSeek** for Indian financial PII.
- **API auth.** Every endpoint requires `ANALYSER_SERVICE_TOKEN`; the browser never
  calls this service — only the CRM proxy does.

## Run locally

```bash
cp .env.example .env         # fill AGENT_RDS_DSN_RO (read-only!), AGENT_OPS_DSN, OPENAI_API_KEY, ...
# Apply SQL to database-1 (sandbox) first:
#   psql "$AGENT_OPS_DSN"  -f sql/001_agent_ops.sql
#   psql <crm-admin-dsn>   -f sql/002_harden_readonly_role.sql
#   psql <crm-admin-dsn>   -f sql/003_masked_views.sql
docker compose up --build
# orchestrator on 127.0.0.1:8098, kernel on the internal net
```

Smoke test:

```bash
curl -s localhost:8098/analysis-runs -H "Authorization: Bearer $ANALYSER_SERVICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"tenant_id":"<t>","user_id":"<u>","problem_statement":"June dealer-wise conversion rate"}'
# → {"run_id":"...","status":"queued"}
curl -s localhost:8098/analysis-runs/<run_id> -H "Authorization: Bearer $ANALYSER_SERVICE_TOKEN"
# poll until status=completed, open notebook_url
```

## CRM-side hook (lives in `test_main`, not this repo)

Not built here (integration plan is code-in-this-repo + a documented CRM stub). The CRM
adds, mirroring `src/app/api/nbfc/risk/run/route.ts`:

1. `POST /api/nbfc/analysis/run` — `getCurrentTenant()` + `requireNbfcAccess(tenant.id)`,
   then `fetch(ANALYSER_URL + '/analysis-runs', { headers: { Authorization: Bearer ... }})`,
   passing `tenant_id`, `user_id`, `problem_statement`. Persist a `nbfc_analysis_runs`
   linkage row (Drizzle) with optional `risk_card_run_id`.
2. `GET /api/nbfc/analysis/[runId]` — proxy the poll.
3. UI `src/app/(dashboard)/nbfc/analysis/` — question box, status poll, "Download
   notebook" (presigned URL). A "Deep-dive" button on `nbfc/risk` cards pre-fills the
   question with the card's `finding_summary` + slug and stamps `risk_card_run_id`.

No change to `risk-hypothesis-graph.ts` — the link is additive.

## Verification

See the plan's Verification section: RO boundary rejects writes/temp/long queries;
end-to-end console run produces a re-runnable masked notebook; partial path marks
`partial`; guard reject self-corrects without infinite loop; killing the analyser does
not break `POST /api/nbfc/risk/run`; kernel egress to non-RDS/IoT fails.
```
