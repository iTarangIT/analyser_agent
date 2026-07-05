"""
Read-only data access for the analyser.

Design boundaries carried over from the plan:
- The role is the boundary, not the parser. On every connection we assert the
  session is NOT a superuser and force `default_transaction_read_only = on` +
  a statement_timeout, so even if the role hardening SQL was not applied, a
  single session cannot mutate or hang the DB.
- Row limits are enforced with a server-side cursor that fetches at most N rows
  and flags truncation in metadata — we do NOT wrap the query in LIMIT, which
  would break aggregate semantics.
- The kernel never holds this DSN directly for arbitrary use; the Worker calls
  query_rds() through the executor's injected helper, and every call is scoped
  by tenant at the call site.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings


class ReadOnlyViolation(RuntimeError):
    """Raised when the analysis connection is not a hardened read-only session."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    warnings: list[str] = field(default_factory=list)


def _connect() -> psycopg.Connection:
    settings = get_settings()
    conn = psycopg.connect(settings.agent_rds_dsn_ro, row_factory=dict_row, autocommit=True)
    # Runtime fail-closed: never trust the DSN alone.
    with conn.cursor() as cur:
        cur.execute("SHOW is_superuser")
        is_super = (cur.fetchone() or {}).get("is_superuser")
        if str(is_super).lower() in {"on", "true", "yes", "1"}:
            conn.close()
            raise ReadOnlyViolation(
                "Analysis connection resolved to a SUPERUSER session — refusing to query. "
                "Use a dedicated read-only role."
            )
        # Force read-only + timeout at the session level regardless of role defaults.
        cur.execute("SET default_transaction_read_only = on")
        cur.execute(f"SET statement_timeout = '{settings.max_cell_runtime_seconds}s'")
    return conn


def query_rds(sql: str, params: dict[str, Any] | None = None) -> QueryResult:
    """
    Run a read-only SELECT and return at most MAX_ROWS_PER_QUERY rows.

    Callers are responsible for scoping `sql` to the tenant (pass tenant_id in
    `params` and reference it in a WHERE clause). This helper enforces read-only
    and row-limit; it does not add tenant scoping for you.
    """
    settings = get_settings()
    max_rows = settings.max_rows_per_query
    warnings: list[str] = []

    conn = _connect()
    try:
        with conn.cursor(name="analyser_ro_cursor") as cur:  # named => server-side cursor
            cur.itersize = min(max_rows, 5_000)
            cur.execute(sql, params or {})
            fetched = cur.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            rows = fetched[:max_rows]
            columns = [d.name for d in cur.description] if cur.description else []
        if truncated:
            warnings.append(
                f"Result truncated to {max_rows} rows. Aggregate or narrow the query "
                "for complete results."
            )
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            warnings=warnings,
        )
    finally:
        conn.close()
