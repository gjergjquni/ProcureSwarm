import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.config import Settings
from procureswarm.db.models import (
    AgentRun,
    Approval,
    NegotiationEvent,
    NegotiationOffer,
    NegotiationSession,
    ProcurementRequest,
    Recommendation,
    RetrievalResult,
    Workflow,
    WorkflowEvent,
)
from procureswarm.domain.enums import ApprovalDecision, WorkflowStatus
from procureswarm.graph.state import new_state
from procureswarm.graph.workflow import WorkflowEngine


class ProcurementService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    async def create_request(
        self,
        tenant_id: uuid.UUID,
        data: dict[str, Any],
        created_by: uuid.UUID | None = None,
    ) -> tuple[ProcurementRequest, Workflow]:
        request = ProcurementRequest(
            tenant_id=tenant_id,
            created_by=created_by,
            title=data["title"],
            description=data.get("description"),
            category=data.get("category", "IT_HARDWARE"),
            line_items=data["line_items"],
            constraints=data["constraints"],
            status="SUBMITTED",
        )
        self.session.add(request)
        await self.session.flush()

        workflow_id = uuid.uuid4()
        workflow = Workflow(
            id=workflow_id,
            request_id=request.id,
            status=WorkflowStatus.PENDING.value,
            langgraph_thread_id=str(workflow_id),
        )
        self.session.add(workflow)
        await self.session.flush()
        return request, workflow

    async def execute_workflow(self, workflow: Workflow, request: ProcurementRequest) -> Workflow:
        counters = {"events": 0, "retrieval": 0, "agents": 0}

        async def on_checkpoint(state: dict[str, Any]) -> None:
            await self._checkpoint_workflow(workflow, state, counters)
            await self.session.commit()

        engine = WorkflowEngine(self.session, self.settings, on_checkpoint=on_checkpoint)
        request_dict = {
            "title": request.title,
            "description": request.description,
            "category": request.category,
            "industry": (request.constraints or {}).get("industry", request.category),
            "line_items": request.line_items,
            "constraints": request.constraints,
        }
        state = new_state(str(workflow.id), str(request.id), request_dict)
        workflow.status = WorkflowStatus.PLANNING.value
        workflow.started_at = datetime.utcnow()
        workflow.current_node = "planning"
        await self.session.flush()
        await on_checkpoint(state)

        final_state = await engine.run_until_approval(state)
        await self._persist_artifacts(workflow, final_state, counters)
        await self.session.commit()
        return workflow

    async def _checkpoint_workflow(
        self, workflow: Workflow, state: dict[str, Any], counters: dict[str, int]
    ) -> None:
        """Live progress: update workflow row + append new events/retrieval/agent rows."""
        workflow.status = state.get("status", workflow.status)
        workflow.current_node = state.get("current_node")
        workflow.plan = state.get("plan")
        workflow.strategy = state.get("strategy")
        workflow.state_snapshot = dict(state)

        events = state.get("events", [])
        for event in events[counters["events"] :]:
            self.session.add(
                WorkflowEvent(
                    workflow_id=workflow.id,
                    event_type=event.get("event_type", "UNKNOWN"),
                    node_name=event.get("node_name"),
                    payload=event,
                )
            )
        counters["events"] = len(events)

        for retrieval in state.get("retrieval_results", [])[counters["retrieval"] :]:
            self.session.add(
                RetrievalResult(
                    workflow_id=workflow.id,
                    stage=retrieval.get("stage", "UNKNOWN"),
                    query=retrieval.get("query", ""),
                    source=retrieval.get("source", "unknown"),
                    results=retrieval.get("results", []),
                )
            )
        counters["retrieval"] = len(state.get("retrieval_results", []))

        for msg in state.get("agent_messages", [])[counters["agents"] :]:
            tools = msg.get("tools_used") or []
            self.session.add(
                AgentRun(
                    workflow_id=workflow.id,
                    agent_name=msg.get("agent", "unknown"),
                    node_name=msg.get("agent"),
                    output_summary=msg.get("message"),
                    tools_called=tools if isinstance(tools, list) else [],
                    status="SUCCESS",
                )
            )
        counters["agents"] = len(state.get("agent_messages", []))

    async def _persist_artifacts(
        self, workflow: Workflow, state: dict[str, Any], counters: dict[str, int]
    ) -> None:
        """Final persistence: negotiation session, recommendation (events already checkpointed)."""
        await self._checkpoint_workflow(workflow, state, counters)

        negotiation = state.get("negotiation", {})
        if negotiation.get("offers"):
            session = NegotiationSession(
                workflow_id=workflow.id,
                status="COMPLETED",
                max_rounds=negotiation.get("max_rounds", 4),
                current_round=negotiation.get("rounds_completed", 0),
                ended_at=datetime.utcnow(),
            )
            self.session.add(session)
            await self.session.flush()

            for event in negotiation.get("events", []):
                msg = event.get("message") or event.get("note") or event.get("text") or ""
                if not msg:
                    speaker = event.get("speaker") or event.get("buyer_name") or event.get("supplier_name") or "agent"
                    msg = f"{event.get('event_type', 'MESSAGE')} from {speaker}"
                self.session.add(
                    NegotiationEvent(
                        session_id=session.id,
                        supplier_id=uuid.UUID(event["supplier_id"]) if event.get("supplier_id") else None,
                        event_type=event.get("event_type", "MESSAGE"),
                        message=msg,
                        payload={k: v for k, v in event.items() if k not in ("message", "event_type")},
                    )
                )

            for sid, offer in negotiation.get("offers", {}).items():
                self.session.add(
                    NegotiationOffer(
                        session_id=session.id,
                        supplier_id=uuid.UUID(sid),
                        round=offer.get("round", 1),
                        unit_price_usd=offer["unit_price_usd"],
                        total_price_usd=offer["total_price_usd"],
                        warranty_years=offer.get("warranty_years", 3),
                        delivery_days=offer.get("delivery_days", 21),
                        payment_terms=offer.get("payment_terms", "NET30"),
                        shipping_cost=offer.get("shipping_cost", 0),
                        extras=offer.get("extras", {}),
                        is_final=True,
                    )
                )

        recommendation = state.get("recommendation")
        if recommendation:
            existing = (
                await self.session.execute(
                    select(Recommendation).where(Recommendation.workflow_id == workflow.id)
                )
            ).scalar_one_or_none()
            if not existing:
                self.session.add(
                    Recommendation(
                        workflow_id=workflow.id,
                        supplier_id=uuid.UUID(recommendation["recommended_supplier_id"]),
                        confidence=recommendation["confidence"],
                        overall_score=recommendation["overall_score"],
                        explanation=recommendation["explanation"],
                        pros=recommendation.get("pros", []),
                        cons=recommendation.get("cons", []),
                        savings_usd=recommendation.get("savings_usd"),
                        score_breakdown=recommendation.get("score_breakdown", {}),
                        citations=recommendation.get("citations", []),
                    )
                )

        if state.get("status") == WorkflowStatus.COMPLETED.value:
            workflow.completed_at = datetime.utcnow()

    async def _persist_state(self, workflow: Workflow, state: dict[str, Any]) -> None:
        counters = {"events": 0, "retrieval": 0, "agents": 0}
        await self._persist_artifacts(workflow, state, counters)

    async def process_approval(
        self, workflow_id: uuid.UUID, decision: str, comments: str | None = None
    ) -> Workflow:
        workflow = await self.session.get(Workflow, workflow_id)
        if not workflow:
            raise ValueError("Workflow not found")

        rec = (
            await self.session.execute(select(Recommendation).where(Recommendation.workflow_id == workflow_id))
        ).scalar_one_or_none()

        if rec:
            self.session.add(Approval(recommendation_id=rec.id, decision=decision, comments=comments))

        snapshot = workflow.state_snapshot or {}
        snapshot["approval"] = {"decision": decision, "comments": comments, "timestamp": datetime.utcnow().isoformat()}

        if decision == ApprovalDecision.APPROVED.value:
            engine = WorkflowEngine(self.session, self.settings)
            snapshot = await engine.resume_after_approval(snapshot)
            workflow.status = WorkflowStatus.COMPLETED.value
            workflow.completed_at = datetime.utcnow()
        elif decision == ApprovalDecision.REJECTED.value:
            workflow.status = WorkflowStatus.REJECTED.value
        elif decision == ApprovalDecision.RENEGOTIATE.value:
            counters = {"events": 0, "retrieval": 0, "agents": 0}

            async def on_checkpoint(state: dict[str, Any]) -> None:
                await self._checkpoint_workflow(workflow, state, counters)
                await self.session.commit()

            engine = WorkflowEngine(self.session, self.settings, on_checkpoint=on_checkpoint)
            snapshot["approval"] = None
            snapshot = await engine.run_until_approval(snapshot)
            workflow.status = snapshot.get("status", WorkflowStatus.AWAITING_APPROVAL.value)
            await self._persist_artifacts(workflow, snapshot, counters)
            return workflow

        workflow.state_snapshot = snapshot
        workflow.current_node = snapshot.get("current_node")
        counters = {"events": 0, "retrieval": 0, "agents": 0}
        await self._checkpoint_workflow(workflow, snapshot, counters)
        return workflow

    async def get_workflow(self, workflow_id: uuid.UUID) -> Workflow | None:
        return await self.session.get(Workflow, workflow_id)
