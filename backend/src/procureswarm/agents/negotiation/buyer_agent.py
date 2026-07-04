"""Buyer-side procurement agent — negotiates with one supplier using Redis blackboard intel."""

from __future__ import annotations

import json
from typing import Any

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
from procureswarm.tools.analysis import compare_offers


class BuyerNegotiationAgent:
    """Procurement specialist agent assigned to one supplier thread."""

    def __init__(
        self,
        name: str,
        settings: Settings,
        blackboard: NegotiationBlackboard,
    ) -> None:
        self.name = name
        self.settings = settings
        self.blackboard = blackboard
        self.llm = LLMClient(settings)

    async def negotiate_turn(
        self,
        supplier: dict[str, Any],
        request: dict[str, Any],
        workflow_id: str,
        round_num: int,
        max_rounds: int,
        prior_offer: dict[str, Any] | None,
        all_offers: dict[str, dict[str, Any]] | None = None,
        strategy: dict[str, Any] | None = None,
        key_citations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        board_posts = await self.blackboard.get_posts(workflow_id)
        board_best = await self.blackboard.best_competitor(workflow_id, supplier["id"])
        board_summary = [
            {
                "posted_by": p.get("posted_by"),
                "supplier": p.get("supplier_name"),
                "unit_price_usd": p.get("unit_price_usd"),
                "warranty_years": p.get("warranty_years"),
                "note": p.get("note"),
            }
            for p in board_posts[-8:]
        ]

        industry = request.get("industry") or request.get("constraints", {}).get("industry", "GENERAL")

        # Tool: compare all current offers for leverage
        comparison = compare_offers(all_offers or {})
        tools_used = ["redis_blackboard_read", "compare_offers"]

        policy_context = ""
        if key_citations:
            policy_context = "; ".join(
                f"[{c.get('citation_id')}] {c.get('document_title')}"
                for c in key_citations[:4]
            )

        system = (
            f"You are {self.name}, a senior procurement specialist. "
            f"Industry: {industry}. Negotiating with {supplier['name']} for: {request.get('title')}. "
            "Use Redis blackboard competitor bids AND offer comparison tool results for leverage. "
            "Reference policy citations when pushing for compliance. Be professional and assertive."
        )
        qty = sum(li.get("quantity", 0) for li in request.get("line_items", []))
        walk_away = (strategy or {}).get("walk_away_rules") or []
        user = (
            f"Round {round_num}/{max_rounds}\n"
            f"Request: {request.get('title')} | budget ${request.get('constraints', {}).get('budget_usd')} | qty {qty}\n"
            f"Strategy approach: {(strategy or {}).get('approach', 'competitive')}\n"
            f"Walk-away rules: {walk_away}\n"
            f"Policy context: {policy_context or 'none'}\n"
            f"This supplier's last offer: {json.dumps(prior_offer)}\n"
            f"Best competing bid on blackboard: {json.dumps(board_best)}\n"
            f"Offer comparison tool: {json.dumps(comparison.get('rankings', [])[:4])}\n"
            f"Price spread: {comparison.get('spread_pct', 0)}%\n"
            f"Recent blackboard posts: {json.dumps(board_summary)}\n\n"
            "Return JSON:\n"
            "{\n"
            '  "message": "what you say to the supplier",\n'
            '  "intent": "OPENING_ASK|PRESSURE_OUTBID|ASK_VALUE_ADD|FINAL_PUSH|POLICY_HOLD",\n'
            '  "target_price_usd": number or null,\n'
            '  "ask_value_add": boolean,\n'
            '  "ask_better_terms": boolean,\n'
            '  "board_reference": "competitor leverage used or null",\n'
            '  "reasoning": "brief internal rationale"\n'
            "}"
        )

        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="negotiation",
                temperature=0.45,
                max_tokens=800,
            )
        except Exception:
            data = self._fallback_message(supplier, board_best, prior_offer, round_num, max_rounds)

        buyer_event = {
            "event_type": "BUYER_MESSAGE",
            "speaker": "BUYER",
            "agent": self.name,
            "buyer_name": self.name,
            "supplier_id": supplier["id"],
            "supplier_name": supplier["name"],
            "round": round_num,
            "message": data.get("message") or self._default_message(supplier, board_best, prior_offer),
            "intent": data.get("intent") or ("PRESSURE_OUTBID" if board_best else "OPENING_ASK"),
            "board_reference": data.get("board_reference"),
            "target_price_usd": data.get("target_price_usd"),
            "ask_value_add": data.get("ask_value_add", bool(board_best)),
            "ask_better_terms": data.get("ask_better_terms", bool(board_best)),
            "reasoning": data.get("reasoning"),
            "tools_used": tools_used,
            "model": self.settings.vultr_negotiation_model,
            "offer_comparison": comparison,
        }
        await self.blackboard.publish_event(workflow_id, buyer_event)
        return buyer_event

    def _fallback_message(
        self,
        supplier: dict[str, Any],
        board_best: dict[str, Any] | None,
        prior_offer: dict[str, Any] | None,
        round_num: int,
        max_rounds: int,
    ) -> dict[str, Any]:
        if board_best and prior_offer:
            return {
                "message": (
                    f"Hi {supplier['name']} — our team blackboard shows {board_best.get('supplier_name')} "
                    f"at ${board_best.get('unit_price_usd')}/unit. Can you beat that or improve warranty/delivery?"
                ),
                "intent": "PRESSURE_OUTBID",
                "target_price_usd": float(board_best["unit_price_usd"]) * 0.98,
                "ask_value_add": True,
                "ask_better_terms": True,
                "board_reference": f"{board_best.get('supplier_name')} @ ${board_best.get('unit_price_usd')}",
            }
        if prior_offer:
            return {
                "message": (
                    f"Thanks for ${prior_offer.get('unit_price_usd')}/unit. "
                    "We need a more competitive package to advance this RFP."
                ),
                "intent": "FINAL_PUSH" if round_num >= max_rounds else "PRESSURE_OUTBID",
                "target_price_usd": float(prior_offer["unit_price_usd"]) * 0.97,
                "ask_value_add": True,
                "ask_better_terms": True,
            }
        return {
            "message": (
                f"Hello {supplier['name']}, we're sourcing this RFP. "
                "Please send your best unit price, warranty, delivery, and payment terms."
            ),
            "intent": "OPENING_ASK",
            "target_price_usd": None,
            "ask_value_add": False,
            "ask_better_terms": False,
        }

    def _default_message(
        self,
        supplier: dict[str, Any],
        board_best: dict[str, Any] | None,
        prior_offer: dict[str, Any] | None,
    ) -> str:
        if board_best:
            return (
                f"Hi {supplier['name']} — blackboard shows {board_best.get('supplier_name')} "
                f"at ${board_best.get('unit_price_usd')}/unit. Can you outbid them?"
            )
        if prior_offer:
            return f"Thanks for ${prior_offer.get('unit_price_usd')}/unit — can you improve terms?"
        return f"Hello {supplier['name']}, please send your opening commercial offer."
