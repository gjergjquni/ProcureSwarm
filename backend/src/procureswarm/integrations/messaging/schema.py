"""Universal agent-to-agent message schema — works with n8n, webhooks, email adapters, any industry."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class AgentIdentity(BaseModel):
    agent_id: str
    name: str
    role: str  # buyer | supplier | orchestrator
    organization: str | None = None


class AgentEnvelope(BaseModel):
    """Outbound message from ProcureSwarm to an external supplier agent (n8n, Zapier, etc.)."""

    message_id: str = Field(default_factory=lambda: str(uuid4()))
    protocol_version: str = "1.0"
    workflow_id: str
    round: int
    max_rounds: int
    channel: str = "webhook"  # webhook | telegram | email | internal
    direction: str = "outbound"
    subject: str
    body: str
    from_agent: AgentIdentity
    to_agent: AgentIdentity
    context: dict[str, Any] = Field(default_factory=dict)
    """
    context includes:
      - request: procurement request
      - buyer_message: intent, target_price, board_reference
      - prior_offer, board_posts, board_best
      - supplier_profile, industry, category
    """
    reply_schema: dict[str, Any] = Field(
        default_factory=lambda: {
            "message": "string — professional reply to buyer",
            "strategy": "MATCH|UNDERCUT|VALUE_ADD|HOLD|RELATIONSHIP",
            "price_aggressiveness": "0.0-1.0",
            "match_competitor": "boolean",
            "add_value": "boolean",
            "extend_terms": "boolean",
            "warranty_years": "number",
            "internal_rationale": "string",
            "concessions": ["string"],
        }
    )
    callback_url: str | None = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AgentReply(BaseModel):
    """Inbound reply from external supplier agent."""

    message_id: str | None = None
    in_reply_to: str | None = None
    workflow_id: str
    supplier_id: str
    round: int
    message: str
    strategy: str | None = None
    price_aggressiveness: float = 0.5
    match_competitor: bool = False
    add_value: bool = False
    extend_terms: bool = False
    warranty_years: int | None = None
    extras: dict[str, Any] = Field(default_factory=dict)
    internal_rationale: str | None = None
    concessions: list[str] = Field(default_factory=list)
    agent_name: str | None = None
    channel: str = "webhook"
    raw: dict[str, Any] = Field(default_factory=dict)

    def to_agent_decision(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy or "MATCH",
            "price_aggressiveness": self.price_aggressiveness,
            "match_competitor": self.match_competitor,
            "add_value": self.add_value,
            "extend_terms": self.extend_terms,
            "warranty_years": self.warranty_years,
            "extras": self.extras,
            "internal_rationale": self.internal_rationale or "",
            "concessions": self.concessions,
            "message_draft": self.message,
        }
