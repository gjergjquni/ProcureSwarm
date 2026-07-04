import asyncio
import random
import uuid
from typing import Any

from procureswarm.tools.calculators import estimate_delivery_days, estimate_shipping


class IntelligenceBus:
    """Redis-free in-process bus for demo; swappable with Redis Pub/Sub."""

    def __init__(self) -> None:
        self._channels: dict[str, list[dict[str, Any]]] = {}

    def publish(self, workflow_id: str, event: dict[str, Any]) -> None:
        key = f"neg:{workflow_id}"
        self._channels.setdefault(key, []).append(event)

    def get_events(self, workflow_id: str) -> list[dict[str, Any]]:
        return self._channels.get(f"neg:{workflow_id}", [])

    def get_competitive_signal(self, workflow_id: str, exclude_supplier: str) -> dict[str, Any] | None:
        events = self.get_events(workflow_id)
        best_price = None
        best_supplier = None
        for e in events:
            if e.get("event_type") == "OFFER" and e.get("supplier_id") != exclude_supplier:
                price = e.get("unit_price_usd")
                if price is not None and (best_price is None or price < best_price):
                    best_price = price
                    best_supplier = e.get("supplier_name")
        if best_price is None:
            return None
        return {
            "lowest_competitor_price": best_price,
            "competitor_name": best_supplier,
            "signal": f"Competitor {best_supplier} currently offers ${best_price:.2f}/unit",
        }


_bus = IntelligenceBus()


def get_intelligence_bus() -> IntelligenceBus:
    return _bus


async def run_negotiation_swarm(
    suppliers: list[dict[str, Any]],
    request: dict[str, Any],
    workflow_id: str,
    max_rounds: int = 4,
) -> dict[str, Any]:
    bus = get_intelligence_bus()
    quantity = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
    constraints = request.get("constraints", {})
    warranty_min = constraints.get("warranty_years_min", 3)
    delivery_max = constraints.get("delivery_days_max", 21)

    offers: dict[str, list[dict[str, Any]]] = {s["id"]: [] for s in suppliers}
    events: list[dict[str, Any]] = []

    for round_num in range(1, max_rounds + 1):
        round_tasks = []
        for supplier in suppliers:
            round_tasks.append(
                _negotiate_round(
                    supplier, quantity, warranty_min, delivery_max, round_num, workflow_id, bus, offers
                )
            )
        round_results = await asyncio.gather(*round_tasks)
        for result in round_results:
            events.extend(result["events"])
            sid = result["supplier_id"]
            offers[sid].append(result["offer"])

        if round_num >= 2:
            prices = [offers[s["id"]][-1]["unit_price_usd"] for s in suppliers if offers[s["id"]]]
            if prices and (max(prices) - min(prices)) / max(min(prices), 1) < 0.02:
                break

    final_offers = {}
    for supplier in suppliers:
        sid = supplier["id"]
        if offers[sid]:
            final = offers[sid][-1].copy()
            final["is_final"] = True
            final_offers[sid] = final

    return {
        "offers": final_offers,
        "all_offers": offers,
        "events": events,
        "rounds_completed": round_num,
        "converged": True,
    }


async def _negotiate_round(
    supplier: dict[str, Any],
    quantity: int,
    warranty_min: int,
    delivery_max: int,
    round_num: int,
    workflow_id: str,
    bus: IntelligenceBus,
    offers: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    await asyncio.sleep(0.05 * round_num)

    sid = supplier["id"]
    name = supplier["name"]
    base = float(supplier["base_unit_price"])
    min_price = float(supplier["min_unit_price"])
    style = supplier.get("negotiation_style", "PRICE_LEADER")
    discount_ceiling = float(supplier.get("discount_ceiling_pct", 15)) / 100

    competitive = bus.get_competitive_signal(workflow_id, sid)
    progress = round_num / 4.0
    discount = discount_ceiling * progress

    if competitive:
        comp_price = competitive["lowest_competitor_price"]
        target = comp_price * 0.98
        unit_price = max(min_price, min(base * (1 - discount), target))
    else:
        unit_price = max(min_price, base * (1 - discount))

    if style == "VALUE_ADD" and round_num >= 2:
        warranty = warranty_min + 1
        extras = {"free_shipping": True, "on_site_support": "1 year"}
    elif style == "RELATIONSHIP":
        warranty = warranty_min
        extras = {"dedicated_account_manager": True}
        unit_price = max(min_price, unit_price * 1.01)
    elif style == "AGGRESSIVE":
        warranty = warranty_min
        extras = {}
        unit_price = max(min_price, unit_price * 0.99)
    else:
        warranty = warranty_min
        extras = {}

    if style == "PRICE_LEADER" and competitive:
        extras["price_match"] = True

    delivery_days = estimate_delivery_days(quantity, supplier.get("delivery_units_per_week", 50))
    delivery_days = min(delivery_days, delivery_max + random.randint(0, 3))
    shipping = 0 if extras.get("free_shipping") else estimate_shipping(quantity, supplier.get("country_code", "US"))
    total = unit_price * quantity + shipping

    payment = supplier.get("payment_terms", "NET30")
    if competitive and style in ("VALUE_ADD", "RELATIONSHIP"):
        payment = "NET45"

    offer = {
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
    }

    event_msgs = []
    if round_num == 1:
        msg = f"{name} opens at ${unit_price:.2f}/unit, {warranty}yr warranty, {delivery_days}-day delivery."
    elif competitive:
        msg = (
            f"{name} responds to {competitive['competitor_name']}: "
            f"counter-offer ${unit_price:.2f}/unit"
            + (f", extended to {payment}" if payment != "NET30" else "")
            + (", free shipping included" if extras.get("free_shipping") else "")
            + "."
        )
    else:
        msg = f"{name} round {round_num}: ${unit_price:.2f}/unit."

    event_msgs.append({"event_type": "OFFER", "message": msg, "supplier_id": sid, "supplier_name": name, **offer})
    bus.publish(workflow_id, {"event_type": "OFFER", "supplier_id": sid, "supplier_name": name, "unit_price_usd": unit_price})

    if competitive:
        intel_msg = f"{name} received intelligence: {competitive['signal']}"
        event_msgs.append(
            {
                "event_type": "INTELLIGENCE",
                "message": intel_msg,
                "supplier_id": sid,
                "supplier_name": name,
                "payload": competitive,
            }
        )

    return {"supplier_id": sid, "offer": offer, "events": event_msgs}
