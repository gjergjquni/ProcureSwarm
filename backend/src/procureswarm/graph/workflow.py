import time
import uuid
from datetime import datetime
from typing import Any

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.agents.negotiation.swarm import run_negotiation_swarm
from procureswarm.config import Settings
from procureswarm.db.models import Supplier
from procureswarm.domain.enums import DocumentType, RetrievalStage, WorkflowStatus
from procureswarm.graph.state import ProcurementState, new_state
from procureswarm.retrieval.pipeline import HybridRetriever
from procureswarm.tools.calculators import (
    calculate_risk_score,
    calculate_tco,
    check_budget,
    check_compliance,
)


class WorkflowEngine:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.retriever = HybridRetriever(session, settings)
        self.graph = self._build_graph()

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
        g.add_conditional_edges("approval", self._after_approval, {"report": "report", "negotiation_swarm": "negotiation_swarm", "end": END})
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
        result = await self.graph.ainvoke(state, config={"recursion_limit": 50})
        return result

    async def resume_after_approval(self, state: ProcurementState) -> ProcurementState:
        if state.get("approval", {}).get("decision") == "APPROVED":
            state = await self._report_node(state)
        return state

    def _event(self, state: ProcurementState, node: str, event_type: str, payload: dict) -> dict:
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
                }
            ],
        }

    async def _planning_node(self, state: ProcurementState) -> dict:
        start = time.time()
        request = state["request"]
        constraints = request.get("constraints", {})
        plan = {
            "summary": request.get("title", "Procurement request"),
            "category": request.get("category", "IT_HARDWARE"),
            "retrieval_plan": [
                {"stage": "PLANNING", "query": "IT hardware procurement policy approval thresholds", "source": "vector"},
                {"stage": "PLANNING", "query": "historical laptop purchases unit pricing", "source": "postgres"},
                {"stage": "NEGOTIATION", "query": "supplier contracts warranty terms volume discount", "source": "vector"},
                {"stage": "FINANCE", "query": "invoice laptop fleet maintenance costs", "source": "postgres"},
                {"stage": "COMPLIANCE", "query": "preferred vendor tier requirements ESG compliance", "source": "vector"},
            ],
            "evaluation_plan": ["finance_tco", "supplier_risk", "compliance_policy", "decision_synthesis"],
            "negotiation_config": {"max_rounds": self.settings.negotiation_max_rounds, "supplier_count": self.settings.negotiation_supplier_count},
            "constraints": constraints,
            "latency_ms": int((time.time() - start) * 1000),
        }
        return {
            "status": WorkflowStatus.PLANNING.value,
            "plan": plan,
            **self._event(state, "planning", "PLANNING_COMPLETE", {"message": "Procurement plan decomposed into 5 retrieval stages", "plan": plan}),
        }

    async def _retrieve_planning_node(self, state: ProcurementState) -> dict:
        result = await self.retriever.retrieve(
            "IT hardware procurement policy approval thresholds preferred suppliers",
            RetrievalStage.PLANNING,
            [DocumentType.POLICY, DocumentType.PREFERRED_VENDOR, DocumentType.APPROVAL_MATRIX],
        )
        citations = result.get("results", [])
        return {
            "status": WorkflowStatus.RETRIEVING.value,
            "retrieval_results": [result],
            "citations": citations,
            **self._event(state, "retrieve_planning", "RETRIEVAL_COMPLETE", {"message": f"Retrieved {len(citations)} policy documents", "stage": "PLANNING", "count": len(citations)}),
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
            **self._event(state, "retrieve_history", "RETRIEVAL_COMPLETE", {"message": f"Retrieved {len(citations)} purchase history records from PostgreSQL", "stage": "PLANNING_HISTORY", "source": result.get("source")}),
        }

    async def _strategy_node(self, state: ProcurementState) -> dict:
        tier = state["request"].get("constraints", {}).get("preferred_supplier_tier", "TIER_1")
        stmt = select(Supplier).where(Supplier.is_active.is_(True), Supplier.tier == tier).limit(self.settings.negotiation_supplier_count)
        rows = (await self.session.execute(stmt)).scalars().all()
        if len(rows) < self.settings.negotiation_supplier_count:
            stmt = select(Supplier).where(Supplier.is_active.is_(True)).limit(self.settings.negotiation_supplier_count)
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
            }
            for s in rows
        ]
        strategy = {
            "approach": "competitive_parallel_negotiation",
            "suppliers": [s["name"] for s in suppliers],
            "priority": ["unit_price", "warranty", "delivery", "payment_terms"],
            "max_rounds": state.get("plan", {}).get("negotiation_config", {}).get("max_rounds", 4),
        }
        negotiation = state.get("negotiation", {})
        negotiation["suppliers"] = suppliers
        return {
            "status": WorkflowStatus.STRATEGY.value,
            "strategy": strategy,
            "negotiation": negotiation,
            **self._event(state, "strategy", "STRATEGY_GENERATED", {"message": f"Launching negotiation swarm with {len(suppliers)} suppliers", "suppliers": [s["name"] for s in suppliers]}),
        }

    async def _negotiation_node(self, state: ProcurementState) -> dict:
        suppliers = state.get("negotiation", {}).get("suppliers", [])
        max_rounds = state.get("plan", {}).get("negotiation_config", {}).get("max_rounds", 4)
        result = await run_negotiation_swarm(suppliers, state["request"], state["workflow_id"], max_rounds)
        negotiation = state.get("negotiation", {})
        negotiation.update(result)
        return {
            "status": WorkflowStatus.NEGOTIATING.value,
            "negotiation": negotiation,
            **self._event(state, "negotiation_swarm", "NEGOTIATION_COMPLETE", {"message": f"Negotiation completed in {result['rounds_completed']} rounds with shared intelligence", "offers": list(result["offers"].keys())}),
        }

    async def _retrieve_contracts_node(self, state: ProcurementState) -> dict:
        result = await self.retriever.retrieve(
            "supplier contracts warranty terms volume discount SLA delivery",
            RetrievalStage.NEGOTIATION,
            [DocumentType.CONTRACT, DocumentType.SLA, DocumentType.WARRANTY],
        )
        return {
            "retrieval_results": [result],
            "citations": result.get("results", []),
            **self._event(state, "retrieve_contracts", "RETRIEVAL_COMPLETE", {"message": f"Retrieved {len(result.get('results', []))} contract clauses for finance evaluation", "stage": "NEGOTIATION"}),
        }

    async def _finance_node(self, state: ProcurementState) -> dict:
        request = state["request"]
        constraints = request.get("constraints", {})
        budget = float(constraints.get("budget_usd", 90000))
        quantity = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
        warranty_min = int(constraints.get("warranty_years_min", 3))

        invoice_result = await self.retriever.retrieve("invoice laptop maintenance fleet costs", RetrievalStage.FINANCE)
        analyses = []
        offers = state.get("negotiation", {}).get("offers", {})
        for sid, offer in offers.items():
            tco = calculate_tco(
                offer["unit_price_usd"], quantity, offer["shipping_cost"], offer.get("warranty_years", warranty_min)
            )
            budget_check = check_budget(tco["tco_usd"], budget)
            analyses.append({
                "supplier_id": sid,
                "supplier_name": offer.get("supplier_name"),
                "tco": tco,
                "budget": budget_check,
                "finance_score": round((100 if budget_check["within_budget"] else 60) - (tco["tco_usd"] / budget) * 10, 1),
                "tools_used": ["tco_calculator", "budget_checker", "invoice_search"],
            })
        return {
            "status": WorkflowStatus.FINANCE.value,
            "finance_analysis": analyses,
            "retrieval_results": [invoice_result],
            "citations": invoice_result.get("results", []),
            **self._event(state, "finance", "FINANCE_COMPLETE", {"message": f"Finance evaluated {len(analyses)} offers using TCO calculator", "tools": ["tco_calculator", "budget_checker"]}),
        }

    async def _risk_node(self, state: ProcurementState) -> dict:
        constraints = state["request"].get("constraints", {})
        delivery_target = int(constraints.get("delivery_days_max", 21))
        supplier_map = {s["id"]: s for s in state.get("negotiation", {}).get("suppliers", [])}
        risk_result = await self.retriever.retrieve("supplier risk profile delivery reliability", RetrievalStage.RISK)

        analyses = []
        offers = state.get("negotiation", {}).get("offers", {})
        for sid, offer in offers.items():
            sup = supplier_map.get(sid, {})
            risk = calculate_risk_score(
                float(sup.get("risk_score", 0.3)),
                float(sup.get("reliability_score", 0.8)),
                offer["delivery_days"],
                delivery_target,
            )
            analyses.append({
                "supplier_id": sid,
                "supplier_name": offer.get("supplier_name"),
                "risk": risk,
                "risk_score": risk["risk_score"],
                "tools_used": ["risk_calculator", "supplier_lookup"],
            })
        return {
            "status": WorkflowStatus.RISK.value,
            "risk_analysis": analyses,
            "retrieval_results": [risk_result],
            "citations": risk_result.get("results", []),
            **self._event(state, "risk", "RISK_COMPLETE", {"message": f"Risk assessed for {len(analyses)} suppliers", "tools": ["risk_calculator"]}),
        }

    async def _retrieve_regulations_node(self, state: ProcurementState) -> dict:
        result = await self.retriever.retrieve(
            "compliance regulations ESG sanctions preferred vendor requirements",
            RetrievalStage.COMPLIANCE,
            [DocumentType.COMPLIANCE, DocumentType.APPROVAL_MATRIX],
        )
        return {
            "retrieval_results": [result],
            "citations": result.get("results", []),
            **self._event(state, "retrieve_regulations", "RETRIEVAL_COMPLETE", {"message": f"Retrieved {len(result.get('results', []))} compliance documents", "stage": "COMPLIANCE"}),
        }

    async def _compliance_node(self, state: ProcurementState) -> dict:
        constraints = state["request"].get("constraints", {})
        required_tier = constraints.get("preferred_supplier_tier", "TIER_1")
        budget = float(constraints.get("budget_usd", 90000))
        supplier_map = {s["id"]: s for s in state.get("negotiation", {}).get("suppliers", [])}
        offers = state.get("negotiation", {}).get("offers", {})
        results = []
        for sid, offer in offers.items():
            sup = supplier_map.get(sid, {})
            comp = check_compliance(sup.get("tier", "TIER_2"), required_tier, offer["total_price_usd"], budget * 0.55)
            results.append({"supplier_id": sid, "supplier_name": offer.get("supplier_name"), "compliance": comp})
        best = max(results, key=lambda r: r["compliance"]["compliance_score"])
        return {
            "status": WorkflowStatus.COMPLIANCE.value,
            "compliance_result": {"evaluations": results, "best_compliance": best},
            **self._event(state, "compliance", "COMPLIANCE_COMPLETE", {"message": "Compliance verification complete", "violations": sum(len(r["compliance"]["violations"]) for r in results)}),
        }

    async def _decision_node(self, state: ProcurementState) -> dict:
        finance = {f["supplier_id"]: f for f in state.get("finance_analysis", [])}
        risk = {r["supplier_id"]: r for r in state.get("risk_analysis", [])}
        compliance = {c["supplier_id"]: c for c in state.get("compliance_result", {}).get("evaluations", [])}
        offers = state.get("negotiation", {}).get("offers", {})
        citations = state.get("citations", [])[:8]

        scores: list[dict[str, Any]] = []
        for sid, offer in offers.items():
            fin_score = finance.get(sid, {}).get("finance_score", 50)
            risk_score = risk.get(sid, {}).get("risk_score", 50)
            comp_score = compliance.get(sid, {}).get("compliance", {}).get("compliance_score", 50)
            price_score = max(0, 100 - (offer["unit_price_usd"] / 1000) * 100)
            delivery_score = max(0, 100 - offer["delivery_days"])
            warranty_score = offer.get("warranty_years", 3) * 20
            overall = fin_score * 0.25 + risk_score * 0.20 + comp_score * 0.25 + price_score * 0.15 + delivery_score * 0.05 + warranty_score * 0.10
            scores.append({
                "supplier_id": sid,
                "supplier_name": offer.get("supplier_name"),
                "overall_score": round(overall, 1),
                "breakdown": {"finance": fin_score, "risk": risk_score, "compliance": comp_score, "price": round(price_score, 1), "delivery": delivery_score, "warranty": warranty_score},
                "offer": offer,
            })

        scores.sort(key=lambda x: -x["overall_score"])
        winner = scores[0]
        runner_ups = scores[1:3]
        baseline = max(o["offer"]["unit_price_usd"] for o in scores) if scores else winner["offer"]["unit_price_usd"]
        savings = (baseline - winner["offer"]["unit_price_usd"]) * sum(li.get("quantity", 100) for li in state["request"].get("line_items", []))

        recommendation = {
            "recommended_supplier_id": winner["supplier_id"],
            "recommended_supplier_name": winner["supplier_name"],
            "confidence": round(min(0.95, 0.7 + winner["overall_score"] / 300), 2),
            "overall_score": winner["overall_score"],
            "explanation": (
                f"After parallel negotiation, finance TCO analysis, risk assessment, and compliance verification, "
                f"{winner['supplier_name']} offers the best overall value at ${winner['offer']['unit_price_usd']:.2f}/unit "
                f"with {winner['offer'].get('warranty_years', 3)}-year warranty and {winner['offer']['delivery_days']}-day delivery. "
                f"Recommendation grounded in {len(citations)} enterprise document citations."
            ),
            "pros": [
                f"Lowest composite score: {winner['overall_score']}/100",
                f"Within budget with estimated savings of ${savings:,.0f}",
                f"Compliance score: {winner['breakdown']['compliance']}/100",
            ],
            "cons": [f"Runner-up {r['supplier_name']} scored {r['overall_score']}" for r in runner_ups[:2]],
            "savings_usd": round(savings, 2),
            "score_breakdown": winner["breakdown"],
            "citations": citations,
            "runner_ups": [{"name": r["supplier_name"], "score": r["overall_score"]} for r in runner_ups],
        }
        return {
            "status": WorkflowStatus.AWAITING_APPROVAL.value,
            "recommendation": recommendation,
            "awaiting_approval": True,
            **self._event(state, "decision", "DECISION_COMPLETE", {"message": f"Recommended {winner['supplier_name']} with {recommendation['confidence']:.0%} confidence", "supplier": winner["supplier_name"]}),
        }

    async def _approval_node(self, state: ProcurementState) -> dict:
        if not state.get("approval"):
            return {
                "status": WorkflowStatus.AWAITING_APPROVAL.value,
                "awaiting_approval": True,
                **self._event(state, "approval", "AWAITING_APPROVAL", {"message": "Awaiting human approval"}),
            }
        decision = state["approval"]["decision"]
        status = WorkflowStatus.APPROVED.value if decision == "APPROVED" else WorkflowStatus.REJECTED.value if decision == "REJECTED" else WorkflowStatus.RENEGOTIATING.value
        return {
            "status": status,
            "awaiting_approval": False,
            **self._event(state, "approval", f"APPROVAL_{decision}", {"message": f"Human decision: {decision}", "comments": state["approval"].get("comments")}),
        }

    async def _report_node(self, state: ProcurementState) -> dict:
        rec = state.get("recommendation", {})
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
            "status": "COMPLETED",
        }
        return {
            "status": WorkflowStatus.COMPLETED.value,
            "report": report,
            "awaiting_approval": False,
            **self._event(state, "report", "REPORT_GENERATED", {"message": "Final procurement report generated"}),
        }
