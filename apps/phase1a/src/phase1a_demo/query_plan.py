"""Deterministic helpers for genuine PostgreSQL EXPLAIN plans and timing samples.

INC-003's proof is the planner's real node transition for one selective lookup:
an index-based plan while ``idx_users_email`` exists and a sequential scan of the
``users`` table after the index-drop migration. These helpers only interpret
observations produced by a real PostgreSQL server; they never synthesize a plan.
"""

from __future__ import annotations

from typing import Any

INDEX_NODE_TYPES = frozenset({"Index Scan", "Index Only Scan", "Bitmap Index Scan"})
SEQUENTIAL_NODE_TYPE = "Seq Scan"
TARGET_RELATION = "users"
TARGET_INDEX_NAME = "idx_users_email"
INDEX_PLAN = "index"
SEQUENTIAL_PLAN = "sequential"
OTHER_PLAN = "other"
MAX_PERCENTILE = 0.95


class PlanShapeError(ValueError):
    """An EXPLAIN payload or timing sample set is not usable as evidence."""


def _plan_root(explain_payload: Any) -> dict[str, Any]:
    root = explain_payload
    if isinstance(root, list):
        root = root[0] if root else None
    if not isinstance(root, dict) or not isinstance(root.get("Plan"), dict):
        raise PlanShapeError("EXPLAIN payload has no plan root")
    return root


def plan_entries(explain_payload: Any) -> list[dict[str, str]]:
    """Return every plan node recursively as ``node_type``/``relation`` pairs."""
    entries: list[dict[str, str]] = []
    stack: list[Any] = [_plan_root(explain_payload)["Plan"]]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        entries.append(
            {
                "node_type": str(node.get("Node Type", "")),
                "relation": str(node.get("Relation Name", "")),
                "index_name": str(node.get("Index Name", "")),
            }
        )
        children = node.get("Plans")
        if isinstance(children, list):
            stack.extend(children)
    if not entries:
        raise PlanShapeError("EXPLAIN payload has no plan nodes")
    return entries


def classify_plan(explain_payload: Any) -> str:
    """Classify the plan as a real index plan, a real sequential scan, or other."""
    entries = plan_entries(explain_payload)
    sequential = any(
        entry["node_type"] == SEQUENTIAL_NODE_TYPE and entry["relation"] == TARGET_RELATION
        for entry in entries
    )
    if sequential:
        return SEQUENTIAL_PLAN
    if any(
        entry["node_type"] in INDEX_NODE_TYPES
        and entry["relation"] == TARGET_RELATION
        and entry["index_name"] == TARGET_INDEX_NAME
        for entry in entries
    ):
        return INDEX_PLAN
    return OTHER_PLAN


def plan_timing(explain_payload: Any) -> dict[str, float]:
    """Return PostgreSQL's own planning and execution milliseconds for one EXPLAIN."""
    root = _plan_root(explain_payload)
    return {
        "planning_ms": float(root.get("Planning Time", 0.0)),
        "execution_ms": float(root.get("Execution Time", 0.0)),
    }


def summarize_samples(samples: list[float]) -> dict[str, float]:
    """Summarize bounded wall-clock samples without hiding the observed spread."""
    if not samples:
        raise PlanShapeError("no timing samples were collected")
    ordered = sorted(float(sample) for sample in samples)
    last = len(ordered) - 1

    def percentile(fraction: float) -> float:
        return ordered[min(last, max(0, round(fraction * last)))]

    return {
        "count": float(len(ordered)),
        "min_ms": ordered[0],
        "median_ms": percentile(0.5),
        "p95_ms": percentile(MAX_PERCENTILE),
        "max_ms": ordered[last],
    }
