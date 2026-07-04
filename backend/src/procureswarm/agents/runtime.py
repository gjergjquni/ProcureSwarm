"""Agent runners: plan, strategy, evaluate, decide — using live LLMs + tools."""

from __future__ import annotations

import json
from typing import Any

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.tools.analysis import (
    calculate_savings_vs_baseline,
    compare_offers,
    lookup_approval_matrix,
    score_supplier_fit,
)
from procureswarm.tools.calculators import (
    calculate_risk_score,
    calculate_tco,
    check_budget,
    check_compliance,
)


def _citations_block(citations: list[dict[str, Any]], limit: int = 12) -> str:
    lines = []
    for c in citations[:limit]:
        lines.append(
            f"- [{c.get('citation_id')}] {c.get('document_title')} "
            f"({c.get('document_type')}): {c.get('excerpt', '')[:280]}"
        )
    return "\n".join(lines) if lines else "(no citations yet)"


class AgentRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.llm = LLMClient(settings)

    async def plan(self, request: dict[str, Any]) -> dict[str, Any]:
        system = (
            "You are the Planning Agent for an enterprise procurement organization. "
            "The buyer operates in a specific industry — adapt all queries and evaluation criteria to that industry. "
            "Decompose the purchase request into a multi-stage retrieval and evaluation plan. "
            "You do NOT retrieve documents yourself and you do NOT pick a supplier yet. "
            "Stages must include PLANNING, PLANNING_HISTORY, NEGOTIATION, FINANCE, RISK, and COMPLIANCE. "
            "PLANNING_HISTORY is for purchase history, PO records, and historical unit pricing. "
            "Each stage needs a concrete search query derived from the specific request (industry, line items, "
            "category, constraints) — never generic placeholders."
        )
        industry = request.get("industry") or request.get("constraints", {}).get("industry", "GENERAL")
        user = (
            f"Industry vertical: {industry}\n"
            "Procurement request:\n"
            f"{json.dumps(request, indent=2)}\n\n"
            "Return JSON with keys:\n"
            "summary (string),\n"
            "category (string),\n"
            "retrieval_plan (array of {stage, query, document_types: string[], rationale}),\n"
            "evaluation_plan (string[]),\n"
            "negotiation_config ({max_rounds, supplier_count, priority_dimensions: string[]}),\n"
            "success_criteria (string[]),\n"
            "constraints_interpretation (string),\n"
            "reasoning (string)"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
        )
        # Ensure required stages exist
        stages = {item.get("stage", "").upper() for item in data.get("retrieval_plan", [])}
        required = [
            "PLANNING",
            "PLANNING_HISTORY",
            "NEGOTIATION",
            "FINANCE",
            "RISK",
            "COMPLIANCE",
        ]
        plan_items = list(data.get("retrieval_plan") or [])
        if not plan_items:
            data["retrieval_plan"] = await self._generate_retrieval_plan_from_request(request)
            plan_items = data["retrieval_plan"]
        else:
            for stage in required:
                if stage not in stages:
                    refined = await self.refine_retrieval_query(
                        stage, request, data, []
                    )
                    plan_items.append(refined)
        data["retrieval_plan"] = plan_items
        # Evidence goals drive the agentic retrieval orchestrator (not hardcoded nodes)
        data["evidence_goals"] = [
            {
                "goal": item.get("stage", "PLANNING"),
                "stage": item.get("stage", "PLANNING"),
                "query": item.get("query", ""),
                "document_types": item.get("document_types", []),
                "rationale": item.get("rationale", ""),
                "min_citations": 2 if item.get("stage") in ("PLANNING", "COMPLIANCE") else 1,
            }
            for item in plan_items
        ]
        data.setdefault("negotiation_config", {})
        data["negotiation_config"].setdefault("max_rounds", self.settings.negotiation_max_rounds)
        data["negotiation_config"].setdefault("supplier_count", self.settings.negotiation_supplier_count)
        data["negotiation_config"].setdefault("priority_dimensions", ["unit_price", "warranty", "delivery", "payment_terms"])
        data["agent"] = "planning"
        data["model"] = self.settings.vultr_reasoning_model
        return data

    async def _generate_retrieval_plan_from_request(
        self, request: dict[str, Any]
    ) -> list[dict[str, Any]]:
        stages = [
            "PLANNING",
            "PLANNING_HISTORY",
            "NEGOTIATION",
            "FINANCE",
            "RISK",
            "COMPLIANCE",
        ]
        items = []
        for stage in stages:
            items.append(await self.refine_retrieval_query(stage, request, {}, []))
        return items

    async def refine_retrieval_query(
        self,
        stage: str,
        request: dict[str, Any],
        plan: dict[str, Any],
        prior_citations: list[dict[str, Any]],
        prior_retrieval: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Retrieval Agent: decides what to search for at each workflow stage."""
        stage_upper = stage.upper()
        type_hints = {
            "PLANNING": ["POLICY", "PREFERRED_VENDOR", "APPROVAL_MATRIX"],
            "PLANNING_HISTORY": ["PURCHASE_HISTORY", "INVOICE"],
            "NEGOTIATION": ["CONTRACT", "SLA", "WARRANTY", "NEGOTIATION_LOG"],
            "FINANCE": ["INVOICE", "PURCHASE_HISTORY", "BUDGET"],
            "RISK": ["RISK_REPORT", "SUPPLIER_PROFILE"],
            "COMPLIANCE": ["COMPLIANCE", "APPROVAL_MATRIX"],
        }
        system = (
            "You are the Retrieval Agent for enterprise procurement (any industry: restaurant, telecom, "
            "healthcare, hospitality, finance, manufacturing, etc.). "
            f"Generate an optimal search query for stage {stage_upper}. "
            "Ground the query in the specific purchase request — industry, product names, quantities, "
            "budget, tier requirements, delivery and warranty constraints. "
            "Use prior citations to refine or disambiguate when provided."
        )
        industry = request.get("industry") or request.get("constraints", {}).get("industry", "GENERAL")
        prior_queries = [
            {"stage": r.get("stage"), "query": r.get("query"), "hits": len(r.get("results", []))}
            for r in (prior_retrieval or [])
        ]
        user = (
            f"Industry: {industry}\n"
            f"Stage: {stage_upper}\n"
            f"Request:\n{json.dumps(request, indent=2)}\n\n"
            f"Plan summary: {plan.get('summary', '')}\n"
            f"Constraints: {plan.get('constraints_interpretation', '')}\n\n"
            f"Prior retrieval results: {json.dumps(prior_queries)}\n"
            f"Prior citations:\n{_citations_block(prior_citations, limit=8)}\n\n"
            f"Suggested document types: {type_hints.get(stage_upper, [])}\n\n"
            "Return JSON: {stage, query, document_types: string[], rationale, expected_sources: string[]}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="reasoning",
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            line_desc = " ".join(
                li.get("description", "") for li in request.get("line_items", [])
            )
            data = {
                "stage": stage_upper,
                "query": f"{request.get('title', 'procurement')} {line_desc} {stage_upper.lower()} evidence",
                "document_types": type_hints.get(stage_upper, []),
                "rationale": f"Retrieval agent fallback: {exc}",
            }
        data["stage"] = stage_upper
        if not data.get("document_types"):
            data["document_types"] = type_hints.get(stage_upper, [])
        data["agent"] = "retrieval"
        data["model"] = self.settings.vultr_reasoning_model
        return data

    async def prioritize_evidence_goals(
        self,
        goals: list[dict[str, Any]],
        request: dict[str, Any],
        plan: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieval Agent decides execution order for evidence goals."""
        if not goals:
            return []
        if not self.settings.use_live_llm or len(goals) <= 1:
            return goals

        system = (
            "You are the Retrieval Agent. Given evidence goals for enterprise procurement, "
            "decide the optimal search order based on dependencies and urgency."
        )
        user = (
            f"Request: {request.get('title')} ({request.get('industry', 'GENERAL')})\n"
            f"Plan: {plan.get('summary', '')}\n"
            f"Context: {json.dumps(context or {}, default=str)[:800]}\n"
            f"Goals:\n{json.dumps(goals, indent=2)}\n\n"
            "Return JSON: {ordered_goal_indices: [0-based indices in priority order], reasoning: string}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="reasoning",
                temperature=0.1,
            )
            indices = data.get("ordered_goal_indices") or list(range(len(goals)))
            ordered = [goals[i] for i in indices if 0 <= i < len(goals)]
            return ordered or goals
        except Exception:
            return goals

    async def decide_retrieval_action(
        self,
        goal: dict[str, Any],
        request: dict[str, Any],
        plan: dict[str, Any],
        prior_citations: list[dict[str, Any]],
        prior_retrieval: list[dict[str, Any]],
        iteration: int,
        phase: str = "pre_strategy",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Agent decides: search, refine query, or skip."""
        goal_name = goal.get("goal") or goal.get("stage", "PLANNING")
        stage = goal.get("stage", "PLANNING")

        if not self.settings.use_live_llm:
            return {
                "action": "search",
                "stage": stage,
                "query": goal.get("query") or f"{request.get('title', '')} {goal_name} enterprise documents",
                "document_types": goal.get("document_types", []),
                "rationale": "Offline retrieval action",
                "top_k": 5 + iteration,
            }

        system = (
            "You are the Retrieval Agent. Decide the next retrieval action. "
            "You have access to VultronRetriever (Vultr) for document ranking. "
            "If prior citations already satisfy the goal, return action=skip. "
            "If prior search returned poor results, refine the query. "
            "Never use generic queries — ground in the specific purchase request."
        )
        prior_for_goal = [
            r for r in prior_retrieval
            if r.get("goal") == goal_name or r.get("stage") == stage
        ]
        user = (
            f"Phase: {phase}\nIteration: {iteration}\n"
            f"Goal: {json.dumps(goal)}\n"
            f"Request:\n{json.dumps(request, indent=2)}\n\n"
            f"Prior searches this goal: {json.dumps([{'query': r.get('query'), 'hits': len(r.get('results', []))} for r in prior_for_goal])}\n"
            f"All citations so far:\n{_citations_block(prior_citations, limit=10)}\n\n"
            f"Context: {json.dumps(context or {}, default=str)[:600]}\n\n"
            "Return JSON: {action: search|skip, stage, query, document_types: string[], rationale, top_k: 3-8}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="reasoning",
                temperature=0.15,
            )
        except Exception:
            data = await self.refine_retrieval_query(
                stage, request, plan, prior_citations, prior_retrieval
            )
            data["action"] = "search"
            data["top_k"] = 5

        data.setdefault("action", "search")
        data.setdefault("stage", stage)
        data.setdefault("top_k", 5)
        if not data.get("query"):
            data["query"] = goal.get("query") or f"{request.get('title')} {stage.lower()} policy contract evidence"
        if not data.get("document_types"):
            data["document_types"] = goal.get("document_types", [])
        return data

    async def evaluate_retrieval_sufficiency(
        self,
        goal: dict[str, Any],
        request: dict[str, Any],
        results: list[dict[str, Any]],
        all_citations: list[dict[str, Any]],
        iteration: int,
    ) -> dict[str, Any]:
        """Agent evaluates whether retrieved documents satisfy the evidence goal."""
        min_citations = int(goal.get("min_citations", 2))
        hits = len(results)
        goal_name = goal.get("goal") or goal.get("stage", "")

        # Fast deterministic pass when we have strong hits
        if hits >= min_citations and any(r.get("relevance_score", 0) >= 3.5 for r in results):
            return {
                "sufficient": True,
                "confidence": 0.85,
                "gaps": [],
                "reasoning": f"Found {hits} relevant documents with high VultronRetriever scores",
            }

        if not self.settings.use_live_llm:
            sufficient = hits >= min_citations or iteration >= 2
            return {
                "sufficient": sufficient,
                "confidence": 0.6 if sufficient else 0.3,
                "gaps": [] if sufficient else ["Need more relevant enterprise documents"],
                "reasoning": "Offline sufficiency check",
                "suggested_query": f"{request.get('title')} {goal_name} detailed policy requirements",
            }

        system = (
            "You are the Retrieval Agent evaluating evidence sufficiency. "
            "Decide if we have enough grounded documents to proceed with this goal. "
            "Be strict — generic or irrelevant hits are NOT sufficient."
        )
        user = (
            f"Goal: {json.dumps(goal)}\n"
            f"Request: {request.get('title')} | Industry: {request.get('industry', 'GENERAL')}\n"
            f"Iteration: {iteration} | Min citations needed: {min_citations}\n"
            f"This search returned {hits} documents:\n{_citations_block(results, limit=8)}\n\n"
            f"Total citations accumulated: {len(all_citations)}\n\n"
            "Return JSON: {sufficient: boolean, confidence: 0-1, gaps: string[], reasoning: string, suggested_query: string or null}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="reasoning",
                temperature=0.1,
            )
            data.setdefault("sufficient", hits >= min_citations)
            data.setdefault("confidence", 0.5)
            data.setdefault("gaps", [])
            return data
        except Exception:
            sufficient = hits >= min_citations
            return {
                "sufficient": sufficient,
                "confidence": 0.5,
                "gaps": [] if sufficient else ["Insufficient document coverage"],
                "reasoning": f"Fallback: {hits} hits vs {min_citations} required",
                "suggested_query": goal.get("query"),
            }

    async def plan_supplemental_retrieval(
        self,
        request: dict[str, Any],
        negotiation: dict[str, Any],
        strategy: dict[str, Any],
        citations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """After negotiation, agent decides what additional documents to retrieve."""
        offers = negotiation.get("offers") or {}
        supplier_names = [
            o.get("supplier_name") for o in offers.values() if isinstance(o, dict)
        ]
        industry = request.get("industry") or request.get("constraints", {}).get("industry", "GENERAL")

        if not self.settings.use_live_llm:
            return [
                {
                    "goal": "contract_verification",
                    "stage": "NEGOTIATION",
                    "query": f"{request.get('title')} {' '.join(supplier_names[:2])} MSA contract warranty SLA terms",
                    "document_types": ["CONTRACT", "SLA", "WARRANTY"],
                    "rationale": "Verify negotiated terms against signed MSAs",
                    "min_citations": 2,
                },
                {
                    "goal": "finance_validation",
                    "stage": "FINANCE",
                    "query": f"{request.get('title')} invoice historical pricing {industry}",
                    "document_types": ["INVOICE", "PURCHASE_HISTORY"],
                    "rationale": "Validate offer pricing against historical spend",
                    "min_citations": 2,
                },
                {
                    "goal": "compliance_check",
                    "stage": "COMPLIANCE",
                    "query": f"{industry} procurement compliance preferred vendor tier approval",
                    "document_types": ["COMPLIANCE", "APPROVAL_MATRIX", "POLICY"],
                    "rationale": "Confirm regulatory and policy compliance before decision",
                    "min_citations": 2,
                },
            ]

        system = (
            "You are the Retrieval Agent. Negotiation is complete. "
            "Decide what enterprise documents still need to be retrieved before finance/risk/compliance analysis. "
            "Ground queries in the actual suppliers, offers, and industry."
        )
        user = (
            f"Request:\n{json.dumps(request, indent=2)}\n\n"
            f"Strategy: {strategy.get('rationale', '')}\n"
            f"Final offers:\n{json.dumps(list(offers.values())[:4], indent=2, default=str)}\n\n"
            f"Existing citations:\n{_citations_block(citations, limit=8)}\n\n"
            "Return JSON: {evidence_goals: [{goal, stage, query, document_types: string[], rationale, min_citations}]}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="reasoning",
            )
            goals = data.get("evidence_goals") or []
            if goals:
                return goals
        except Exception:
            pass

        return [
            {
                "goal": "post_negotiation_contracts",
                "stage": "NEGOTIATION",
                "query": f"{' '.join(supplier_names)} contract SLA warranty {request.get('category', '')}",
                "document_types": ["CONTRACT", "SLA", "WARRANTY", "NEGOTIATION_LOG"],
                "rationale": "Cross-check final offers against contract terms",
                "min_citations": 2,
            },
            {
                "goal": "post_negotiation_finance",
                "stage": "FINANCE",
                "query": f"{request.get('title')} invoice purchase history unit pricing",
                "document_types": ["INVOICE", "PURCHASE_HISTORY"],
                "rationale": "Finance agent needs invoice evidence",
                "min_citations": 2,
            },
            {
                "goal": "post_negotiation_compliance",
                "stage": "COMPLIANCE",
                "query": f"{industry} compliance approval matrix vendor tier requirements",
                "document_types": ["COMPLIANCE", "APPROVAL_MATRIX", "POLICY"],
                "rationale": "Compliance agent needs policy evidence",
                "min_citations": 2,
            },
        ]

    async def strategy(
        self,
        request: dict[str, Any],
        plan: dict[str, Any],
        citations: list[dict[str, Any]],
        suppliers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        system = (
            "You are the Strategy Agent for enterprise procurement. "
            "Using retrieved policy/history evidence and available suppliers, "
            "design a competitive parallel negotiation strategy. "
            "Select which suppliers to negotiate with and why. "
            "Ground claims in citation_ids when possible."
        )
        user = (
            f"Request:\n{json.dumps(request, indent=2)}\n\n"
            f"Plan summary:\n{plan.get('summary')}\n{plan.get('constraints_interpretation', '')}\n\n"
            f"Retrieved evidence:\n{_citations_block(citations)}\n\n"
            f"Available suppliers:\n{json.dumps(suppliers, indent=2)}\n\n"
            "Return JSON with keys:\n"
            "approach (string),\n"
            "selected_supplier_ids (string[]),\n"
            "selected_suppliers (string[] names),\n"
            "priority (string[]),\n"
            "opening_position (string),\n"
            "walk_away_rules (string[]),\n"
            "rationale (string),\n"
            "citation_ids (string[])"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
        )
        # Tool: score each supplier fit deterministically
        fit_scores = [score_supplier_fit(s, request) for s in suppliers]
        fit_map = {f["supplier_id"]: f for f in fit_scores}
        # Validate supplier selection against known IDs
        known = {s["id"]: s for s in suppliers}
        selected_ids = [sid for sid in data.get("selected_supplier_ids", []) if sid in known]
        if len(selected_ids) < 2:
            selected_ids = [s["id"] for s in suppliers[: self.settings.negotiation_supplier_count]]
        data["selected_supplier_ids"] = selected_ids
        data["selected_suppliers"] = [known[i]["name"] for i in selected_ids if i in known]
        data["suppliers"] = [known[i] for i in selected_ids if i in known]
        data["supplier_fit_scores"] = [fit_map.get(sid, {}) for sid in selected_ids]
        data["tools_used"] = ["score_supplier_fit"]
        data["agent"] = "strategy"
        data["model"] = self.settings.vultr_reasoning_model
        return data

    async def finance_analysis(
        self,
        request: dict[str, Any],
        offers: dict[str, dict[str, Any]],
        citations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        constraints = request.get("constraints", {})
        budget = float(constraints.get("budget_usd", 90000))
        quantity = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
        warranty_min = int(constraints.get("warranty_years_min", 3))

        tool_results = []
        for sid, offer in offers.items():
            tco = calculate_tco(
                offer["unit_price_usd"],
                quantity,
                offer.get("shipping_cost", 0),
                offer.get("warranty_years", warranty_min),
            )
            budget_check = check_budget(tco["tco_usd"], budget)
            tool_results.append(
                {
                    "supplier_id": sid,
                    "supplier_name": offer.get("supplier_name"),
                    "offer": offer,
                    "tco": tco,
                    "budget": budget_check,
                    "tools_used": ["tco_calculator", "budget_checker"],
                }
            )

        system = (
            "You are the Finance Agent. Interpret TCO tool outputs and invoice evidence. "
            "Score each supplier's financial attractiveness 0-100. "
            "Do not invent numbers — use the tool results."
        )
        user = (
            f"Budget: ${budget:,.2f}, Quantity: {quantity}\n"
            f"Tool results:\n{json.dumps(tool_results, indent=2)}\n\n"
            f"Invoice/history evidence:\n{_citations_block(citations)}\n\n"
            "Return JSON: {analyses: [{supplier_id, supplier_name, finance_score, narrative, risks, citation_ids}]}"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
        )
        by_id = {a.get("supplier_id"): a for a in data.get("analyses", [])}
        merged = []
        for row in tool_results:
            llm = by_id.get(row["supplier_id"], {})
            score = llm.get("finance_score")
            if score is None:
                score = round((100 if row["budget"]["within_budget"] else 60) - (row["tco"]["tco_usd"] / budget) * 10, 1)
            merged.append(
                {
                    **row,
                    "finance_score": float(score),
                    "narrative": llm.get("narrative", "TCO evaluated via finance tools."),
                    "risks": llm.get("risks", []),
                    "citation_ids": llm.get("citation_ids", []),
                    "agent": "finance",
                    "model": self.settings.vultr_reasoning_model,
                }
            )
        return merged

    async def risk_analysis(
        self,
        request: dict[str, Any],
        offers: dict[str, dict[str, Any]],
        suppliers: list[dict[str, Any]],
        citations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        delivery_target = int(request.get("constraints", {}).get("delivery_days_max", 21))
        supplier_map = {s["id"]: s for s in suppliers}
        tool_results = []
        for sid, offer in offers.items():
            sup = supplier_map.get(sid, {})
            risk = calculate_risk_score(
                float(sup.get("risk_score", 0.3)),
                float(sup.get("reliability_score", 0.8)),
                int(offer.get("delivery_days", delivery_target)),
                delivery_target,
            )
            tool_results.append(
                {
                    "supplier_id": sid,
                    "supplier_name": offer.get("supplier_name"),
                    "risk": risk,
                    "risk_score": risk["risk_score"],
                    "tools_used": ["risk_calculator", "supplier_lookup"],
                }
            )

        system = (
            "You are the Risk Agent. Interpret risk tool scores and supplier evidence. "
            "Explain delivery, supplier stability, and operational risks. Scores 0-100 where higher is better (lower risk)."
        )
        user = (
            f"Delivery target: {delivery_target} days\n"
            f"Tool results:\n{json.dumps(tool_results, indent=2)}\n\n"
            f"Evidence:\n{_citations_block(citations)}\n\n"
            "Return JSON: {analyses: [{supplier_id, supplier_name, risk_score, narrative, key_risks, citation_ids}]}"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
        )
        by_id = {a.get("supplier_id"): a for a in data.get("analyses", [])}
        merged = []
        for row in tool_results:
            llm = by_id.get(row["supplier_id"], {})
            merged.append(
                {
                    **row,
                    "risk_score": float(llm.get("risk_score", row["risk_score"])),
                    "narrative": llm.get("narrative", "Risk assessed via risk calculator."),
                    "key_risks": llm.get("key_risks", []),
                    "citation_ids": llm.get("citation_ids", []),
                    "agent": "risk",
                    "model": self.settings.vultr_reasoning_model,
                }
            )
        return merged

    async def compliance_analysis(
        self,
        request: dict[str, Any],
        offers: dict[str, dict[str, Any]],
        suppliers: list[dict[str, Any]],
        citations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        constraints = request.get("constraints", {})
        required_tier = constraints.get("preferred_supplier_tier", "TIER_1")
        budget = float(constraints.get("budget_usd", 90000))
        supplier_map = {s["id"]: s for s in suppliers}
        tool_results = []
        for sid, offer in offers.items():
            sup = supplier_map.get(sid, {})
            comp = check_compliance(
                sup.get("tier", "TIER_2"),
                required_tier,
                float(offer.get("total_price_usd", 0)),
                budget * 0.55,
                bool(sup.get("is_preferred", False)),
            )
            approval = lookup_approval_matrix(
                float(offer.get("total_price_usd", 0)),
                request.get("category", "GENERAL"),
                request.get("industry") or constraints.get("industry", "GENERAL"),
            )
            tool_results.append(
                {
                    "supplier_id": sid,
                    "supplier_name": offer.get("supplier_name"),
                    "compliance": comp,
                    "approval_matrix": approval,
                    "tools_used": ["policy_rule_engine", "approval_matrix_lookup"],
                }
            )

        system = (
            "You are the Compliance Agent. Hard rule failures from the policy engine cannot be overridden. "
            "Interpret policy citations and explain approval requirements. "
            "If a supplier violates tier requirements, mark them non-compliant."
        )
        user = (
            f"Required tier: {required_tier}\n"
            f"Rule engine results:\n{json.dumps(tool_results, indent=2)}\n\n"
            f"Policy evidence:\n{_citations_block(citations)}\n\n"
            "Return JSON: {evaluations: [{supplier_id, supplier_name, compliance_score, passed, violations, narrative, approval_level, citation_ids}], summary: string}"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
        )
        by_id = {e.get("supplier_id"): e for e in data.get("evaluations", [])}
        evaluations = []
        for row in tool_results:
            llm = by_id.get(row["supplier_id"], {})
            hard = row["compliance"]
            # Hard rules win
            violations = list(hard.get("violations", []))
            if llm.get("violations"):
                for v in llm["violations"]:
                    if v not in violations:
                        violations.append(v)
            evaluations.append(
                {
                    "supplier_id": row["supplier_id"],
                    "supplier_name": row["supplier_name"],
                    "compliance": {
                        **hard,
                        "violations": violations,
                        "passed": len(violations) == 0 and hard.get("passed", False),
                        "compliance_score": hard["compliance_score"]
                        if not hard.get("violations")
                        else min(hard["compliance_score"], float(llm.get("compliance_score", hard["compliance_score"]))),
                        "narrative": llm.get("narrative", "Compliance checked via policy rules."),
                        "approval_level": llm.get("approval_level", hard.get("approval_level")),
                        "citation_ids": llm.get("citation_ids", []),
                    },
                }
            )
        best = max(evaluations, key=lambda r: r["compliance"]["compliance_score"])
        return {
            "evaluations": evaluations,
            "best_compliance": best,
            "summary": data.get("summary", "Compliance verification complete"),
            "agent": "compliance",
            "model": self.settings.vultr_reasoning_model,
        }

    async def decide(
        self,
        request: dict[str, Any],
        offers: dict[str, dict[str, Any]],
        finance: list[dict[str, Any]],
        risk: list[dict[str, Any]],
        compliance: dict[str, Any],
        citations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        # Deterministic score scaffold, then LLM explains and may adjust within bounds
        finance_m = {f["supplier_id"]: f for f in finance}
        risk_m = {r["supplier_id"]: r for r in risk}
        compliance_m = {c["supplier_id"]: c for c in compliance.get("evaluations", [])}

        scores = []
        for sid, offer in offers.items():
            fin_score = float(finance_m.get(sid, {}).get("finance_score", 50))
            risk_score = float(risk_m.get(sid, {}).get("risk_score", 50))
            comp = compliance_m.get(sid, {}).get("compliance", {})
            comp_score = float(comp.get("compliance_score", 50))
            if not comp.get("passed", True):
                comp_score = min(comp_score, 40)
            price_score = max(0, 100 - (offer["unit_price_usd"] / 1000) * 100)
            delivery_score = max(0, 100 - offer.get("delivery_days", 21))
            warranty_score = offer.get("warranty_years", 3) * 20
            overall = (
                fin_score * 0.25
                + risk_score * 0.20
                + comp_score * 0.25
                + price_score * 0.15
                + delivery_score * 0.05
                + warranty_score * 0.10
            )
            scores.append(
                {
                    "supplier_id": sid,
                    "supplier_name": offer.get("supplier_name"),
                    "overall_score": round(overall, 1),
                    "breakdown": {
                        "finance": fin_score,
                        "risk": risk_score,
                        "compliance": comp_score,
                        "price": round(price_score, 1),
                        "delivery": delivery_score,
                        "warranty": warranty_score,
                    },
                    "offer": offer,
                    "compliant": bool(comp.get("passed", True)),
                }
            )

        # Prefer compliant winners
        compliant_scores = [s for s in scores if s["compliant"]]
        ranking = sorted(compliant_scores or scores, key=lambda x: -x["overall_score"])
        scores.sort(key=lambda x: -x["overall_score"])

        system = (
            "You are the Decision Agent for enterprise procurement. "
            "Synthesize finance, risk, compliance, and negotiation outcomes into an explainable recommendation. "
            "You MUST cite enterprise documents by citation_id. "
            "Prefer compliant suppliers. Do not invent suppliers or prices."
        )
        user = (
            f"Request:\n{json.dumps(request, indent=2)}\n\n"
            f"Scoreboard:\n{json.dumps(ranking, indent=2)}\n\n"
            f"Evidence:\n{_citations_block(citations, limit=16)}\n\n"
            "Return JSON with keys:\n"
            "recommended_supplier_id, recommended_supplier_name, confidence (0-1),\n"
            "overall_score, explanation, pros (string[]), cons (string[]),\n"
            "savings_usd (number), score_breakdown (object), citation_ids (string[]),\n"
            "runner_ups ([{name, score}]), approval_level_required (string),\n"
            "requires_human_approval (true)"
        )
        data = await self.llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="reasoning",
            max_tokens=3000,
        )

        winner = ranking[0]
        rec_id = data.get("recommended_supplier_id")

        # Tools: compare offers and calculate savings
        offer_comparison = compare_offers(offers)
        qty = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
        if rec_id not in offers:
            rec_id = winner["supplier_id"]
        savings_tool = calculate_savings_vs_baseline(offers, rec_id, qty)

        if rec_id not in offers:
            data["recommended_supplier_id"] = rec_id
            data["recommended_supplier_name"] = winner["supplier_name"]
            data["overall_score"] = winner["overall_score"]
            data["score_breakdown"] = winner["breakdown"]

        # Attach full citation objects
        cite_ids = set(data.get("citation_ids") or [])
        attached = [c for c in citations if c.get("citation_id") in cite_ids][:8]
        if len(attached) < 3:
            attached = citations[:8]

        baseline = max(o["unit_price_usd"] for o in offers.values())
        winner_offer = offers[rec_id]
        savings = data.get("savings_usd")
        if savings is None:
            savings = savings_tool.get("savings_usd") or (baseline - winner_offer["unit_price_usd"]) * qty

        return {
            "recommended_supplier_id": rec_id,
            "recommended_supplier_name": data.get("recommended_supplier_name") or winner_offer.get("supplier_name"),
            "confidence": float(data.get("confidence") or min(0.95, 0.7 + winner["overall_score"] / 300)),
            "overall_score": float(data.get("overall_score") or winner["overall_score"]),
            "explanation": data.get("explanation")
            or f"Recommended {winner_offer.get('supplier_name')} based on multi-agent evaluation.",
            "pros": data.get("pros") or [],
            "cons": data.get("cons") or [],
            "savings_usd": round(float(savings), 2),
            "score_breakdown": data.get("score_breakdown") or winner["breakdown"],
            "citations": attached,
            "runner_ups": data.get("runner_ups")
            or [{"name": r["supplier_name"], "score": r["overall_score"]} for r in ranking[1:3]],
            "approval_level_required": data.get("approval_level_required", "DIRECTOR"),
            "requires_human_approval": True,
            "offer_comparison": offer_comparison,
            "savings_analysis": savings_tool,
            "tools_used": ["compare_offers", "calculate_savings", "score_weighting"],
            "agent": "decision",
            "model": self.settings.vultr_reasoning_model,
            "scoreboard": ranking,
        }

    async def negotiate_turn(
        self,
        supplier: dict[str, Any],
        request: dict[str, Any],
        round_num: int,
        max_rounds: int,
        prior_offer: dict[str, Any] | None,
        competitive_signal: dict[str, Any] | None,
        proposed_offer: dict[str, Any],
    ) -> dict[str, Any]:
        """LLM writes negotiation message/rationale; numbers come from proposed_offer (tools)."""
        system = (
            f"You are a supplier negotiation agent for {supplier['name']}. "
            f"Negotiation style: {supplier.get('negotiation_style')}. "
            "You represent the supplier in a competitive enterprise RFP. "
            "Be professional and realistic. Do not invent prices different from the proposed offer numbers."
        )
        user = (
            f"Round {round_num}/{max_rounds}\n"
            f"Buyer request:\n{json.dumps(request, indent=2)}\n"
            f"Your prior offer: {json.dumps(prior_offer)}\n"
            f"Competitive intelligence: {json.dumps(competitive_signal)}\n"
            f"Your proposed offer numbers (authoritative):\n{json.dumps(proposed_offer, indent=2)}\n\n"
            "Return JSON: {message (string spoken to buyer), internal_rationale (string), concessions (string[])}"
        )
        try:
            data = await self.llm.chat_json(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="negotiation",
                temperature=0.5,
                max_tokens=800,
            )
        except Exception:
            data = {
                "message": (
                    f"{supplier['name']} offers ${proposed_offer['unit_price_usd']:.2f}/unit, "
                    f"{proposed_offer.get('warranty_years')}yr warranty, "
                    f"{proposed_offer.get('delivery_days')}-day delivery."
                ),
                "internal_rationale": "Fallback message",
                "concessions": [],
            }
        return data
