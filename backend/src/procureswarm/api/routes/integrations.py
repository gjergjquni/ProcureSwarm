"""Supplier agent integrations — n8n webhooks, async callbacks, channel inbox."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.config import Settings, get_settings
from procureswarm.db.session import get_db
from procureswarm.integrations.messaging.channel import SupplierChannel, supplier_integration
from procureswarm.integrations.messaging.inbox import MessageInbox
from procureswarm.integrations.messaging.schema import AgentReply

router = APIRouter(prefix="/integrations", tags=["integrations"])


class SupplierReplyPayload(BaseModel):
    workflow_id: str
    supplier_id: str | None = None
    round: int = 1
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
    in_reply_to: str | None = None


@router.get("/channels/{workflow_id}")
async def get_supplier_channels(
    workflow_id: uuid.UUID,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """Email-like message threads for all supplier agent channels in a workflow."""
    inbox = MessageInbox(settings)
    messages = await inbox.get_all_threads(str(workflow_id))
    by_supplier: dict[str, list] = {}
    for msg in messages:
        sid = msg.get("supplier_id", "unknown")
        by_supplier.setdefault(sid, []).append(msg)
    return {
        "workflow_id": str(workflow_id),
        "channels": by_supplier,
        "total_messages": len(messages),
    }


@router.get("/channels/{workflow_id}/{supplier_id}")
async def get_supplier_channel_thread(
    workflow_id: uuid.UUID,
    supplier_id: uuid.UUID,
    settings: Annotated[Settings, Depends(get_settings)],
):
    inbox = MessageInbox(settings)
    thread = await inbox.get_thread(str(workflow_id), str(supplier_id))
    return {"workflow_id": str(workflow_id), "supplier_id": str(supplier_id), "messages": thread}


@router.post("/supplier/{supplier_id}/reply")
async def supplier_async_reply(
    supplier_id: uuid.UUID,
    body: SupplierReplyPayload,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """
    Async callback endpoint for n8n workflows that respond after processing.
    (Sync webhooks use Respond to Webhook node; this is for async pipelines.)
    """
    inbox = MessageInbox(settings)
    reply = AgentReply(
        in_reply_to=body.in_reply_to,
        workflow_id=body.workflow_id,
        supplier_id=str(supplier_id),
        round=body.round,
        message=body.message,
        strategy=body.strategy,
        price_aggressiveness=body.price_aggressiveness,
        match_competitor=body.match_competitor,
        add_value=body.add_value,
        extend_terms=body.extend_terms,
        warranty_years=body.warranty_years,
        extras=body.extras,
        internal_rationale=body.internal_rationale,
        concessions=body.concessions,
        agent_name=body.agent_name,
        channel="webhook_async",
    )
    await inbox.append(
        body.workflow_id,
        str(supplier_id),
        {
            "direction": "inbound",
            "channel": "webhook_async",
            "channel_label": body.agent_name or "External Supplier Agent",
            "subject": f"Async reply — Round {body.round}",
            "body": reply.message,
            "from": {"name": reply.agent_name or "Supplier Agent", "role": "supplier"},
            "to": {"name": "ProcureSwarm Buyer", "role": "buyer"},
            "workflow_id": body.workflow_id,
            "supplier_id": str(supplier_id),
            "round": body.round,
            "strategy": reply.strategy,
        },
    )
    return {"status": "accepted", "message_id": reply.message_id}


@router.get("/config")
async def get_integration_config(
    settings: Annotated[Settings, Depends(get_settings)],
):
    """n8n supplier agent webhooks (one per supplier). Buyer agents stay in ProcureSwarm swarm."""
    return {
        "architecture": "4 internal buyer agents → 4 external n8n supplier agents",
        "buyer_agents": "internal LLM (ProcureSwarm swarm)",
        "supplier_webhooks": {
            "dell": settings.n8n_webhook_dell.strip() or None,
            "lenovo": settings.n8n_webhook_lenovo.strip() or None,
            "hp": settings.n8n_webhook_hp.strip() or None,
            "apple": settings.n8n_webhook_apple.strip() or None,
        },
    }


@router.get("/suppliers/config")
async def list_supplier_integrations(
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    from sqlalchemy import select
    from procureswarm.db.models import Supplier

    rows = (await db.execute(select(Supplier).where(Supplier.is_active.is_(True)))).scalars().all()
    channel = SupplierChannel(settings)
    return [
        {
            "id": str(s.id),
            "name": s.name,
            "integration": supplier_integration(
                {
                    "id": str(s.id),
                    "name": s.name,
                    "persona_config": s.persona_config or {},
                }
            ),
            "external_agent": channel.uses_external_agent(
                {"id": str(s.id), "name": s.name, "persona_config": s.persona_config or {}}
            ),
        }
        for s in rows
    ]


@router.post("/vultr/sync")
async def sync_vultr_vector_store(
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    force: bool = False,
):
    """Upload enterprise documents to Vultr Vector Store (use force=true to re-upload)."""
    from procureswarm.integrations.vultr.vector_sync import sync_documents_to_vultr

    result = await sync_documents_to_vultr(db, settings, force=force)
    await db.commit()
    return result


@router.get("/vultr/status")
async def vultr_integration_status(
    settings: Annotated[Settings, Depends(get_settings)],
):
    """Judge-friendly Vultr connectivity + vector store status."""
    from procureswarm.integrations.vultr.auth import vultr_connectivity_report

    return await vultr_connectivity_report(settings)
