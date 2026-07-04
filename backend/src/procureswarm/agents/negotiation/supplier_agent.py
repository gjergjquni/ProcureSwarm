"""Supplier-side negotiation agent — autonomous ordinates strategy, tools compute commercial terms."""

from __future__ import annotations

import json
from typing import Any

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
from procureswarm.tools.negotiation import propose_commercial_offer


class SupplierNegotiationAgent:
    """Autonomous supplier representative with persona, style, and commercial tool access."""

    def __init__(
        self,
        supplier: dict[str, Any],
        settings: Settings,
        blackboard: NegotiationBlackboard,
    ) -> None:
        self.supplier = supplier
        self.settings = settings
        self.blackboard = blackboard
        self.llm = LLMClient(settings)
        self.name = supplier["name"]
        self.persona = supplier.get("persona_config") or {}
        self.profile = supplier.get("profile") or {}

    async def respond(
        self,
        buyer_message: dict[str, Any],
        request: dict[str, Any],
        workflow_id: str,
        round_num: int,
        max_rounds: int,
        quantity: int,
        warranty_min: int,
        delivery_max: int,
        prior_offer: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """
        Agent decides strategy → tools build offer → agent drafts reply.
        Returns (supplier_event, offer).
        """
        board_posts = await self.blackboard.get_posts(workflow_id)
        board_best = await self.blackboard.best_competitor(workflow_id, self.supplier["id"])

        system = (
            f"You are the lead account executive for {self.name}. "
            f"Negotiation style: {self.supplier.get('negotiation_style')}. "
            f"Business goals: {self.persona.get('business_goals', ['win deal', 'protect margin'])}. "
            f"Profile: {self.profile.get('summary', '')}. "
            "You compete in a multi-supplier RFP. Read the team blackboard for competitor bids. "
            "Decide your commercial strategy — then tools will compute exact numbers. "
            "Never invent prices; your reply must match the tool-computed offer."
        )
        user = (
            f"Round {round_num}/{max_rounds}\n"
            f"Buyer said: {buyer_message.get('message')}\n"
            f"Buyer intent: {buyer_message.get('intent')}\n"
            f"Target price ask: {buyer_message.get('target_price_usd')}\n"
            f"Your prior offer: {json.dumps(prior_offer)}\n"
            f"Best competitor on blackboard: {json.dumps(board_best)}\n"
            f"Recent blackboard: {json.dumps(board_posts[-5:], default=str)}\n"
            f"Your floor price: ${self.supplier.get('min_unit_price')}/unit\n"
            f"Your list price: ${self.supplier.get('base_unit_price')}/unit\n\n"
            "Return JSON strategy for commercial tools:\n"
            "{\n"
            '  "strategy": "MATCH|UNDERcut|VALUE_ADD|HOLD|RELATIONSHIP",\n'
            '  "price_aggressiveness": 0.0-1.0,\n'
            '  "match_competitor": boolean,\n'
            '  "add_value": boolean,\n'
            '  "extend_terms": boolean,\n'
            '  "warranty_years": number,\n'
            '  "extras": {},\n'
            '  "internal_rationale": "string",\n'
            '  "concessions": ["string"],\n'
            '  "message_draft": "professional reply to buyer (no exact prices yet)"\n'
            "}"
        )

        try:
            decision = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="negotiation",
                temperature=0.5,
                max_tokens=900,
            )
        except Exception:
            decision = self._fallback_decision(buyer_message, board_best, round_num, max_rounds, warranty_min)

        offer = propose_commercial_offer(
            self.supplier,
            quantity,
            warranty_min,
            delivery_max,
            round_num,
            max_rounds,
            buyer_message,
            prior_offer,
            decision,
        )

        reply_system = (
            f"You are the account manager for {self.name}. "
            "Write a professional supplier reply. Quote ONLY the offer numbers provided."
        )
        reply_user = (
            f"Buyer: {buyer_message.get('message')}\n"
            f"Your authoritative offer: {json.dumps(offer)}\n"
            f"Your strategy: {decision.get('internal_rationale', decision.get('strategy'))}\n"
            f"Draft: {decision.get('message_draft', '')}\n\n"
            'Return JSON: {"message": "string", "concessions": ["string"]}'
        )
        try:
            reply = await self.llm.chat_json(
                [{"role": "system", "content": reply_system}, {"role": "user", "content": reply_user}],
                purpose="negotiation",
                temperature=0.4,
                max_tokens=600,
            )
        except Exception:
            reply = {"message": self._default_reply(offer), "concessions": list((offer.get("extras") or {}).keys())}

        supplier_event = {
            "event_type": "SUPPLIER_MESSAGE",
            "speaker": "SUPPLIER",
            "agent": f"{self.name} Agent",
            "supplier_id": self.supplier["id"],
            "supplier_name": self.name,
            "round": round_num,
            "message": reply.get("message") or self._default_reply(offer),
            "concessions": reply.get("concessions", []),
            "strategy": decision.get("strategy"),
            "internal_rationale": decision.get("internal_rationale"),
            "tools_used": offer.get("tools_used", []),
            "model": self.settings.vultr_negotiation_model,
            **offer,
        }
        await self.blackboard.publish_event(workflow_id, supplier_event)
        return supplier_event, offer

    def _fallback_decision(
        self,
        buyer_message: dict[str, Any],
        board_best: dict[str, Any] | None,
        round_num: int,
        max_rounds: int,
        warranty_min: int,
    ) -> dict[str, Any]:
        style = self.supplier.get("negotiation_style", "PRICE_LEADER")
        progress = round_num / max(max_rounds, 1)
        return {
            "strategy": "UNDERcut" if board_best else "OPEN",
            "price_aggressiveness": min(1.0, 0.3 + progress * 0.5),
            "match_competitor": board_best is not None,
            "add_value": style in ("VALUE_ADD", "RELATIONSHIP") or buyer_message.get("ask_value_add"),
            "extend_terms": buyer_message.get("ask_better_terms", False),
            "warranty_years": warranty_min + (1 if style == "VALUE_ADD" and round_num >= 2 else 0),
            "extras": {},
            "internal_rationale": f"Competitive response round {round_num} style={style}",
            "concessions": [],
        }

    def _default_reply(self, offer: dict[str, Any]) -> str:
        extras = ", ".join((offer.get("extras") or {}).keys())
        extra_bit = f" Including {extras}." if extras else ""
        return (
            f"We can offer ${offer['unit_price_usd']:.2f}/unit with "
            f"{offer['warranty_years']}-year warranty, {offer['delivery_days']}-day delivery, "
            f"{offer['payment_terms']} terms.{extra_bit}"
        )
