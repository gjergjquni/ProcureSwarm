"""Deliver agent messages to external supplier integrations (n8n webhooks, etc.)."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from procureswarm.config import Settings, get_settings
from procureswarm.integrations.messaging.inbox import MessageInbox
from procureswarm.integrations.messaging.schema import AgentEnvelope, AgentReply

logger = logging.getLogger(__name__)


def parse_n8n_response(data: Any) -> dict[str, Any]:
    """Normalize n8n Respond to Webhook / AI node output."""
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict) and "json" in data and isinstance(data["json"], dict):
        data = data["json"]
    if isinstance(data, dict) and "output" in data and isinstance(data["output"], str):
        try:
            data = json.loads(data["output"])
        except json.JSONDecodeError:
            data = {"message": data["output"]}
    if isinstance(data, dict) and "text" in data and isinstance(data["text"], str):
        try:
            parsed = json.loads(data["text"])
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {"message": data["text"]}
    return data if isinstance(data, dict) else {"message": str(data)}


def supplier_integration(supplier: dict[str, Any]) -> dict[str, Any]:
    """Read integration config from supplier record (persona_config.integration)."""
    persona = supplier.get("persona_config") or {}
    integration = persona.get("integration") or {}
    return {
        "type": integration.get("type", "internal"),
        "url": integration.get("webhook_url") or integration.get("url") or "",
        "enabled": bool(integration.get("enabled", False)),
        "channel_label": integration.get("channel_label", "Agent Channel"),
    }


class SupplierChannel:
    """
    Routes buyer→supplier messages to external webhooks (n8n) or defers to internal agents.
    Every message is logged to the Redis inbox like an email thread.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.inbox = MessageInbox(settings)

    def uses_external_agent(self, supplier: dict[str, Any]) -> bool:
        cfg = supplier_integration(supplier)
        return cfg["enabled"] and cfg["type"] in ("n8n_webhook", "webhook") and bool(cfg["url"])

    async def send_and_receive(
        self,
        envelope: AgentEnvelope,
        supplier: dict[str, Any],
    ) -> AgentReply | None:
        """POST to external webhook; return parsed reply. None = use internal agent."""
        cfg = supplier_integration(supplier)
        if not self.uses_external_agent(supplier):
            return None

        outbound = {
            "direction": "outbound",
            "channel": cfg["type"],
            "channel_label": cfg["channel_label"],
            "subject": envelope.subject,
            "body": envelope.body,
            "from": envelope.from_agent.model_dump(),
            "to": envelope.to_agent.model_dump(),
            "workflow_id": envelope.workflow_id,
            "supplier_id": supplier["id"],
            "round": envelope.round,
            "message_id": envelope.message_id,
            "context_summary": {
                "industry": envelope.context.get("industry"),
                "category": envelope.context.get("category"),
                "title": envelope.context.get("request", {}).get("title"),
            },
        }
        await self.inbox.append(envelope.workflow_id, supplier["id"], outbound)

        url = cfg["url"]
        payload = envelope.model_dump()
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(
                    url,
                    json=payload,
                    headers={"Content-Type": "application/json", "X-ProcureSwarm-Event": "negotiation"},
                )
                resp.raise_for_status()
                data = parse_n8n_response(resp.json())
                reply = AgentReply(
                    message_id=data.get("message_id"),
                    in_reply_to=envelope.message_id,
                    workflow_id=envelope.workflow_id,
                    supplier_id=supplier["id"],
                    round=envelope.round,
                    message=data.get("message") or data.get("body") or "",
                    strategy=data.get("strategy"),
                    price_aggressiveness=float(data.get("price_aggressiveness", 0.5)),
                    match_competitor=bool(data.get("match_competitor", False)),
                    add_value=bool(data.get("add_value", False)),
                    extend_terms=bool(data.get("extend_terms", False)),
                    warranty_years=data.get("warranty_years"),
                    extras=data.get("extras") or {},
                    internal_rationale=data.get("internal_rationale"),
                    concessions=data.get("concessions") or [],
                    agent_name=data.get("agent_name") or f"{supplier['name']} (n8n)",
                    channel=cfg["type"],
                    raw=data,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("External supplier webhook failed %s: %s", url, exc)
            reply = AgentReply(
                in_reply_to=envelope.message_id,
                workflow_id=envelope.workflow_id,
                supplier_id=supplier["id"],
                round=envelope.round,
                message=f"[Integration fallback] Unable to reach external agent at {url}. Error: {exc}",
                strategy="HOLD",
                price_aggressiveness=0.3,
                internal_rationale=f"Webhook error: {exc}",
                channel=f"{cfg['type']}_fallback",
            )

        inbound = {
            "direction": "inbound",
            "channel": reply.channel,
            "channel_label": cfg["channel_label"],
            "subject": f"Re: {envelope.subject}",
            "body": reply.message,
            "from": {"name": reply.agent_name or supplier["name"], "role": "supplier"},
            "to": {"name": envelope.from_agent.name, "role": "buyer"},
            "workflow_id": envelope.workflow_id,
            "supplier_id": supplier["id"],
            "round": envelope.round,
            "in_reply_to": envelope.message_id,
            "strategy": reply.strategy,
        }
        await self.inbox.append(envelope.workflow_id, supplier["id"], inbound)
        return reply

    async def log_internal_message(
        self,
        workflow_id: str,
        supplier_id: str,
        direction: str,
        subject: str,
        body: str,
        from_name: str,
        to_name: str,
        channel: str = "internal",
        **extra: Any,
    ) -> None:
        await self.inbox.append(
            workflow_id,
            supplier_id,
            {
                "direction": direction,
                "channel": channel,
                "channel_label": "ProcureSwarm Internal Agent",
                "subject": subject,
                "body": body,
                "from": {"name": from_name, "role": "buyer" if direction == "outbound" else "supplier"},
                "to": {"name": to_name, "role": "supplier" if direction == "outbound" else "buyer"},
                "workflow_id": workflow_id,
                "supplier_id": supplier_id,
                **extra,
            },
        )
