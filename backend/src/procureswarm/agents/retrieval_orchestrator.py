"""Agent-driven retrieval orchestrator — plans, searches, evaluates, retries until evidence is sufficient."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from procureswarm.agents.runtime import AgentRuntime
from procureswarm.config import Settings
from procureswarm.domain.enums import WorkflowStatus
from procureswarm.retrieval.pipeline import HybridRetriever


def dedupe_citations(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for c in citations:
        cid = c.get("citation_id") or c.get("document_id") or ""
        if cid and cid in seen:
            continue
        if cid:
            seen.add(cid)
        out.append(c)
    return out


class RetrievalOrchestrator:
    """Runs the Retrieval Agent loop: decide → search → evaluate → retry if needed."""

    MAX_ITERATIONS_PER_GOAL = 3

    def __init__(
        self,
        agents: AgentRuntime,
        retriever: HybridRetriever,
        settings: Settings,
    ) -> None:
        self.agents = agents
        self.retriever = retriever
        self.settings = settings

    async def gather_evidence(
        self,
        request: dict[str, Any],
        plan: dict[str, Any],
        goals: list[dict[str, Any]],
        prior_citations: list[dict[str, Any]] | None = None,
        prior_retrieval: list[dict[str, Any]] | None = None,
        phase: str = "pre_strategy",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Execute agent-driven retrieval for a set of evidence goals.
        Returns accumulated results, citations, audit trail, events, and Vultr usage stats.
        """
        all_results: list[dict[str, Any]] = list(prior_retrieval or [])
        all_citations: list[dict[str, Any]] = list(prior_citations or [])
        audit: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        agent_messages: list[dict[str, Any]] = []
        vultr_usage = {
            "rerank_calls": 0,
            "rerank_model": self.settings.vultr_rerank_model,
            "live": self.settings.use_live_llm,
            "provider": "vultr" if self.settings.use_live_llm else "local_fallback",
        }

        ctx = context or {}
        ordered_goals = await self.agents.prioritize_evidence_goals(goals, request, plan, ctx)

        for goal_idx, goal in enumerate(ordered_goals):
            goal_name = goal.get("goal") or goal.get("stage") or f"goal_{goal_idx + 1}"
            iteration = 0
            goal_sufficient = False
            last_query = goal.get("query", "")

            while iteration < self.MAX_ITERATIONS_PER_GOAL and not goal_sufficient:
                iteration += 1

                # Agent decides what to search for this iteration
                action = await self.agents.decide_retrieval_action(
                    goal=goal,
                    request=request,
                    plan=plan,
                    prior_citations=all_citations,
                    prior_retrieval=all_results,
                    iteration=iteration,
                    phase=phase,
                    context=ctx,
                )

                if action.get("action") == "skip":
                    audit.append(
                        {
                            "goal": goal_name,
                            "iteration": iteration,
                            "action": "skip",
                            "reason": action.get("rationale", "Agent skipped — sufficient prior evidence"),
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    goal_sufficient = True
                    break

                plan_item = {
                    "stage": action.get("stage") or goal.get("stage") or "PLANNING",
                    "query": action.get("query") or last_query,
                    "document_types": action.get("document_types") or goal.get("document_types", []),
                    "rationale": action.get("rationale", goal.get("rationale", "")),
                    "top_k": action.get("top_k", 5),
                }
                last_query = plan_item["query"]

                # Execute retrieval via VultronRetriever pipeline
                result = await self.retriever.retrieve_for_plan_item(plan_item)
                result["agent_query"] = plan_item
                result["goal"] = goal_name
                result["iteration"] = iteration
                result["phase"] = phase

                if result.get("rerank_called"):
                    vultr_usage["rerank_calls"] += 1

                new_citations = result.get("results") or []
                all_results.append(result)
                all_citations = dedupe_citations(all_citations + new_citations)

                doc_titles = [c.get("document_title", "Unknown") for c in new_citations[:6]]
                sources = list({c.get("source", "unknown") for c in new_citations})

                audit_entry = {
                    "goal": goal_name,
                    "iteration": iteration,
                    "action": "search",
                    "query": plan_item["query"],
                    "stage": plan_item["stage"],
                    "document_types": plan_item["document_types"],
                    "hits": len(new_citations),
                    "documents_found": doc_titles,
                    "sources": sources,
                    "retriever": result.get("source", "vultron_retriever"),
                    "retriever_model": self.settings.vultr_rerank_model,
                    "candidate_count": result.get("candidate_count", 0),
                    "agent_rationale": plan_item.get("rationale"),
                    "timestamp": datetime.utcnow().isoformat(),
                }
                audit.append(audit_entry)

                search_msg = (
                    f"Retrieval Agent searched: \"{plan_item['query'][:80]}\" → "
                    f"found {len(new_citations)} documents"
                    + (f" ({', '.join(doc_titles[:3])})" if doc_titles else "")
                )
                events.append(
                    {
                        "id": str(uuid.uuid4()),
                        "event_type": "RETRIEVAL_SEARCH" if iteration == 1 else "RETRIEVAL_RETRY",
                        "node_name": "evidence_gathering" if phase == "pre_strategy" else "supplemental_evidence",
                        "payload": {
                            "message": search_msg,
                            "goal": goal_name,
                            "iteration": iteration,
                            "query": plan_item["query"],
                            "hits": len(new_citations),
                            "documents_found": doc_titles,
                            "sources": sources,
                            "retriever_model": self.settings.vultr_rerank_model,
                            "vultr_live": self.settings.use_live_llm,
                            "agent": "retrieval",
                            "tools_used": ["vultron_retriever", "hybrid_search"],
                        },
                        "timestamp": datetime.utcnow().isoformat(),
                    }
                )
                agent_messages.append(
                    {
                        "agent": "retrieval",
                        "message": search_msg,
                        "timestamp": datetime.utcnow().isoformat(),
                        "model": self.settings.vultr_reasoning_model,
                        "tools_used": ["vultron_retriever", "hybrid_search"],
                    }
                )

                # Agent evaluates whether evidence is sufficient
                evaluation = await self.agents.evaluate_retrieval_sufficiency(
                    goal=goal,
                    request=request,
                    results=new_citations,
                    all_citations=all_citations,
                    iteration=iteration,
                )

                if evaluation.get("sufficient"):
                    goal_sufficient = True
                    suff_msg = (
                        f"Evidence sufficient for {goal_name} "
                        f"(confidence {float(evaluation.get('confidence', 0)):.0%}): "
                        f"{evaluation.get('reasoning', '')[:120]}"
                    )
                    audit.append(
                        {
                            "goal": goal_name,
                            "iteration": iteration,
                            "action": "sufficient",
                            "confidence": evaluation.get("confidence"),
                            "reasoning": evaluation.get("reasoning"),
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    events.append(
                        {
                            "id": str(uuid.uuid4()),
                            "event_type": "EVIDENCE_SUFFICIENT",
                            "node_name": "evidence_gathering" if phase == "pre_strategy" else "supplemental_evidence",
                            "payload": {
                                "message": suff_msg,
                                "goal": goal_name,
                                "confidence": evaluation.get("confidence"),
                                "citation_count": len(all_citations),
                                "agent": "retrieval",
                                "model": self.settings.vultr_reasoning_model,
                            },
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    agent_messages.append(
                        {
                            "agent": "retrieval",
                            "message": suff_msg,
                            "timestamp": datetime.utcnow().isoformat(),
                            "model": self.settings.vultr_reasoning_model,
                        }
                    )
                elif iteration >= self.MAX_ITERATIONS_PER_GOAL:
                    gap_msg = (
                        f"Max retrieval iterations reached for {goal_name}. "
                        f"Proceeding with {len(all_citations)} citations. "
                        f"Gaps: {', '.join(evaluation.get('gaps', [])[:3]) or 'none identified'}"
                    )
                    audit.append(
                        {
                            "goal": goal_name,
                            "iteration": iteration,
                            "action": "max_iterations",
                            "gaps": evaluation.get("gaps", []),
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    events.append(
                        {
                            "id": str(uuid.uuid4()),
                            "event_type": "RETRIEVAL_MAX_ITERATIONS",
                            "node_name": "evidence_gathering" if phase == "pre_strategy" else "supplemental_evidence",
                            "payload": {"message": gap_msg, "goal": goal_name, "gaps": evaluation.get("gaps", [])},
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    goal_sufficient = True
                else:
                    retry_msg = (
                        f"Insufficient evidence for {goal_name} — refining search. "
                        f"Gaps: {', '.join(evaluation.get('gaps', ['more relevant documents'])[:3])}"
                    )
                    events.append(
                        {
                            "id": str(uuid.uuid4()),
                            "event_type": "RETRIEVAL_GAP",
                            "node_name": "evidence_gathering" if phase == "pre_strategy" else "supplemental_evidence",
                            "payload": {
                                "message": retry_msg,
                                "goal": goal_name,
                                "gaps": evaluation.get("gaps", []),
                                "next_query_hint": evaluation.get("suggested_query"),
                                "agent": "retrieval",
                            },
                            "timestamp": datetime.utcnow().isoformat(),
                        }
                    )
                    if evaluation.get("suggested_query"):
                        goal = {**goal, "query": evaluation["suggested_query"]}

        summary_msg = (
            f"Retrieval Agent completed {phase.replace('_', ' ')}: "
            f"{len(ordered_goals)} goals, {len(all_results)} searches, "
            f"{len(all_citations)} unique citations via VultronRetriever"
        )
        events.append(
            {
                "id": str(uuid.uuid4()),
                "event_type": "RETRIEVAL_PHASE_COMPLETE",
                "node_name": "evidence_gathering" if phase == "pre_strategy" else "supplemental_evidence",
                "payload": {
                    "message": summary_msg,
                    "phase": phase,
                    "goals": len(ordered_goals),
                    "searches": len(all_results),
                    "citations": len(all_citations),
                    "vultr_rerank_calls": vultr_usage["rerank_calls"],
                    "retriever_model": self.settings.vultr_rerank_model,
                },
                "timestamp": datetime.utcnow().isoformat(),
            }
        )

        return {
            "status": WorkflowStatus.RETRIEVING.value,
            "retrieval_results": all_results,
            "citations": all_citations,
            "retrieval_audit": audit,
            "vultr_usage": vultr_usage,
            "events": events,
            "agent_messages": agent_messages,
        }
