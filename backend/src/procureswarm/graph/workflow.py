"""LangGraph procurement workflow with live Vultr agents + multi-stage retrieval."""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.agents.negotiation.swarm import run_negotiation_swarm
from procureswarm.agents.runtime import AgentRuntime
from procureswarm.config import Settings
from procureswarm.db.models import Supplier
from procureswarm.domain.enums import DocumentType, RetrievalStage, WorkflowStatus
from procureswarm.graph.state import ProcurementState
from procureswarm.retrieval.pipeline import HybridRetriever


CheckpointFn = Callable[[ProcurementState], Awaitable[None]]


class WorkflowEngine:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        on_checkpoint: CheckpointFn | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.retriever = HybridRetriever(session, settings)
        self.agents = AgentRuntime(settings)
        self.on_checkpoint = on_checkpoint
        self.graph = self._build_graph()

    async def _emit_checkpoint(self, state: ProcurementState) -> None:
        if self.on_checkpoint:
            await self.on_checkpoint(state)

    def _build_graph(self):
        g = StateGraph(ProcurementState)
        g.add_node("planning", self._planning_node)
        g.add_node("retrieve_planning", self._retrieve_planning_node)
        g.add_node("retrieve_history", self._retrieve_history_node)
        g.add_node("strategy", self._strategy_node)
        g.add_node("negotiation_swarm", self._negotiation_node)
        g.add_node("retrieve_contracts", self._retrieve_contracts_node)
        g.add_node("finance", self._finance_node)
        g.add_node("risk", self._risk_node)
        g.add_node("retrieve_regulations", self._retrieve_regulations_node)
        g.add_node("compliance", self._compliance_node)
        g.add_node("decision", self._decision_node)
        g.add_node("approval", self._approval_node)
        g.add_node("report", self._report_node)

        g.set_entry_point("planning")
        g.add_edge("planning", "retrieve_planning")
        g.add_edge("retrieve_planning", "retrieve_history")
        g.add_edge("retrieve_history", "strategy")
        g.add_edge("strategy", "negotiation_swarm")
        g.add_edge("negotiation_swarm", "retrieve_contracts")
        g.add_edge("retrieve_contracts", "finance")
        g.add_edge("finance", "risk")
        g.add_edge("risk", "retrieve_regulations")
        g.add_edge("retrieve_regulations", "compliance")
        g.add_edge("compliance", "decision")
        g.add_edge("decision", "approval")
        g.add_conditional_edges(
            "approval",
            self._after_approval,
            {"report": "report", "negotiation_swarm": "negotiation_swarm", "end": END},
        )
        g.add_edge("report", END)
        return g.compile()

    def _after_approval(self, state: ProcurementState) -> str:
        approval = state.get("approval") or {}
        decision = approval.get("decision")
        if decision == "APPROVED":
            return "report"
        if decision == "RENEGOTIATE":
            return "negotiation_swarm"
        return "end"

    async def run_until_approval(self, state: ProcurementState) -> ProcurementState:
        final: ProcurementState = state
        async for step in self.graph.astream(state, config={"recursion_limit": 50}, stream_mode="values"):
            final = step
            await self._emit_checkpoint(final)
        return final

    async def resume_after_approval(self, state: ProcurementState) -> ProcurementState:
        if state.get("approval", {}).get("decision") == "APPROVED":
            state = await self._report_node(state)
        return state

    def _event(self, node: str, event_type: str, payload: dict) -> dict:
        return {
            "events": [
                {
                    "id": str(uuid.uuid4()),
                    "event_type": event_type,
                    "node_name": node,
                    "payload": payload,
                    "timestamp": datetime.utcnow().isoformat(),
                }
            ],
            "current_node": node,
            "agent_messages": [
                {
                    "agent": node,
                    "message": payload.get("message", event_type),
                    "timestamp": datetime.utcnow().isoformat(),
                    "model": payload.get("model"),
                }
            ],
        }

    def _plan_query(self, plan: dict[str, Any], stage: str, fallback: str) -> dict[str, Any]:
        for item in plan.get("retrieval_plan", []):
            if str(item.get("stage", "")).upper() == stage.upper():
                return item
        return {"stage": stage, "query": fallback, "document_types": []}

    async def _planning_node(self, state: ProcurementState) -> dict:
        start = time.time()
        try:
            plan = await self.agents.plan(state["request"])
        except Exception as exc:  # noqa: BLE001
            plan = {
                "summary": state["request"].get("title", "Procurement request"),
                "category": state["request"].get("category", "IT_HARDWARE"),
                "retrieval_plan": [
                    {"stage": "PLANNING", "query": "IT hardware procurement policy approval thresholds preferred suppliers", "document_types": ["POLICY", "PREFERRED_VENDOR", "APPROVAL_MATRIX"]},
                    {"stage": "NEGOTIATION", "query": "supplier contracts warranty terms volume discount SLA", "document_types": ["CONTRACT", "SLA", "WARRANTY"]},
                    {"stage": "FINANCE", "query": "invoice laptop fleet maintenance costs", "document_types": ["INVOICE"]},
                    {"stage": "RISK", "query": "supplier risk profile delivery reliability", "document_types": ["RISK_REPORT"]},
                    {"stage": "COMPLIANCE", "query": "preferred vendor tier ESG compliance", "document_types": ["COMPLIANCE", "APPROVAL_MATRIX"]},
                ],
                "negotiation_config": {
                    "max_rounds": self.settings.negotiation_max_rounds,
                    "supplier_count": self.settings.negotiation_supplier_count,
                    "priority_dimensions": ["unit_price", "warranty", "delivery", "payment_terms"],
                },
                "reasoning": f"Fallback plan after agent error: {exc}",
                "agent": "planning",
                "model": "fallback",
            }
        plan["latency_ms"] = int((time.time() - start) * 1000)
        return {
            "status": WorkflowStatus.PLANNING.value,
            "plan": plan,
            **self._event(
                "planning",
                "PLANNING_COMPLETE",
                {
                    "message": plan.get("summary")
                    or f"Plan created with {len(plan.get('retrieval_plan', []))} retrieval stages",
                    "plan": plan,
                    "model": plan.get("model"),
                    "reasoning": plan.get("reasoning"),
                },
            ),
        }

    async def _retrieve_planning_node(self, state: ProcurementState) -> dict:
        item = self._plan_query(
            state.get("plan") or {},
            "PLANNING",
            "IT hardware procurement policy approval thresholds preferred suppliers",
        )
        if not item.get("document_types"):
            item["document_types"] = ["POLICY", "PREFERRED_VENDOR", "APPROVAL_MATRIX"]
        result = await self.retriever.retrieve_for_plan_item(item)
        citations = result.get("results", [])
        return {
            "status": WorkflowStatus.RETRIEVING.value,
            "retrieval_results": [result],
            "citations": citations,
            **self._event(
                "retrieve_planning",
                "RETRIEVAL_COMPLETE",
                {
                    "message": f"VultronRetriever ranked {len(citations)} policy documents",
                    "stage": "PLANNING",
                    "count": len(citations),
                    "source": result.get("source"),
                    "query": result.get("query"),
                },
            ),
        }

    async def _retrieve_history_node(self, state: ProcurementState) -> dict:
        result = await self.retriever.retrieve(
            "historical laptop purchases unit pricing Dell Latitude",
            RetrievalStage.PLANNING,
        )
        citations = result.get("results", [])
        return {
            "retrieval_results": [result],
            "citations": citations,
            **self._event(
                "retrieve_history",
                "RETRIEVAL_COMPLETE",
                {
                    "message": f"Retrieved {len(citations)} purchase history records",
                    "stage": "PLANNING_HISTORY",
                    "source": result.get("source"),
                },
            ),
        }

    async def _strategy_node(self, state: ProcurementState) -> dict:
        tier = state["request"].get("constraints", {}).get("preferred_supplier_tier", "TIER_1")
        stmt = (
            select(Supplier)
            .where(Supplier.is_active.is_(True), Supplier.tier == tier)
            .limit(self.settings.negotiation_supplier_count)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        if len(rows) < self.settings.negotiation_supplier_count:
            stmt = select(Supplier).where(Supplier.is_active.is_(True)).limit(
                self.settings.negotiation_supplier_count
            )
            rows = (await self.session.execute(stmt)).scalars().all()

        suppliers = [
            {
                "id": str(s.id),
                "name": s.name,
                "tier": s.tier,
                "base_unit_price": float(s.base_unit_price),
                "min_unit_price": float(s.min_unit_price),
                "discount_ceiling_pct": s.discount_ceiling_pct,
                "negotiation_style": s.negotiation_style,
                "delivery_units_per_week": s.delivery_units_per_week,
                "payment_terms": s.payment_terms,
                "country_code": s.country_code,
                "risk_score": s.risk_score,
                "reliability_score": s.reliability_score,
                "is_preferred": s.is_preferred,
            }
            for s in rows
        ]

        strategy = await self.agents.strategy(
            state["request"],
            state.get("plan") or {},
            state.get("citations") or [],
            suppliers,
        )
        selected = strategy.get("suppliers") or suppliers
        negotiation = state.get("negotiation") or {}
        negotiation["suppliers"] = selected
        return {
            "status": WorkflowStatus.STRATEGY.value,
            "strategy": strategy,
            "negotiation": negotiation,
            **self._event(
                "strategy",
                "STRATEGY_GENERATED",
                {
                    "message": strategy.get("rationale")
                    or f"Launching negotiation with {len(selected)} suppliers",
                    "suppliers": [s["name"] for s in selected],
                    "model": strategy.get("model"),
                },
            ),
        }

    async def _negotiation_node(self, state: ProcurementState) -> dict:
        suppliers = state.get("negotiation", {}).get("suppliers", [])
        max_rounds = (
            state.get("plan", {}).get("negotiation_config", {}).get("max_rounds")
            or self.settings.negotiation_max_rounds
        )
        live = dict(state)
        live["status"] = WorkflowStatus.NEGOTIATING.value
        live["current_node"] = "negotiation_swarm"
        await self._emit_checkpoint(live)

        async def on_negotiation_progress(partial: dict[str, Any]) -> None:
            negotiation = dict(live.get("negotiation") or {})
            negotiation.update(partial)
            live["negotiation"] = negotiation
            live["status"] = WorkflowStatus.NEGOTIATING.value
            live["current_node"] = "negotiation_swarm"
            await self._emit_checkpoint(live)

        result = await run_negotiation_swarm(
            suppliers,
            state["request"],
            state["workflow_id"],
            max_rounds,
            settings=self.settings,
            on_progress=on_negotiation_progress,
        )
        negotiation = state.get("negotiation") or {}
        negotiation.update(result)
        return {
            "status": WorkflowStatus.NEGOTIATING.value,
            "negotiation": negotiation,
            **self._event(
                "negotiation_swarm",
                "NEGOTIATION_COMPLETE",
                {
                    "message": (
                        f"Buyer agents completed {result['rounds_completed']} rounds — "
                        f"{len(result.get('board_posts', []))} board posts, "
                        f"{len(result.get('threads', []))} supplier threads"
                    ),
                    "offers": list(result["offers"].keys()),
                    "board_posts": len(result.get("board_posts", [])),
                    "model": result.get("model"),
                },
            ),
        }

    async def _retrieve_contracts_node(self, state: ProcurementState) -> dict:
        item = self._plan_query(
            state.get("plan") or {},
            "NEGOTIATION",
            "supplier contracts warranty terms volume discount SLA delivery",
        )
        if not item.get("document_types"):
            item["document_types"] = ["CONTRACT", "SLA", "WARRANTY", "NEGOTIATION_LOG"]
        result = await self.retriever.retrieve_for_plan_item(item)
        return {
            "retrieval_results": [result],
            "citations": result.get("results", []),
            **self._event(
                "retrieve_contracts",
                "RETRIEVAL_COMPLETE",
                {
                    "message": f"VultronRetriever ranked {len(result.get('results', []))} contract clauses",
                    "stage": "NEGOTIATION",
                    "source": result.get("source"),
                },
            ),
        }

    async def _finance_node(self, state: ProcurementState) -> dict:
        item = self._plan_query(
            state.get("plan") or {},
            "FINANCE",
            "invoice laptop fleet maintenance costs",
        )
        invoice_result = await self.retriever.retrieve_for_plan_item(item)
        offers = state.get("negotiation", {}).get("offers", {})
        analyses = await self.agents.finance_analysis(
            state["request"],
            offers,
            invoice_result.get("results", []),
        )
        return {
            "status": WorkflowStatus.FINANCE.value,
            "finance_analysis": analyses,
            "retrieval_results": [invoice_result],
            "citations": invoice_result.get("results", []),
            **self._event(
                "finance",
                "FINANCE_COMPLETE",
                {
                    "message": f"Finance agent evaluated {len(analyses)} offers with TCO tools",
                    "tools": ["tco_calculator", "budget_checker"],
                    "model": self.settings.vultr_reasoning_model,
                },
            ),
        }

    async def _risk_node(self, state: ProcurementState) -> dict:
        item = self._plan_query(
            state.get("plan") or {},
            "RISK",
            "supplier risk profile delivery reliability",
        )
        risk_result = await self.retriever.retrieve_for_plan_item(item)
        analyses = await self.agents.risk_analysis(
            state["request"],
            state.get("negotiation", {}).get("offers", {}),
            state.get("negotiation", {}).get("suppliers", []),
            risk_result.get("results", []),
        )
        return {
            "status": WorkflowStatus.RISK.value,
            "risk_analysis": analyses,
            "retrieval_results": [risk_result],
            "citations": risk_result.get("results", []),
            **self._event(
                "risk",
                "RISK_COMPLETE",
                {
                    "message": f"Risk agent assessed {len(analyses)} suppliers",
                    "tools": ["risk_calculator"],
                    "model": self.settings.vultr_reasoning_model,
                },
            ),
        }

    async def _retrieve_regulations_node(self, state: ProcurementState) -> dict:
        item = self._plan_query(
            state.get("plan") or {},
            "COMPLIANCE",
            "compliance regulations ESG sanctions preferred vendor requirements",
        )
        if not item.get("document_types"):
            item["document_types"] = ["COMPLIANCE", "APPROVAL_MATRIX"]
        result = await self.retriever.retrieve_for_plan_item(item)
        return {
            "retrieval_results": [result],
            "citations": result.get("results", []),
            **self._event(
                "retrieve_regulations",
                "RETRIEVAL_COMPLETE",
                {
                    "message": f"VultronRetriever ranked {len(result.get('results', []))} compliance documents",
                    "stage": "COMPLIANCE",
                    "source": result.get("source"),
                },
            ),
        }

    async def _compliance_node(self, state: ProcurementState) -> dict:
        result = await self.agents.compliance_analysis(
            state["request"],
            state.get("negotiation", {}).get("offers", {}),
            state.get("negotiation", {}).get("suppliers", []),
            state.get("citations") or [],
        )
        return {
            "status": WorkflowStatus.COMPLIANCE.value,
            "compliance_result": result,
            **self._event(
                "compliance",
                "COMPLIANCE_COMPLETE",
                {
                    "message": result.get("summary", "Compliance verification complete"),
                    "violations": sum(
                        len(r["compliance"].get("violations", [])) for r in result.get("evaluations", [])
                    ),
                    "model": result.get("model"),
                },
            ),
        }

    async def _decision_node(self, state: ProcurementState) -> dict:
        recommendation = await self.agents.decide(
            state["request"],
            state.get("negotiation", {}).get("offers", {}),
            state.get("finance_analysis") or [],
            state.get("risk_analysis") or [],
            state.get("compliance_result") or {},
            state.get("citations") or [],
        )
        return {
            "status": WorkflowStatus.AWAITING_APPROVAL.value,
            "recommendation": recommendation,
            "awaiting_approval": True,
            **self._event(
                "decision",
                "DECISION_COMPLETE",
                {
                    "message": (
                        f"Recommended {recommendation.get('recommended_supplier_name')} "
                        f"with {float(recommendation.get('confidence', 0)):.0%} confidence"
                    ),
                    "supplier": recommendation.get("recommended_supplier_name"),
                    "model": recommendation.get("model"),
                    "explanation": recommendation.get("explanation"),
                },
            ),
        }

    async def _approval_node(self, state: ProcurementState) -> dict:
        if not state.get("approval"):
            return {
                "status": WorkflowStatus.AWAITING_APPROVAL.value,
                "awaiting_approval": True,
                **self._event("approval", "AWAITING_APPROVAL", {"message": "Awaiting human approval"}),
            }
        decision = state["approval"]["decision"]
        status = (
            WorkflowStatus.APPROVED.value
            if decision == "APPROVED"
            else WorkflowStatus.REJECTED.value
            if decision == "REJECTED"
            else WorkflowStatus.RENEGOTIATING.value
        )
        return {
            "status": status,
            "awaiting_approval": False,
            **self._event(
                "approval",
                f"APPROVAL_{decision}",
                {
                    "message": f"Human decision: {decision}",
                    "comments": state["approval"].get("comments"),
                },
            ),
        }

    async def _report_node(self, state: ProcurementState) -> dict:
        rec = state.get("recommendation") or {}
        report = {
            "title": f"Procurement Report: {state['request'].get('title', 'Request')}",
            "generated_at": datetime.utcnow().isoformat(),
            "workflow_id": state["workflow_id"],
            "recommendation": rec,
            "negotiation_summary": {
                "rounds": state.get("negotiation", {}).get("rounds_completed"),
                "suppliers": len(state.get("negotiation", {}).get("suppliers", [])),
                "events_count": len(state.get("negotiation", {}).get("events", [])),
            },
            "retrieval_stages": len(state.get("retrieval_results", [])),
            "citation_count": len(state.get("citations", [])),
            "models_used": {
                "reasoning": self.settings.vultr_reasoning_model,
                "chat": self.settings.vultr_chat_model,
                "negotiation": self.settings.vultr_negotiation_model,
                "retriever": self.settings.vultr_rerank_model,
            },
            "status": "COMPLETED",
        }
        return {
            "status": WorkflowStatus.COMPLETED.value,
            "report": report,
            "awaiting_approval": False,
            **self._event("report", "REPORT_GENERATED", {"message": "Final procurement report generated"}),
        }
