"""Commercial negotiation tools — invoked by supplier agents (numbers stay deterministic)."""

from __future__ import annotations

from typing import Any

from procureswarm.tools.calculators import estimate_delivery_days, estimate_shipping


def propose_commercial_offer(
    supplier: dict[str, Any],
    quantity: int,
    warranty_min: int,
    delivery_max: int,
    round_num: int,
    max_rounds: int,
    buyer_ask: dict[str, Any] | None,
    prior: dict[str, Any] | None,
    agent_decision: dict[str, Any],
) -> dict[str, Any]:
    """
    Build an offer from supplier profile + agent strategic decision.
    Agent chooses strategy/concessions; tools compute authoritative numbers.
    """
    sid = supplier["id"]
    name = supplier["name"]
    base = float(supplier["base_unit_price"])
    min_price = float(supplier["min_unit_price"])
    style = supplier.get("negotiation_style", "PRICE_LEADER")
    discount_ceiling = float(supplier.get("discount_ceiling_pct", 15)) / 100

    progress = round_num / max(max_rounds, 1)
    aggressiveness = float(agent_decision.get("price_aggressiveness", 0.5))
    discount = discount_ceiling * progress * (0.5 + aggressiveness * 0.5)
    unit_price = max(min_price, base * (1 - discount))

    target = None
    if buyer_ask and buyer_ask.get("target_price_usd"):
        target = float(buyer_ask["target_price_usd"])
    if target is not None:
        beat = target * (0.99 if agent_decision.get("match_competitor") else 1.0)
        unit_price = max(min_price, min(unit_price, beat))

    extras: dict[str, Any] = dict(agent_decision.get("extras") or {})
    warranty = int(agent_decision.get("warranty_years") or warranty_min)

    if agent_decision.get("add_value"):
        if style == "VALUE_ADD":
            warranty = max(warranty, warranty_min + 1)
            extras.setdefault("free_shipping", True)
            extras.setdefault("on_site_support", "1 year")
        elif style == "RELATIONSHIP":
            extras.setdefault("dedicated_account_manager", True)
            unit_price = max(min_price, unit_price * 1.005)
        elif style == "AGGRESSIVE":
            unit_price = max(min_price, unit_price * 0.99)
        elif style == "PRICE_LEADER" and target is not None:
            extras.setdefault("price_match", True)

    if prior and unit_price > prior["unit_price_usd"]:
        unit_price = prior["unit_price_usd"]

    delivery_days = estimate_delivery_days(quantity, supplier.get("delivery_units_per_week", 50))
    delivery_days = min(delivery_days, delivery_max + int(agent_decision.get("delivery_buffer_days", 0)))
    shipping = 0 if extras.get("free_shipping") else estimate_shipping(
        quantity, supplier.get("country_code", "US")
    )
    total = unit_price * quantity + shipping
    payment = agent_decision.get("payment_terms") or supplier.get("payment_terms", "NET30")
    if buyer_ask and buyer_ask.get("ask_better_terms") and agent_decision.get("extend_terms"):
        payment = "NET45"

    return {
        "supplier_id": sid,
        "supplier_name": name,
        "round": round_num,
        "unit_price_usd": round(unit_price, 2),
        "total_price_usd": round(total, 2),
        "warranty_years": warranty,
        "delivery_days": delivery_days,
        "payment_terms": payment,
        "shipping_cost": shipping,
        "extras": extras,
        "is_final": False,
        "agent_strategy": agent_decision.get("strategy"),
        "tools_used": ["propose_commercial_offer", "estimate_delivery_days", "estimate_shipping"],
    }
