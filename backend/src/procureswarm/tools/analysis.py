"""Enterprise analysis tools invoked by procurement agents."""

from __future__ import annotations

from typing import Any


def compare_offers(offers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Rank negotiated offers across price, warranty, delivery, and total cost."""
    if not offers:
        return {"rankings": [], "leader": None, "spread_pct": 0.0, "tools_used": ["compare_offers"]}

    rows = []
    for sid, offer in offers.items():
        if not isinstance(offer, dict):
            continue
        unit = float(offer.get("unit_price_usd", 0))
        total = float(offer.get("total_price_usd", unit * 100))
        rows.append(
            {
                "supplier_id": sid,
                "supplier_name": offer.get("supplier_name", sid),
                "unit_price_usd": unit,
                "total_price_usd": total,
                "warranty_years": int(offer.get("warranty_years", 3)),
                "delivery_days": int(offer.get("delivery_days", 21)),
                "payment_terms": offer.get("payment_terms", "NET30"),
                "extras": list((offer.get("extras") or {}).keys()),
            }
        )

    rows.sort(key=lambda r: (r["unit_price_usd"], r["delivery_days"]))
    prices = [r["unit_price_usd"] for r in rows if r["unit_price_usd"] > 0]
    spread = 0.0
    if len(prices) >= 2:
        spread = round((max(prices) - min(prices)) / max(min(prices), 1) * 100, 2)

    return {
        "rankings": rows,
        "leader": rows[0] if rows else None,
        "spread_pct": spread,
        "price_range_usd": {"min": min(prices) if prices else 0, "max": max(prices) if prices else 0},
        "tools_used": ["compare_offers"],
    }


def calculate_savings_vs_baseline(
    offers: dict[str, dict[str, Any]],
    recommended_id: str,
    quantity: int,
) -> dict[str, Any]:
    """Compute savings of recommended offer vs highest-priced competitor."""
    qty = max(quantity, 1)
    valid = {sid: o for sid, o in offers.items() if isinstance(o, dict) and o.get("unit_price_usd")}
    if not valid:
        return {"savings_usd": 0.0, "baseline_supplier": None, "tools_used": ["calculate_savings"]}

    baseline_id = max(valid, key=lambda k: float(valid[k]["unit_price_usd"]))
    baseline_price = float(valid[baseline_id]["unit_price_usd"])
    winner = valid.get(recommended_id) or valid[min(valid, key=lambda k: float(valid[k]["unit_price_usd"]))]
    winner_price = float(winner["unit_price_usd"])
    savings = max(0.0, (baseline_price - winner_price) * qty)

    return {
        "savings_usd": round(savings, 2),
        "baseline_supplier": valid[baseline_id].get("supplier_name"),
        "baseline_unit_price_usd": baseline_price,
        "recommended_unit_price_usd": winner_price,
        "quantity": qty,
        "tools_used": ["calculate_savings"],
    }


def lookup_approval_matrix(
    total_cost: float,
    category: str = "GENERAL",
    industry: str = "GENERAL",
) -> dict[str, Any]:
    """Deterministic approval matrix lookup from spend thresholds."""
    thresholds = [
        (25000, "MANAGER", "Department manager approval"),
        (75000, "PROCUREMENT_MANAGER", "Procurement manager + finance review"),
        (150000, "DIRECTOR", "Director approval + legal review"),
        (500000, "VP", "VP approval + board notification"),
    ]
    level = "MANAGER"
    requirement = thresholds[0][2]
    for limit, lvl, req in thresholds:
        if total_cost > limit:
            level = lvl
            requirement = req

    # Industry-sensitive escalations
    if industry in ("HEALTHCARE", "FINANCE") and total_cost > 50000:
        level = "DIRECTOR" if level in ("MANAGER", "PROCUREMENT_MANAGER") else level
        requirement = f"{requirement}; {industry} vertical requires enhanced compliance review"

    return {
        "total_cost_usd": total_cost,
        "category": category,
        "industry": industry,
        "approval_level": level,
        "requirement": requirement,
        "tools_used": ["approval_matrix_lookup"],
    }


def score_supplier_fit(
    supplier: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    """Score how well a supplier profile matches request constraints."""
    constraints = request.get("constraints") or {}
    required_tier = constraints.get("preferred_supplier_tier", "TIER_1")
    tier_order = {"TIER_1": 1, "TIER_2": 2, "TIER_3": 3}
    tier_ok = tier_order.get(supplier.get("tier", "TIER_3"), 3) <= tier_order.get(required_tier, 1)

    base_price = float(supplier.get("base_unit_price", 9999))
    budget = float(constraints.get("budget_usd", 90000))
    qty = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
    est_total = base_price * qty
    budget_ok = est_total <= budget * 1.1

    reliability = float(supplier.get("reliability_score", 0.5))
    risk = float(supplier.get("risk_score", 0.5))
    preferred_bonus = 10 if supplier.get("is_preferred") else 0

    score = 50.0
    if tier_ok:
        score += 15
    if budget_ok:
        score += 10
    score += reliability * 20
    score += (1 - risk) * 10
    score += preferred_bonus
    score = min(100.0, round(score, 1))

    return {
        "supplier_id": supplier.get("id"),
        "supplier_name": supplier.get("name"),
        "fit_score": score,
        "tier_match": tier_ok,
        "budget_feasible": budget_ok,
        "is_preferred": bool(supplier.get("is_preferred")),
        "tools_used": ["score_supplier_fit"],
    }
