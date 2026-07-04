import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from procureswarm.config import Settings, get_settings
from procureswarm.db.models import (
    AgentRun,
    Document,
    NegotiationEvent,
    NegotiationOffer,
    NegotiationSession,
    ProcurementRequest,
    Recommendation,
    RetrievalResult,
    Supplier,
    Tenant,
    Workflow,
    WorkflowEvent,
)
from procureswarm.db.session import AsyncSessionLocal, get_db
from procureswarm.domain.schemas import (
    ApprovalRequest,
    ApprovalResponse,
    ProcurementRequestCreate,
    ProcurementRequestResponse,
    WorkflowStartResponse,
)
from procureswarm.services.procurement import ProcurementService

router = APIRouter(prefix="/procurement", tags=["procurement"])


async def _run_workflow_bg(workflow_id: uuid.UUID, request_id: uuid.UUID, settings: Settings) -> None:
    async with AsyncSessionLocal() as session:
        workflow = await session.get(Workflow, workflow_id)
        request = await session.get(ProcurementRequest, request_id)
        if workflow and request:
            service = ProcurementService(session, settings)
            await service.execute_workflow(workflow, request)
            await session.commit()


@router.post("/request", response_model=WorkflowStartResponse, status_code=202)
async def create_procurement_request(
    body: ProcurementRequestCreate,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    tenant_row = (await db.execute(select(Tenant).limit(1))).scalar_one_or_none()
    if not tenant_row:
        raise HTTPException(503, "Database not seeded")
    tenant_id = tenant_row.id
    service = ProcurementService(db, settings)
    constraints = body.constraints.model_dump()
    constraints["industry"] = body.industry
    request, workflow = await service.create_request(
        tenant_id,
        {
            "title": body.title,
            "description": body.description,
            "category": body.category,
            "industry": body.industry,
            "line_items": [li.model_dump() for li in body.line_items],
            "constraints": constraints,
        },
    )
    await db.commit()
    background_tasks.add_task(_run_workflow_bg, workflow.id, request.id, settings)
    return WorkflowStartResponse(
        request_id=request.id,
        workflow_id=workflow.id,
        status="PLANNING",
        message="Procurement workflow started",
    )


@router.get("/requests", response_model=list[ProcurementRequestResponse])
async def list_requests(db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(select(ProcurementRequest).order_by(ProcurementRequest.created_at.desc()).limit(50))
    return result.scalars().all()
