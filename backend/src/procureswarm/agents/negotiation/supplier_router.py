"""Route supplier responses through external webhooks (n8n) or internal LLM agents."""

from __future__ import annotations

import json
from typing import Any

from procureswarm.agents.negotiation.supplier_agent import SupplierNegotiationAgent
from procureswarm.config import Settings
from procureswarm.integrations.messaging.channel import SupplierChannel, supplier_integration
from procureswarm.integrations.messaging.schema import AgentEnvelope, AgentIdentity
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
from procureswarm.tools.negotiation import propose_commercial_offer


class SupplierAgentRouter:
    """
    Universal supplier agent adapter.
    - External: POST to n8n/Zapier/custom webhook (industry-agnostic)
    - Internal: Vultr LLM supplier agent when no webhook configured
    """

    def __init__(
        self,
        supplier: dict[str, Any],
        settings: Settings,
        blackboard: NegotiationBlackboard,
        channel: SupplierChannel | None = None,
    ) -> None:
        self.supplier = supplier
        self.settings = settings
        self.blackboard = blackboard
        self.channel = channel or SupplierChannel(settings)
        self.internal = SupplierNegotiationAgent(supplier, settings, blackboard)
        self.integration = supplier_integration(supplier)

    @property
    def agent_label(self) -> str:
        if self.channel.uses_external_agent(self.supplier):
            return f"{self.supplier['name']} ({self.integration.get('channel_label', 'n8n Agent')})"
        return f"{self.supplier['name']} Agent"

    async def respond(
        self,
        buyer_message: dict[str, Any],
        buyer_name: str,
        request: dict[str, Any],
        workflow_id: str,
        round_num: int,
        max_rounds: int,
        quantity: int,
        warranty_min: int,
        delivery_max: int,
        prior_offer: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        industry = request.get("industry") or request.get("category", "GENERAL")
        category = request.get("category", "GENERAL")
        title = request.get("title", "Procurement Request")

        if self.channel.uses_external_agent(self.supplier):
            board_posts = await self.blackboard.get_posts(workflow_id)
            board_best = await self.blackboard.best_competitor(workflow_id, self.supplier["id"])
            envelope = AgentEnvelope(
                workflow_id=workflow_id,
                round=round_num,
                max_rounds=max_rounds,
                channel=self.integration.get("type", "webhook"),
                subject=f"[RFP] {title} — Round {round_num}/{max_rounds}",
                body=buyer_message.get("message") or "",
                from_agent=AgentIdentity(
                    agent_id=buyer_name,
                    name=buyer_name,
                    role="buyer",
                    organization="Acme Corporation",
                ),
                to_agent=AgentIdentity(
                    agent_id=str(self.supplier["id"]),
                    name=self.supplier["name"],
                    role="supplier",
                    organization=self.supplier["name"],
                ),
                context={
                    "request": request,
                    "industry": industry,
                    "category": category,
                    "buyer_message": buyer_message,
                    "prior_offer": prior_offer,
                    "board_posts": board_posts[-8:],
                    "board_best": board_best,
                    "supplier": {
                        "id": self.supplier["id"],
                        "name": self.supplier["name"],
                        "tier": self.supplier.get("tier"),
                        "negotiation_style": self.supplier.get("negotiation_style"),
                        "min_unit_price": self.supplier.get("min_unit_price"),
                        "base_unit_price": self.supplier.get("base_unit_price"),
                        "profile": self.supplier.get("profile"),
                    },
                    "quantity": quantity,
                    "constraints": request.get("constraints", {}),
                },
                callback_url=f"{self.settings.public_base_url.rstrip('/')}/v1/integrations/supplier/{self.supplier['id']}/reply",
            )
            external_reply = await self.channel.send_and_receive(envelope, self.supplier)
            decision = external_reply.to_agent_decision() if external_reply else {}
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
            supplier_event = {
                "event_type": "SUPPLIER_MESSAGE",
                "speaker": "SUPPLIER",
                "agent": self.agent_label,
                "supplier_id": self.supplier["id"],
                "supplier_name": self.supplier["name"],
                "round": round_num,
                "message": external_reply.message if external_reply else offer.get("message", ""),
                "concessions": (external_reply.concessions if external_reply else []),
                "strategy": decision.get("strategy"),
                "internal_rationale": decision.get("internal_rationale"),
                "integration": self.integration.get("type"),
                "integration_url": self.integration.get("url"),
                "tools_used": offer.get("tools_used", []) + ["external_webhook", "propose_commercial_offer"],
                "model": "n8n_external_agent",
                **offer,
            }
            await self.blackboard.publish_event(workflow_id, supplier_event)
            return supplier_event, offer

        # Internal LLM agent — also log to inbox for unified demo view
        await self.channel.log_internal_message(
            workflow_id,
            self.supplier["id"],
            "outbound",
            subject=f"[RFP] {title} — Round {round_num}",
            body=buyer_message.get("message") or "",
            from_name=buyer_name,
            to_name=self.supplier["name"],
            round=round_num,
        )
        supplier_event, offer = await self.internal.respond(
            buyer_message,
            request,
            workflow_id,
            round_num,
            max_rounds,
            quantity,
            warranty_min,
            delivery_max,
            prior_offer,
        )
        await self.channel.log_internal_message(
            workflow_id,
            self.supplier["id"],
            "inbound",
            subject=f"Re: [RFP] {title} — Round {round_num}",
            body=supplier_event.get("message") or "",
            from_name=self.supplier["name"],
            to_name=buyer_name,
            round=round_num,
            strategy=supplier_event.get("strategy"),
        )
        supplier_event["agent"] = self.agent_label
        supplier_event["integration"] = "internal"
        return supplier_event, offer
