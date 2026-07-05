"""
Schema-context tool.

Python re-implementation of the CRM's introspect.ts idea (~30 lines): read
information_schema over the read-only DSN, restricted to an approved-table
allowlist, and render a compact text summary for the LLM. We never dump every
table — only the allowlisted ones — to keep tokens down and the blast radius small.
"""
from __future__ import annotations

from app.db.readonly import query_rds

# Default allowlist for NBFC analysis. Extend per-run via the handoff contract's
# `allowed_tables`. These are the non-PII / masked-safe analytical tables.
DEFAULT_ALLOWED_TABLES: list[str] = [
    "nbfc_loans",
    "loan_payments",
    "loan_sanctions",
    "emi_schedules",
    "borrower_risk_scores",
    "risk_card_runs",
    "risk_hypotheses",
    "nbfc_risk_alerts",
]


def load_schema_context(allowed_tables: list[str]) -> str:
    """Return a compact `table(col type, ...)` summary for the allowlisted tables."""
    if not allowed_tables:
        return "No tables allowlisted for this run."
    result = query_rds(
        """
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = ANY(%(tables)s)
        ORDER BY table_name, ordinal_position
        """,
        {"tables": allowed_tables},
    )
    by_table: dict[str, list[str]] = {}
    for row in result.rows:
        col = f"{row['column_name']} {row['data_type']}"
        if row["is_nullable"] == "NO":
            col += " NOT NULL"
        by_table.setdefault(row["table_name"], []).append(col)

    lines = ["# Approved tables (read-only, tenant-scoped by tenant_id):"]
    for table in allowed_tables:
        cols = by_table.get(table)
        if not cols:
            lines.append(f"- {table}: (not found / not granted)")
            continue
        lines.append(f"- {table}({', '.join(cols)})")
    return "\n".join(lines)
