import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from procureswarm.config import Settings, get_settings
from procureswarm.db.models import (
    AgentRun,
    NegotiationEvent,
    NegotiationOffer,
    NegotiationSession,
    Recommendation,
    RetrievalResult,
    Supplier,
    Workflow,
    WorkflowEvent,
)
from procureswarm.db.session import get_db
from procureswarm.domain.schemas import (
    AgentRunResponse,
    ApprovalRequest,
    ApprovalResponse,
    RecommendationResponse,
    WorkflowEventResponse,
    WorkflowResponse,
)
from procureswarm.services.procurement import ProcurementService
from procureswarm.services.report import generate_approval_memo
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard

router = APIRouter(tags=["workflow"])


@router.get("/workflow/{workflow_id}", response_model=WorkflowResponse)
async def get_workflow(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    return workflow


@router.get("/workflow/{workflow_id}/events", response_model=list[WorkflowEventResponse])
async def get_workflow_events(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(
        select(WorkflowEvent).where(WorkflowEvent.workflow_id == workflow_id).order_by(WorkflowEvent.created_at)
    )
    return result.scalars().all()


@router.get("/workflow/{workflow_id}/graph")
async def get_workflow_graph(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")

    node_order = [
        "planning", "evidence_gathering", "strategy", "negotiation_swarm",
        "supplemental_evidence", "finance", "risk", "compliance",
        "decision", "approval", "report",
    ]
    current = workflow.current_node or "planning"
    current_idx = node_order.index(current) if current in node_order else 0

    nodes = []
    labels = {
        "planning": "Planning Agent",
        "evidence_gathering": "Retrieval Agent",
        "strategy": "Strategy Agent",
        "negotiation_swarm": "Negotiation Swarm",
        "supplemental_evidence": "Supplemental Retrieval",
        "finance": "Finance Agent",
        "risk": "Risk Agent",
        "compliance": "Compliance Agent",
        "decision": "Decision Agent",
        "approval": "Human Approval",
        "report": "Report",
    }
    for i, nid in enumerate(node_order):
        if workflow.status == "COMPLETED":
            status = "completed"
        elif i < current_idx:
            status = "completed"
        elif i == current_idx:
            status = "active"
        else:
            status = "pending"
        if nid == "approval" and workflow.status == "AWAITING_APPROVAL":
            status = "active"
        if nid == "report" and workflow.status == "COMPLETED":
            status = "completed"
        nodes.append({"id": nid, "label": labels[nid], "status": status})
    edges = [
        {"from": "planning", "to": "evidence_gathering"},
        {"from": "evidence_gathering", "to": "strategy"},
        {"from": "strategy", "to": "negotiation_swarm"},
        {"from": "negotiation_swarm", "to": "supplemental_evidence"},
        {"from": "supplemental_evidence", "to": "finance"},
        {"from": "finance", "to": "risk"},
        {"from": "risk", "to": "compliance"},
        {"from": "compliance", "to": "decision"},
        {"from": "decision", "to": "approval"},
        {"from": "approval", "to": "report"},
    ]
    snapshot = workflow.state_snapshot or {}
    return {
        "workflow_id": str(workflow_id),
        "current_node": current,
        "status": workflow.status,
        "nodes": nodes,
        "edges": edges,
        "vultr_usage": snapshot.get("vultr_usage"),
        "retrieval_audit": snapshot.get("retrieval_audit"),
    }


@router.get("/workflow/{workflow_id}/state")
async def get_workflow_state(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    return workflow.state_snapshot or {}


@router.get("/workflow/{workflow_id}/retrieval-audit")
async def get_retrieval_audit(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    snap = workflow.state_snapshot or {}
    return {
        "audit": snap.get("retrieval_audit", []),
        "searches": len(snap.get("retrieval_results", [])),
        "citations": len(snap.get("citations", [])),
        "vultr_usage": snap.get("vultr_usage", {}),
    }


@router.get("/workflow/{workflow_id}/retrieval")
async def get_retrieval(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(select(RetrievalResult).where(RetrievalResult.workflow_id == workflow_id))
    rows = result.scalars().all()
    if rows:
        return rows
    workflow = await db.get(Workflow, workflow_id)
    if not workflow or not workflow.state_snapshot:
        return []
    return workflow.state_snapshot.get("retrieval_results", [])


@router.get("/workflow/{workflow_id}/negotiation")
async def get_negotiation(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    session = (
        await db.execute(select(NegotiationSession).where(NegotiationSession.workflow_id == workflow_id))
    ).scalar_one_or_none()
    if not session:
        workflow = await db.get(Workflow, workflow_id)
        snap = (workflow.state_snapshot or {}) if workflow else {}
        neg = snap.get("negotiation", {})
        board = NegotiationBlackboard(get_settings())
        live_board = await board.snapshot(str(workflow_id))
        neg["board_posts"] = live_board.get("board_posts") or neg.get("board_posts", [])
        neg["blackboard_backend"] = live_board.get("backend", neg.get("blackboard_backend"))
        return neg
    offers = (await db.execute(select(NegotiationOffer).where(NegotiationOffer.session_id == session.id))).scalars().all()
    events = (await db.execute(select(NegotiationEvent).where(NegotiationEvent.session_id == session.id).order_by(NegotiationEvent.created_at))).scalars().all()
    supplier_names = {}
    for o in offers:
        if o.supplier_id not in supplier_names:
            s = await db.get(Supplier, o.supplier_id)
            supplier_names[o.supplier_id] = s.name if s else "Unknown"
    workflow = await db.get(Workflow, workflow_id)
    snap_neg = ((workflow.state_snapshot or {}) if workflow else {}).get("negotiation", {})
    board = NegotiationBlackboard(get_settings())
    live_board = await board.snapshot(str(workflow_id))
    return {
        "session_id": str(session.id) if session else None,
        "status": session.status if session else snap_neg.get("status", "ACTIVE"),
        "current_round": session.current_round if session else snap_neg.get("current_round"),
        "board_posts": live_board.get("board_posts") or snap_neg.get("board_posts", []),
        "blackboard_backend": live_board.get("backend", snap_neg.get("blackboard_backend")),
        "threads": snap_neg.get("threads", []),
        "offers": [
            {
                "id": str(o.id),
                "supplier_id": str(o.supplier_id),
                "supplier_name": supplier_names.get(o.supplier_id),
                "round": o.round,
                "unit_price_usd": float(o.unit_price_usd),
                "total_price_usd": float(o.total_price_usd),
                "warranty_years": o.warranty_years,
                "delivery_days": o.delivery_days,
                "payment_terms": o.payment_terms,
                "shipping_cost": float(o.shipping_cost),
                "extras": o.extras,
                "is_final": o.is_final,
            }
            for o in offers
        ],
        "events": [
            {
                "id": str(e.id),
                "supplier_id": str(e.supplier_id) if e.supplier_id else None,
                "event_type": e.event_type,
                "message": e.message,
                "payload": e.payload,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


@router.get("/workflow/{workflow_id}/finance")
async def get_finance(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow or not workflow.state_snapshot:
        return []
    return workflow.state_snapshot.get("finance_analysis", [])


@router.get("/workflow/{workflow_id}/risk")
async def get_risk(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow or not workflow.state_snapshot:
        return []
    return workflow.state_snapshot.get("risk_analysis", [])


@router.get("/workflow/{workflow_id}/compliance")
async def get_compliance(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow or not workflow.state_snapshot:
        return {}
    return workflow.state_snapshot.get("compliance_result", {})


@router.get("/workflow/{workflow_id}/agents", response_model=list[AgentRunResponse])
async def get_agent_runs(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(select(AgentRun).where(AgentRun.workflow_id == workflow_id).order_by(AgentRun.created_at))
    return result.scalars().all()


@router.get("/recommendation/{workflow_id}", response_model=RecommendationResponse)
async def get_recommendation(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    rec = (await db.execute(select(Recommendation).where(Recommendation.workflow_id == workflow_id))).scalar_one_or_none()
    if rec:
        supplier = await db.get(Supplier, rec.supplier_id)
        return RecommendationResponse(
            id=rec.id,
            workflow_id=rec.workflow_id,
            supplier_id=rec.supplier_id,
            supplier_name=supplier.name if supplier else None,
            confidence=rec.confidence,
            overall_score=rec.overall_score,
            explanation=rec.explanation,
            pros=rec.pros,
            cons=rec.cons,
            savings_usd=float(rec.savings_usd) if rec.savings_usd else None,
            score_breakdown=rec.score_breakdown,
            citations=rec.citations,
            created_at=rec.created_at,
        )
    workflow = await db.get(Workflow, workflow_id)
    snap = (workflow.state_snapshot or {}) if workflow else {}
    rec_data = snap.get("recommendation")
    if not rec_data:
        raise HTTPException(404, "Recommendation not ready")
    return RecommendationResponse(
        id=workflow_id,
        workflow_id=workflow_id,
        supplier_id=uuid.UUID(rec_data["recommended_supplier_id"]),
        supplier_name=rec_data.get("recommended_supplier_name"),
        confidence=rec_data["confidence"],
        overall_score=rec_data["overall_score"],
        explanation=rec_data["explanation"],
        pros=rec_data.get("pros", []),
        cons=rec_data.get("cons", []),
        savings_usd=rec_data.get("savings_usd"),
        score_breakdown=rec_data.get("score_breakdown", {}),
        citations=rec_data.get("citations", []),
        created_at=workflow.created_at,
    )


@router.post("/approval", response_model=ApprovalResponse)
async def submit_approval(
    body: ApprovalRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    service = ProcurementService(db, settings)
    try:
        workflow = await service.process_approval(body.workflow_id, body.decision, body.comments)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return ApprovalResponse(
        workflow_id=body.workflow_id,
        decision=body.decision,
        status=workflow.status,
        message=f"Approval processed: {body.decision}",
    )


@router.get("/workflow/{workflow_id}/blackboard")
async def get_blackboard(
    workflow_id: uuid.UUID,
    settings: Annotated[Settings, Depends(get_settings)],
):
    board = NegotiationBlackboard(settings)
    snap = await board.snapshot(str(workflow_id))
    return snap


@router.get("/workflow/{workflow_id}/memo")
async def get_approval_memo(workflow_id: uuid.UUID, db: Annotated[AsyncSession, Depends(get_db)]):
    workflow = await db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    state = workflow.state_snapshot or {}
    state["workflow_id"] = str(workflow_id)
    if state.get("approval"):
        state["approval"] = state["approval"]
    memo = state.get("report", {}).get("approval_memo")
    if not memo:
        memo = generate_approval_memo(state)
    return memo
