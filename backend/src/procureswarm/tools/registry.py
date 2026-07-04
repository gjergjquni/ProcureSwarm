"""Central registry of agent-callable tools with metadata for UI and audit."""

from __future__ import annotations

from typing import Any, Callable

from procureswarm.tools.analysis import (
    calculate_savings_vs_baseline,
    compare_offers,
    lookup_approval_matrix,
    score_supplier_fit,
)
from procureswarm.tools.calculators import (
    calculate_risk_score,
    calculate_tco,
    check_budget,
    check_compliance,
    estimate_delivery_days,
    estimate_shipping,
)
from procureswarm.tools.negotiation import propose_commercial_offer

ToolFn = Callable[..., dict[str, Any] | list[dict[str, Any]]]

TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "tco_calculator": {
        "name": "TCO Calculator",
        "category": "finance",
        "description": "Compute total cost of ownership including tax, maintenance, warranty premium",
        "fn": calculate_tco,
    },
    "budget_checker": {
        "name": "Budget Checker",
        "category": "finance",
        "description": "Verify spend against approved budget with variance",
        "fn": check_budget,
    },
    "risk_calculator": {
        "name": "Risk Calculator",
        "category": "risk",
        "description": "Composite supplier/delivery risk score 0-100",
        "fn": calculate_risk_score,
    },
    "policy_rule_engine": {
        "name": "Policy Rule Engine",
        "category": "compliance",
        "description": "Hard compliance rules: tier, spend thresholds, preferred vendor",
        "fn": check_compliance,
    },
    "approval_matrix_lookup": {
        "name": "Approval Matrix Lookup",
        "category": "compliance",
        "description": "Determine required approval level from spend and industry",
        "fn": lookup_approval_matrix,
    },
    "compare_offers": {
        "name": "Offer Comparator",
        "category": "negotiation",
        "description": "Rank supplier offers by price, warranty, delivery",
        "fn": compare_offers,
    },
    "calculate_savings": {
        "name": "Savings Calculator",
        "category": "finance",
        "description": "Savings vs highest-priced competitor",
        "fn": calculate_savings_vs_baseline,
    },
    "score_supplier_fit": {
        "name": "Supplier Fit Scorer",
        "category": "strategy",
        "description": "Match supplier profile to request constraints",
        "fn": score_supplier_fit,
    },
    "propose_commercial_offer": {
        "name": "Commercial Offer Builder",
        "category": "negotiation",
        "description": "Deterministic offer math from agent strategy",
        "fn": propose_commercial_offer,
    },
    "estimate_shipping": {
        "name": "Shipping Estimator",
        "category": "negotiation",
        "description": "Estimate shipping cost by quantity and country",
        "fn": estimate_shipping,
    },
    "estimate_delivery_days": {
        "name": "Delivery Estimator",
        "category": "negotiation",
        "description": "Estimate delivery timeline from supplier throughput",
        "fn": estimate_delivery_days,
    },
}


def list_tools() -> list[dict[str, Any]]:
    return [
        {"id": tid, "name": meta["name"], "category": meta["category"], "description": meta["description"]}
        for tid, meta in TOOL_REGISTRY.items()
    ]


def invoke_tool(tool_id: str, **kwargs: Any) -> dict[str, Any]:
    meta = TOOL_REGISTRY.get(tool_id)
    if not meta:
        raise ValueError(f"Unknown tool: {tool_id}")
    result = meta["fn"](**kwargs)
    if isinstance(result, dict):
        result.setdefault("tool_id", tool_id)
    return result if isinstance(result, dict) else {"result": result, "tool_id": tool_id}
