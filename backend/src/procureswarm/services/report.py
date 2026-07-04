"""Generate enterprise approval memo / procurement report artifacts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from procureswarm.config import Settings


def generate_approval_memo(state: dict[str, Any]) -> dict[str, Any]:
    """Build a structured approval memo suitable for Finance / Legal review."""
    request = state.get("request") or {}
    rec = state.get("recommendation") or {}
    negotiation = state.get("negotiation") or {}
    approval = state.get("approval") or {}
    constraints = request.get("constraints") or {}
    vultr = state.get("vultr_usage") or {}
    audit = state.get("retrieval_audit") or []

    lines = [
        "ACME CORPORATION — ENTERPRISE OPERATIONS",
        "PROCUREMENT APPROVAL MEMO",
        "=" * 60,
        f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Workflow ID: {state.get('workflow_id', 'N/A')}",
        f"Status: {'FINAL' if approval.get('decision') == 'APPROVED' else 'DRAFT'}",
        "",
        "1. EXECUTIVE SUMMARY",
        f"   Request: {request.get('title', 'N/A')}",
        f"   Industry: {request.get('industry') or constraints.get('industry', 'GENERAL')}",
        f"   Recommended: {rec.get('recommended_supplier_name', 'Pending')}",
        f"   Confidence: {float(rec.get('confidence', 0)):.0%}",
        f"   Est. savings: ${float(rec.get('savings_usd') or 0):,.2f}",
        f"   Approval level: {rec.get('approval_level_required', 'DIRECTOR')}",
        "",
        f"   {rec.get('explanation', '')}",
        "",
        "2. LINE ITEMS",
    ]
    for li in request.get("line_items") or []:
        lines.append(
            f"   - {li.get('description', 'Item')}: "
            f"{li.get('quantity', 0)} {li.get('unit_of_measure', 'EA')}"
        )

    lines.extend(["", "3. SCORE BREAKDOWN"])
    breakdown = rec.get("score_breakdown") or {}
    for dim, score in breakdown.items():
        lines.append(f"   {dim.title()}: {score}")

    lines.extend(["", "   Pros:"])
    for p in rec.get("pros") or []:
        lines.append(f"     + {p}")
    lines.append("   Cons:")
    for c in rec.get("cons") or []:
        lines.append(f"     - {c}")

    # Finance analysis table
    finance = state.get("finance_analysis") or []
    if finance:
        lines.extend(["", "4. FINANCE ANALYSIS (TCO + Budget Tools)"])
        for f in finance:
            tco = f.get("tco") or {}
            budget = f.get("budget") or {}
            lines.append(
                f"   {f.get('supplier_name')}: score {f.get('finance_score')} | "
                f"TCO ${tco.get('tco_usd', 0):,.0f} | "
                f"{'Within budget' if budget.get('within_budget') else 'OVER BUDGET'}"
            )

    # Risk analysis
    risk = state.get("risk_analysis") or []
    if risk:
        lines.extend(["", "5. RISK ASSESSMENT"])
        for r in risk:
            lines.append(
                f"   {r.get('supplier_name')}: risk score {r.get('risk_score')} — "
                f"{(r.get('narrative') or '')[:100]}"
            )

    # Negotiation summary
    lines.extend(
        [
            "",
            "6. NEGOTIATION SUMMARY",
            f"   Rounds: {negotiation.get('rounds_completed', 0)} | "
            f"Suppliers: {len(negotiation.get('suppliers') or negotiation.get('offers') or {})} | "
            f"Blackboard: {negotiation.get('blackboard_backend', 'redis')}",
            "",
            "   Final offers:",
        ]
    )
    offers = negotiation.get("offers") or {}
    if isinstance(offers, dict):
        for sid, offer in offers.items():
            if isinstance(offer, dict):
                lines.append(
                    f"     - {offer.get('supplier_name', sid)}: "
                    f"${offer.get('unit_price_usd', 0):.2f}/unit, "
                    f"{offer.get('warranty_years', 3)}yr, "
                    f"{offer.get('delivery_days', 21)}d, {offer.get('payment_terms', 'NET30')}"
                )

    comp = rec.get("offer_comparison") or {}
    if comp.get("rankings"):
        lines.extend(["", "   Offer ranking (compare_offers tool):"])
        for i, row in enumerate(comp["rankings"][:4], 1):
            lines.append(f"     {i}. {row.get('supplier_name')}: ${row.get('unit_price_usd')}/unit")

    # Retrieval audit trail
    lines.extend(["", "7. DOCUMENT RETRIEVAL AUDIT (VultronRetriever)"])
    lines.append(f"   Total searches: {len(audit)} | Citations: {len(state.get('citations') or [])}")
    lines.append(f"   Vultr rerank calls: {vultr.get('rerank_calls', 0)} | Model: {vultr.get('rerank_model', 'N/A')}")
    for entry in audit[:12]:
        if entry.get("action") == "search":
            docs = ", ".join(entry.get("documents_found", [])[:3]) or ["(none)"]
            lines.append(
                f"   [{entry.get('goal')}] \"{entry.get('query', '')[:60]}\" → "
                f"{entry.get('hits', 0)} docs ({docs})"
            )

    # Citations
    lines.extend(["", "8. EVIDENCE CITATIONS"])
    for cite in (rec.get("citations") or state.get("citations") or [])[:10]:
        lines.append(
            f"   [{cite.get('citation_id')}] {cite.get('document_title')} "
            f"({cite.get('document_type')}, {cite.get('source', 'unknown')}): "
            f"{(cite.get('excerpt') or '')[:100]}..."
        )

    lines.extend(
        [
            "",
            "9. HUMAN APPROVAL",
            f"   Decision: {approval.get('decision', 'PENDING')}",
            f"   Comments: {approval.get('comments') or '(none)'}",
            "",
            "10. AGENT PIPELINE + VULTR INFRASTRUCTURE",
            "   Planning Agent → Retrieval Agent (agent-driven loop, VultronRetriever)",
            "   → Strategy Agent → Negotiation Swarm (Vultr Kimi) → Supplemental Retrieval",
            "   → Finance/Risk/Compliance (deterministic tools) → Decision → HITL → Report",
            "",
            f"   Vultr reasoning model: {vultr.get('reasoning_model', 'DeepSeek-V4-Flash')}",
            f"   Vultr negotiation model: {vultr.get('negotiation_model', 'Kimi-K2.6')}",
            f"   VultronRetriever model: {vultr.get('rerank_model', 'VultronRetrieverFlash')}",
            f"   Live Vultr: {'Yes' if vultr.get('live') else 'Demo/offline mode'}",
            "",
            "Generated by ProcureSwarm multi-agent workflow.",
            "Commercial numbers computed via deterministic finance/negotiation tools.",
            "Documents ranked via VultronRetriever on Vultr Serverless Inference.",
        ]
    )

    markdown = "\n".join(lines)
    return {
        "format": "markdown",
        "title": f"Approval Memo: {request.get('title', 'Procurement Request')}",
        "content": markdown,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workflow_id": state.get("workflow_id"),
        "status": "FINAL" if approval.get("decision") == "APPROVED" else "DRAFT",
    }


def generate_procurement_report(state: dict[str, Any], settings: Settings | None = None) -> dict[str, Any]:
    """Full structured report object for API + UI."""
    rec = state.get("recommendation") or {}
    memo = generate_approval_memo(state)
    vultr = state.get("vultr_usage") or {}
    settings = settings  # noqa: ARG001 — reserved for future model name override

    return {
        "title": f"Procurement Report: {state.get('request', {}).get('title', 'Request')}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workflow_id": state.get("workflow_id"),
        "recommendation": rec,
        "approval_memo": memo,
        "negotiation_summary": {
            "rounds": state.get("negotiation", {}).get("rounds_completed"),
            "suppliers": len(state.get("negotiation", {}).get("suppliers", [])),
            "events_count": len(state.get("negotiation", {}).get("events", [])),
            "blackboard_backend": state.get("negotiation", {}).get("blackboard_backend", "redis"),
            "offer_comparison": rec.get("offer_comparison"),
        },
        "finance_summary": state.get("finance_analysis") or [],
        "risk_summary": state.get("risk_analysis") or [],
        "compliance_summary": state.get("compliance_result") or {},
        "retrieval_audit": state.get("retrieval_audit") or [],
        "retrieval_searches": len(state.get("retrieval_results") or []),
        "citation_count": len(state.get("citations") or []),
        "tool_invocations": state.get("tool_invocations") or [],
        "vultr_usage": {
            **vultr,
            "reasoning_model": vultr.get("reasoning_model", "deepseek-ai/DeepSeek-V4-Flash"),
            "negotiation_model": vultr.get("negotiation_model", "moonshotai/Kimi-K2.6"),
            "retriever_model": vultr.get("rerank_model", "vultr/VultronRetrieverFlash-Qwen3.5-0.8B"),
        },
        "models_used": {
            "reasoning": vultr.get("reasoning_model", "deepseek-ai/DeepSeek-V4-Flash"),
            "negotiation": vultr.get("negotiation_model", "moonshotai/Kimi-K2.6"),
            "retriever": vultr.get("rerank_model", "vultr/VultronRetrieverFlash-Qwen3.5-0.8B"),
        },
        "status": "COMPLETED",
    }
