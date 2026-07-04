"""LangGraph procurement workflow with agent-driven retrieval + live Vultr agents."""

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
from procureswarm.agents.retrieval_orchestrator import RetrievalOrchestrator, dedupe_citations
from procureswarm.agents.runtime import AgentRuntime
from procureswarm.config import Settings
from procureswarm.db.models import Supplier
from procureswarm.domain.enums import WorkflowStatus
from procureswarm.graph.state import ProcurementState
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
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
        self.retrieval_orchestrator = RetrievalOrchestrator(self.agents, self.retriever, settings)
        self.blackboard = NegotiationBlackboard(settings)
        self.on_checkpoint = on_checkpoint
        self.graph = self._build_graph()

    async def _emit_checkpoint(self, state: ProcurementState) -> None:
        if self.on_checkpoint:
            await self.on_checkpoint(state)

    def _build_graph(self):
        g = StateGraph(ProcurementState)
        g.add_node("planning", self._planning_node)
        g.add_node("evidence_gathering", self._evidence_gathering_node)
        g.add_node("strategy", self._strategy_node)
        g.add_node("negotiation_swarm", self._negotiation_node)
        g.add_node("supplemental_evidence", self._supplemental_evidence_node)
        g.add_node("finance", self._finance_node)
        g.add_node("risk", self._risk_node)
        g.add_node("compliance", self._compliance_node)
        g.add_node("decision", self._decision_node)
        g.add_node("approval", self._approval_node)
        g.add_node("report", self._report_node)

        g.set_entry_point("planning")
        g.add_edge("planning", "evidence_gathering")
        g.add_edge("evidence_gathering", "strategy")
        g.add_edge("strategy", "negotiation_swarm")
        g.add_edge("negotiation_swarm", "supplemental_evidence")
        g.add_edge("supplemental_evidence", "finance")
        g.add_edge("finance", "risk")
        g.add_edge("risk", "compliance")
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
            report_update = await self._report_node(state)
            merged = dict(state)
            merged.update(report_update)
            return merged
        return state

    def _merge_vultr_usage(self, state: ProcurementState, new_usage: dict[str, Any]) -> dict[str, Any]:
        existing = dict(state.get("vultr_usage") or {})
        existing["rerank_calls"] = existing.get("rerank_calls", 0) + new_usage.get("rerank_calls", 0)
        existing["rerank_model"] = new_usage.get("rerank_model", self.settings.vultr_rerank_model)
        existing["reasoning_model"] = self.settings.vultr_reasoning_model
        existing["negotiation_model"] = self.settings.vultr_negotiation_model
        existing["live"] = new_usage.get("live", self.settings.use_live_llm)
        existing["provider"] = new_usage.get("provider", "vultr")
        return existing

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
                    "tools_used": payload.get("tools_used") or payload.get("tools") or [],
                }
            ],
        }

    async def _planning_node(self, state: ProcurementState) -> dict:
        start = time.time()
        try:
            plan = await self.agents.plan(state["request"])
        except Exception as exc:  # noqa: BLE001
            plan = {
                "summary": state["request"].get("title", "Procurement request"),
                "category": state["request"].get("category", "IT_HARDWARE"),
                "retrieval_plan": await self.agents._generate_retrieval_plan_from_request(state["request"]),
                "negotiation_config": {
                    "max_rounds": self.settings.negotiation_max_rounds,
                    "supplier_count": self.settings.negotiation_supplier_count,
                    "priority_dimensions": ["unit_price", "warranty", "delivery", "payment_terms"],
                },
                "reasoning": f"Planning agent recovery: {exc}",
                "agent": "planning",
                "model": self.settings.vultr_reasoning_model,
            }
            plan["evidence_goals"] = [
                {
                    "goal": item.get("stage"),
                    "stage": item.get("stage"),
                    "query": item.get("query", ""),
                    "document_types": item.get("document_types", []),
                    "rationale": item.get("rationale", ""),
                    "min_citations": 2,
                }
                for item in plan.get("retrieval_plan", [])
            ]
        plan["latency_ms"] = int((time.time() - start) * 1000)
        goals = plan.get("evidence_goals") or plan.get("retrieval_plan") or []
        return {
            "status": WorkflowStatus.PLANNING.value,
            "plan": plan,
            **self._event(
                "planning",
                "PLANNING_COMPLETE",
                {
                    "message": plan.get("summary")
                    or f"Planning Agent created {len(goals)} evidence goals for agent-driven retrieval",
                    "plan": plan,
                    "evidence_goals": len(goals),
                    "model": plan.get("model"),
                    "reasoning": plan.get("reasoning"),
                    "tools_used": [],
                },
            ),
        }

    async def _evidence_gathering_node(self, state: ProcurementState) -> dict:
        plan = state.get("plan") or {}
        goals = plan.get("evidence_goals") or plan.get("retrieval_plan") or []
        if not goals:
            goals = await self.agents._generate_retrieval_plan_from_request(state["request"])

        result = await self.retrieval_orchestrator.gather_evidence(
            request=state["request"],
            plan=plan,
            goals=goals,
            prior_citations=[],
            prior_retrieval=[],
            phase="pre_strategy",
        )

        return {
            "status": WorkflowStatus.RETRIEVING.value,
            "retrieval_results": result["retrieval_results"],
            "citations": result["citations"],
            "retrieval_audit": result["retrieval_audit"],
            "vultr_usage": self._merge_vultr_usage(state, result["vultr_usage"]),
            "events": result["events"],
            "agent_messages": result["agent_messages"],
            "current_node": "evidence_gathering",
        }

    async def _supplemental_evidence_node(self, state: ProcurementState) -> dict:
        goals = await self.agents.plan_supplemental_retrieval(
            state["request"],
            state.get("negotiation") or {},
            state.get("strategy") or {},
            state.get("citations") or [],
        )

        prior_results = state.get("retrieval_results") or []
        prior_count = len(prior_results)

        result = await self.retrieval_orchestrator.gather_evidence(
            request=state["request"],
            plan=state.get("plan") or {},
            goals=goals,
            prior_citations=state.get("citations") or [],
            prior_retrieval=prior_results,
            phase="post_negotiation",
            context={
                "offers": state.get("negotiation", {}).get("offers", {}),
                "strategy": state.get("strategy", {}).get("rationale", ""),
            },
        )

        new_results = result["retrieval_results"][prior_count:]
        new_audit = result["retrieval_audit"]

        return {
            "status": WorkflowStatus.RETRIEVING.value,
            "retrieval_results": new_results,
            "citations": [c for r in new_results for c in (r.get("results") or [])],
            "retrieval_audit": new_audit,
            "vultr_usage": self._merge_vultr_usage(state, result["vultr_usage"]),
            "events": result["events"],
            "agent_messages": result["agent_messages"],
            "current_node": "supplemental_evidence",
        }

    async def _strategy_node(self, state: ProcurementState) -> dict:
        tier = state["request"].get("constraints", {}).get("preferred_supplier_tier", "TIER_1")
        stmt = select(Supplier).where(Supplier.is_active.is_(True))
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
                "persona_config": s.persona_config or {},
                "profile": s.profile or {},
            }
            for s in rows
            if s.tier == tier or tier == "ANY"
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
                    or f"Strategy Agent selected {len(selected)} suppliers using {len(state.get('citations') or [])} citations",
                    "suppliers": [s["name"] for s in selected],
                    "model": strategy.get("model"),
                    "tools_used": strategy.get("tools_used", []),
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
            blackboard=self.blackboard,
            strategy=state.get("strategy"),
            citations=state.get("citations") or [],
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
                        f"Negotiation swarm: {result['rounds_completed']} rounds, "
                        f"{len(result.get('board_posts', []))} blackboard posts, "
                        f"{len(result.get('threads', []))} supplier threads via {self.settings.vultr_negotiation_model}"
                    ),
                    "offers": list(result["offers"].keys()),
                    "board_posts": len(result.get("board_posts", [])),
                    "model": result.get("model"),
                    "tools_used": result.get("tools_used", []),
                },
            ),
        }

    async def _finance_node(self, state: ProcurementState) -> dict:
        offers = state.get("negotiation", {}).get("offers", {})
        finance_citations = [
            c for c in (state.get("citations") or [])
            if c.get("document_type") in ("INVOICE", "PURCHASE_HISTORY", "BUDGET")
            or c.get("retrieval_stage") == "FINANCE"
        ] or (state.get("citations") or [])[:8]

        analyses = await self.agents.finance_analysis(
            state["request"],
            offers,
            finance_citations,
        )
        return {
            "status": WorkflowStatus.FINANCE.value,
            "finance_analysis": analyses,
            "tool_invocations": [
                {"tool": "tco_calculator", "agent": "finance", "count": len(analyses)},
                {"tool": "budget_checker", "agent": "finance", "count": len(analyses)},
            ],
            **self._event(
                "finance",
                "FINANCE_COMPLETE",
                {
                    "message": f"Finance Agent evaluated {len(analyses)} offers with TCO + budget tools",
                    "tools_used": ["tco_calculator", "budget_checker"],
                    "model": self.settings.vultr_reasoning_model,
                },
            ),
        }

    async def _risk_node(self, state: ProcurementState) -> dict:
        risk_citations = [
            c for c in (state.get("citations") or [])
            if c.get("document_type") in ("RISK_REPORT", "SUPPLIER_PROFILE")
            or c.get("retrieval_stage") == "RISK"
        ] or (state.get("citations") or [])[:8]

        analyses = await self.agents.risk_analysis(
            state["request"],
            state.get("negotiation", {}).get("offers", {}),
            state.get("negotiation", {}).get("suppliers", []),
            risk_citations,
        )
        return {
            "status": WorkflowStatus.RISK.value,
            "risk_analysis": analyses,
            "tool_invocations": [
                {"tool": "risk_calculator", "agent": "risk", "count": len(analyses)},
            ],
            **self._event(
                "risk",
                "RISK_COMPLETE",
                {
                    "message": f"Risk Agent assessed {len(analyses)} suppliers via risk calculator",
                    "tools_used": ["risk_calculator", "supplier_lookup"],
                    "model": self.settings.vultr_reasoning_model,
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
            "tool_invocations": [
                {"tool": "policy_rule_engine", "agent": "compliance"},
                {"tool": "approval_matrix_lookup", "agent": "compliance"},
            ],
            **self._event(
                "compliance",
                "COMPLIANCE_COMPLETE",
                {
                    "message": result.get("summary", "Compliance Agent verified policy rules"),
                    "violations": sum(
                        len(r["compliance"].get("violations", [])) for r in result.get("evaluations", [])
                    ),
                    "model": result.get("model"),
                    "tools_used": ["policy_rule_engine", "approval_matrix_lookup"],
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
                        f"Decision Agent recommends {recommendation.get('recommended_supplier_name')} "
                        f"({float(recommendation.get('confidence', 0)):.0%} confidence, "
                        f"${float(recommendation.get('savings_usd', 0)):,.0f} savings)"
                    ),
                    "supplier": recommendation.get("recommended_supplier_name"),
                    "model": recommendation.get("model"),
                    "explanation": recommendation.get("explanation"),
                    "tools_used": recommendation.get("tools_used", []),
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
        from procureswarm.services.report import generate_procurement_report

        report = generate_procurement_report(state, self.settings)
        memo = report.get("approval_memo", {})
        return {
            "status": WorkflowStatus.COMPLETED.value,
            "report": report,
            "awaiting_approval": False,
            **self._event(
                "report",
                "REPORT_GENERATED",
                {
                    "message": "Executive procurement report + approval memo generated",
                    "memo_title": memo.get("title"),
                    "citation_count": report.get("citation_count"),
                    "vultr_rerank_calls": (state.get("vultr_usage") or {}).get("rerank_calls", 0),
                },
            ),
        }
