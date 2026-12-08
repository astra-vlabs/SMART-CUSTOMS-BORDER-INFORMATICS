"""Automated data-quality checks (processing & storage layer).

Four dimensions from the blueprint: completeness, consistency, timeliness, accuracy.
"""

import pandas as pd

REQUIRED_FIELDS = [
    "decl_id", "submitted_at", "hs_code", "origin_country", "importer_id", "agent_id",
    "declared_value_usd", "declared_weight_kg",
]


def run_checks(decl: pd.DataFrame, arrivals: pd.DataFrame, now: pd.Timestamp) -> list[dict]:
    checks = []

    missing = decl[REQUIRED_FIELDS].isna().any(axis=1).sum()
    checks.append(_check("completeness", "Declarations missing required ASYCUDA fields", missing, len(decl), 0.01))

    dupes = decl["decl_id"].duplicated().sum()
    checks.append(_check("consistency", "Duplicate declaration IDs", dupes, len(decl), 0.0))

    gap = decl["weighbridge_weight_kg"] / decl["declared_weight_kg"] - 1
    mismatched = (gap.abs() > 0.10).sum()
    checks.append(
        _check("accuracy", "Declared weight differs from weighbridge by more than 10%", mismatched, len(decl), 0.05)
    )

    expected_hours = pd.date_range(arrivals.index.min(), now.floor("h") - pd.Timedelta(hours=1), freq="h")
    missing_hours = len(expected_hours.difference(arrivals.index))
    stale = (now - arrivals.index.max()) > pd.Timedelta(hours=2)
    checks.append(
        _check("timeliness", "Hours with no IoT arrival telemetry", missing_hours, len(expected_hours), 0.01)
        | {"stale_feed": bool(stale)}
    )
    if stale:
        checks[-1]["status"] = "fail"
    return checks


def _check(dimension: str, description: str, count: int, total: int, tolerance: float) -> dict:
    rate = count / total if total else 0.0
    return {
        "dimension": dimension,
        "description": description,
        "count": int(count),
        "rate": round(rate, 4),
        "status": "pass" if rate <= tolerance else "fail",
    }
