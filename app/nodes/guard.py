"""
Code guard — HYGIENE ONLY, not a security boundary.

Per the plan (Fable-5 §2): the real read-only boundary is the DB role + the kernel
container's egress lock. This guard exists solely to give the Worker fast feedback
so it self-corrects without burning a DB/kernel round trip. It has a REJECT path
(Fable-5 Bug 2): a guard with no reject edge is just a logger.

It deliberately does NOT try to be a Python/SQL sandbox — string blocklists are
trivially bypassable (`__import__`, getattr, f-strings) and that's fine because
they are not the boundary.
"""
from __future__ import annotations

import re

from app.state import AnalysisState

# Obvious DDL/DML that a read-only analysis should never contain. Catching these
# early saves a round trip; the RO role would reject them anyway.
_SQL_MUTATION = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|"
    r"vacuum|copy|call|do|reindex)\b",
    re.IGNORECASE,
)

# Hygiene flags for generated Python. Not exhaustive, not relied upon for safety.
_PY_SMELLS = [
    "os.system",
    "subprocess",
    "socket.",
    "import requests",
    "urllib.request",
    "boto3",
    "open('/etc",
    'open("/etc',
    "__import__",
]


def code_guard(state: AnalysisState) -> dict:
    code = state.get("current_code", "") or ""
    reasons: list[str] = []

    if _SQL_MUTATION.search(code):
        reasons.append(
            "Generated code appears to contain a data-mutating SQL keyword. This is a "
            "read-only analysis — use SELECT/WITH only."
        )
    for smell in _PY_SMELLS:
        if smell in code:
            reasons.append(
                f"Generated code references '{smell}', which is disallowed (no shell, "
                "network, filesystem, or cloud SDK access from analysis code)."
            )

    if reasons:
        return {
            "guard_verdict": "reject",
            "guard_reason": "; ".join(reasons),
            "observations": ["Guard rejected the last cell: " + "; ".join(reasons)],
        }
    return {"guard_verdict": "pass", "guard_reason": ""}
