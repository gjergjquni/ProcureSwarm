from typing import Any


def calculate_tco(
    unit_price: float,
    quantity: int,
    shipping_cost: float,
    warranty_years: int,
    maintenance_pct: float = 0.05,
    tax_rate: float = 0.08,
) -> dict[str, Any]:
    subtotal = unit_price * quantity
    tax = subtotal * tax_rate
    maintenance_annual = subtotal * maintenance_pct
    maintenance_total = maintenance_annual * warranty_years
    warranty_premium = max(0, warranty_years - 3) * quantity * 25.0
    total = subtotal + shipping_cost + tax + maintenance_total + warranty_premium
    return {
        "subtotal_usd": round(subtotal, 2),
        "tax_usd": round(tax, 2),
        "shipping_usd": round(shipping_cost, 2),
        "maintenance_usd": round(maintenance_total, 2),
        "warranty_premium_usd": round(warranty_premium, 2),
        "tco_usd": round(total, 2),
        "unit_tco_usd": round(total / quantity, 2),
    }


def calculate_risk_score(
    supplier_risk: float,
    reliability: float,
    delivery_days: int,
    delivery_target: int,
    country_risk: float = 0.1,
) -> dict[str, Any]:
    delivery_risk = min(1.0, max(0, (delivery_days - delivery_target) / max(delivery_target, 1)))
    composite = (
        supplier_risk * 0.35
        + (1 - reliability) * 0.30
        + delivery_risk * 0.20
        + country_risk * 0.15
    )
    confidence = 0.7 + reliability * 0.25
    return {
        "composite_risk": round(min(1.0, composite), 3),
        "risk_score": round((1 - composite) * 100, 1),
        "delivery_risk": round(delivery_risk, 3),
        "confidence": round(min(0.99, confidence), 3),
        "factors": {
            "supplier_risk": supplier_risk,
            "reliability": reliability,
            "delivery_risk": delivery_risk,
            "country_risk": country_risk,
        },
    }


def check_budget(total_cost: float, budget: float) -> dict[str, Any]:
    variance = budget - total_cost
    within_budget = total_cost <= budget
    return {
        "budget_usd": budget,
        "total_cost_usd": total_cost,
        "variance_usd": round(variance, 2),
        "within_budget": within_budget,
        "utilization_pct": round((total_cost / budget) * 100, 1) if budget else 0,
    }


def estimate_shipping(quantity: int, country_code: str = "US") -> float:
    base = 150.0
    per_unit = 8.0 if country_code == "US" else 15.0
    return round(base + quantity * per_unit, 2)


def estimate_delivery_days(quantity: int, units_per_week: int) -> int:
    weeks = max(1, (quantity + units_per_week - 1) // units_per_week)
    return weeks * 7


def convert_currency(amount_usd: float, target: str = "EUR", rate: float = 0.92) -> dict[str, float]:
    rates = {"EUR": 0.92, "GBP": 0.79, "USD": 1.0}
    r = rates.get(target, rate)
    return {"amount_usd": amount_usd, "target": target, "converted": round(amount_usd * r, 2), "rate": r}


def check_compliance(
    supplier_tier: str,
    required_tier: str,
    total_cost: float,
    approval_threshold: float = 50000,
    is_preferred: bool = False,
) -> dict[str, Any]:
    violations: list[str] = []
    notes: list[str] = []
    tier_order = {"TIER_1": 1, "TIER_2": 2, "TIER_3": 3}
    if tier_order.get(supplier_tier, 3) > tier_order.get(required_tier, 1):
        violations.append(f"Supplier tier {supplier_tier} does not meet required {required_tier}")
    # Over-threshold spend needs higher approval — not an automatic hard fail
    if total_cost > approval_threshold:
        notes.append(
            f"Purchase ${total_cost:,.0f} requires elevated approval "
            f"(threshold ${approval_threshold:,.0f})"
        )
    score = 100.0 - len(violations) * 25
    if is_preferred:
        score = min(100, score + 5)
    if total_cost > approval_threshold:
        approval_level = "DIRECTOR"
    elif total_cost > 25000:
        approval_level = "PROCUREMENT_MANAGER"
    else:
        approval_level = "MANAGER"
    return {
        "compliance_score": max(0, score),
        "violations": violations,
        "notes": notes,
        "passed": len(violations) == 0,
        "approval_level": approval_level,
        "is_preferred_supplier": is_preferred,
    }
