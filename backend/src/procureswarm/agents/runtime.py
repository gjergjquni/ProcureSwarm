"""Agent runners: plan, strategy, evaluate, decide — using live LLMs + tools."""

from __future__ import annotations

import json
from typing import Any

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import LLMClient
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
            "You are the Planning Agent for an enterprise procurement department. "
            "Decompose the purchase request into a multi-stage retrieval and evaluation plan. "
            "You do NOT retrieve documents yourself and you do NOT pick a supplier yet. "
            "Stages must include PLANNING, NEGOTIATION, FINANCE, RISK, and COMPLIANCE. "
            "Each stage needs a concrete search query grounded in enterprise policies, contracts, "
            "invoices, risk, or compliance documents."
        )
        user = (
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
        defaults = [
            ("PLANNING", "IT hardware procurement policy approval thresholds preferred suppliers", ["POLICY", "PREFERRED_VENDOR", "APPROVAL_MATRIX"]),
            ("NEGOTIATION", "supplier contracts warranty terms volume discount SLA delivery", ["CONTRACT", "SLA", "WARRANTY"]),
            ("FINANCE", "invoice laptop fleet maintenance costs historical unit pricing", ["INVOICE", "PURCHASE_HISTORY"]),
            ("RISK", "supplier risk profile delivery reliability", ["RISK_REPORT", "SUPPLIER_PROFILE"]),
            ("COMPLIANCE", "preferred vendor tier requirements ESG sanctions compliance", ["COMPLIANCE", "APPROVAL_MATRIX"]),
        ]
        plan_items = list(data.get("retrieval_plan") or [])
        for stage, query, types in defaults:
            if stage not in stages:
                plan_items.append({"stage": stage, "query": query, "document_types": types, "rationale": "Required enterprise stage"})
        data["retrieval_plan"] = plan_items
        data.setdefault("negotiation_config", {})
        data["negotiation_config"].setdefault("max_rounds", self.settings.negotiation_max_rounds)
        data["negotiation_config"].setdefault("supplier_count", self.settings.negotiation_supplier_count)
        data["negotiation_config"].setdefault("priority_dimensions", ["unit_price", "warranty", "delivery", "payment_terms"])
        data["agent"] = "planning"
        data["model"] = self.settings.vultr_reasoning_model
        return data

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
        # Validate supplier selection against known IDs
        known = {s["id"]: s for s in suppliers}
        selected_ids = [sid for sid in data.get("selected_supplier_ids", []) if sid in known]
        if len(selected_ids) < 2:
            selected_ids = [s["id"] for s in suppliers[: self.settings.negotiation_supplier_count]]
        data["selected_supplier_ids"] = selected_ids
        data["selected_suppliers"] = [known[i]["name"] for i in selected_ids if i in known]
        data["suppliers"] = [known[i] for i in selected_ids if i in known]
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
            tool_results.append(
                {
                    "supplier_id": sid,
                    "supplier_name": offer.get("supplier_name"),
                    "compliance": comp,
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
        if rec_id not in offers:
            rec_id = winner["supplier_id"]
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
        qty = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
        winner_offer = offers[rec_id]
        savings = data.get("savings_usd")
        if savings is None:
            savings = (baseline - winner_offer["unit_price_usd"]) * qty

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
