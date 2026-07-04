"""Buyer + supplier agent swarm with Redis blackboard coordination."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from procureswarm.agents.negotiation.buyer_agent import BuyerNegotiationAgent
from procureswarm.agents.negotiation.supplier_router import SupplierAgentRouter
from procureswarm.config import Settings, get_settings
from procureswarm.integrations.messaging.channel import SupplierChannel
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
from procureswarm.tools.analysis import compare_offers


async def run_negotiation_swarm(
    suppliers: list[dict[str, Any]],
    request: dict[str, Any],
    workflow_id: str,
    max_rounds: int = 4,
    settings: Settings | None = None,
    on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    blackboard: NegotiationBlackboard | None = None,
    strategy: dict[str, Any] | None = None,
    citations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Parallel buyer agents (procurement staff) + supplier agents (vendor reps).
    All agents read/write the Redis negotiation blackboard.
    """
    settings = settings or get_settings()
    board = blackboard or NegotiationBlackboard(settings)
    channel = SupplierChannel(settings)
    quantity = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
    constraints = request.get("constraints", {})
    warranty_min = int(constraints.get("warranty_years_min", 3))
    delivery_max = int(constraints.get("delivery_days_max", 21))
    key_citations = (citations or [])[:6]

    offers_history: dict[str, list[dict[str, Any]]] = {s["id"]: [] for s in suppliers}
    events: list[dict[str, Any]] = []
    transcripts: dict[str, list[dict[str, Any]]] = {s["id"]: [] for s in suppliers}

    buyer_agents = {
        s["id"]: BuyerNegotiationAgent(f"Buyer Agent {chr(65 + i)}", settings, board)
        for i, s in enumerate(suppliers)
    }
    supplier_agents = {
        s["id"]: SupplierAgentRouter(s, settings, board, channel) for s in suppliers
    }

    async def emit_progress(round_num: int) -> None:
        if not on_progress:
            return
        interim_offers = {}
        for supplier in suppliers:
            sid = supplier["id"]
            if offers_history[sid]:
                interim = offers_history[sid][-1].copy()
                interim["buyer_agent"] = buyer_agents[sid].name
                interim["supplier_agent"] = supplier_agents[sid].agent_label
                interim_offers[sid] = interim
        snap = await board.snapshot(workflow_id)
        comparison = compare_offers(interim_offers)
        await on_progress(
            {
                "suppliers": suppliers,
                "offers": interim_offers,
                "all_offers": offers_history,
                "events": events,
                "board_posts": snap.get("board_posts", []),
                "blackboard_backend": snap.get("backend", "unknown"),
                "offer_comparison": comparison,
                "threads": [
                    {
                        "buyer_agent": buyer_agents[s["id"]].name,
                        "supplier_agent": supplier_agents[s["id"]].agent_label,
                        "supplier_id": s["id"],
                        "supplier_name": s["name"],
                        "messages": transcripts[s["id"]],
                        "final_offer": interim_offers.get(s["id"]),
                    }
                    for s in suppliers
                ],
                "rounds_completed": round_num,
                "current_round": round_num,
                "converged": False,
            }
        )

    async def one_round(supplier: dict[str, Any], interim_offers: dict[str, dict[str, Any]]) -> dict[str, Any]:
        sid = supplier["id"]
        buyer = buyer_agents[sid]
        vendor = supplier_agents[sid]
        prior = offers_history[sid][-1] if offers_history[sid] else None

        buyer_event = await buyer.negotiate_turn(
            supplier,
            request,
            workflow_id,
            round_num,
            max_rounds,
            prior,
            all_offers=interim_offers,
            strategy=strategy,
            key_citations=key_citations,
        )
        supplier_event, offer = await vendor.respond(
            buyer_event,
            buyer.name,
            request,
            workflow_id,
            round_num,
            max_rounds,
            quantity,
            warranty_min,
            delivery_max,
            prior,
        )

        note = (
            f"{buyer.name} posted: {supplier['name']} at ${offer['unit_price_usd']}/unit, "
            f"{offer['warranty_years']}yr warranty, {offer['delivery_days']}-day delivery, "
            f"{offer['payment_terms']}. Strategy: {supplier_event.get('strategy', 'N/A')}. "
            "Use this to pressure your supplier."
        )
        board_entry = await board.post_bid(
            workflow_id,
            {
                "event_type": "BOARD_POST",
                "posted_by": buyer.name,
                "supplier_id": sid,
                "supplier_name": supplier["name"],
                "round": round_num,
                "unit_price_usd": offer["unit_price_usd"],
                "warranty_years": offer["warranty_years"],
                "delivery_days": offer["delivery_days"],
                "payment_terms": offer["payment_terms"],
                "extras": offer.get("extras", {}),
                "strategy": supplier_event.get("strategy"),
                "note": note,
                "message": f"[BLACKBOARD] {buyer.name}: {note}",
            },
        )
        return {
            "supplier_id": sid,
            "offer": offer,
            "events": [buyer_event, supplier_event, board_entry],
        }

    for round_num in range(1, max_rounds + 1):
        await board.set_round(workflow_id, round_num)

        # Build interim offers from prior rounds for compare_offers tool
        interim_offers: dict[str, dict[str, Any]] = {}
        for s in suppliers:
            if offers_history[s["id"]]:
                interim_offers[s["id"]] = offers_history[s["id"]][-1]

        if suppliers:
            # Run all supplier negotiations in parallel each round
            results = await asyncio.gather(*[one_round(s, interim_offers) for s in suppliers])
            for result in results:
                events.extend(result["events"])
                offers_history[result["supplier_id"]].append(result["offer"])
                transcripts[result["supplier_id"]].extend(result["events"])
            await emit_progress(round_num)

        prices = [offers_history[s["id"]][-1]["unit_price_usd"] for s in suppliers if offers_history[s["id"]]]
        if round_num >= 2 and prices and (max(prices) - min(prices)) / max(min(prices), 1) < 0.015:
            break

    final_offers = {}
    for supplier in suppliers:
        sid = supplier["id"]
        if offers_history[sid]:
            final = offers_history[sid][-1].copy()
            final["is_final"] = True
            final["buyer_agent"] = buyer_agents[sid].name
            final["supplier_agent"] = supplier_agents[sid].agent_label
            final_offers[sid] = final

    snap = await board.snapshot(workflow_id)
    final_comparison = compare_offers(final_offers)
    return {
        "offers": final_offers,
        "all_offers": offers_history,
        "events": events,
        "board_posts": snap.get("board_posts", []),
        "blackboard_backend": snap.get("backend"),
        "transcripts": {buyer_agents[sid].name: transcripts[sid] for sid in transcripts},
        "threads": [
            {
                "buyer_agent": buyer_agents[s["id"]].name,
                "supplier_agent": supplier_agents[s["id"]].agent_label,
                "supplier_id": s["id"],
                "supplier_name": s["name"],
                "messages": transcripts[s["id"]],
                "final_offer": final_offers.get(s["id"]),
                "integration": supplier_agents[s["id"]].integration,
            }
            for s in suppliers
        ],
        "rounds_completed": max((len(v) for v in offers_history.values()), default=0),
        "converged": True,
        "offer_comparison": final_comparison,
        "agent": "negotiation_swarm",
        "model": settings.vultr_negotiation_model,
        "tools_used": [
            "redis_blackboard",
            "compare_offers",
            "supplier_channel",
            "propose_commercial_offer",
        ],
        "channels": {
            s["id"]: {
                "supplier_name": s["name"],
                "agent": supplier_agents[s["id"]].agent_label,
                "integration": supplier_agents[s["id"]].integration,
                "external": channel.uses_external_agent(s),
            }
            for s in suppliers
        },
    }
