"""Hybrid retrieval: coarse candidate recall + VultronRetriever ranking (not reasoning)."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.config import Settings
from procureswarm.db.models import Document, DocumentChunk, Invoice, PurchaseHistory, Supplier
from procureswarm.domain.enums import DocumentType, RetrievalStage
from procureswarm.integrations.vultr.client import VultrInferenceClient, simple_embed

logger = logging.getLogger(__name__)


def _title_from_content(text: str) -> str:
    first = (text or "").strip().split("\n", 1)[0].strip()
    if len(first) > 80:
        first = first[:77] + "..."
    return first or "Enterprise Document"


class HybridRetriever:
    """Workflow-driven retrieval. VultronRetriever ranks candidates; chat models never do retrieval."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.vultr = VultrInferenceClient(settings)

    async def retrieve(
        self,
        query: str,
        stage: RetrievalStage,
        document_types: list[DocumentType] | None = None,
        top_k: int = 5,
    ) -> dict[str, Any]:
        # Structured enterprise tables for history / invoices / supplier profiles
        qlow = query.lower()
        if stage == RetrievalStage.PLANNING and "historical" in qlow:
            return await self._postgres_purchase_history(query, stage)
        if stage == RetrievalStage.PLANNING_HISTORY or "purchase history" in qlow or "historical" in qlow:
            pg = await self._postgres_purchase_history(query, stage)
            docs = await self._vector_search(query, stage, document_types, top_k)
            combined = pg["results"] + (docs.get("results") or [])
            return {
                "source": "postgres+vultron",
                "query": query,
                "stage": stage.value,
                "results": combined,
            }
        if "supplier profile" in qlow or "supplier risk" in qlow or stage == RetrievalStage.RISK:
            pg = await self._postgres_suppliers(query, stage)
            # Also pull risk-related documents via VultronRetriever
            docs = await self._vector_search(query, stage, document_types or [DocumentType.RISK_REPORT], top_k)
            if docs["results"]:
                return {
                    "source": "postgres+vultron",
                    "query": query,
                    "stage": stage.value,
                    "results": pg["results"] + docs["results"],
                }
            return pg
        if "invoice" in qlow or stage == RetrievalStage.FINANCE:
            pg_result = await self._postgres_invoices(query, stage)
            docs = await self._vector_search(query, stage, document_types, top_k)
            return {
                "source": "postgres+vultron",
                "query": query,
                "stage": stage.value,
                "results": (pg_result["results"] or []) + (docs.get("results") or []),
            }

        # Primary path: Vultr Vector Store semantic search + VultronRetriever rerank
        vultr_hits = await self._vultr_vector_retrieve(query, stage, document_types, top_k)
        if vultr_hits.get("results"):
            return vultr_hits

        return await self._vector_search(query, stage, document_types, top_k)

    async def _vultr_vector_retrieve(
        self,
        query: str,
        stage: RetrievalStage,
        document_types: list[DocumentType] | None,
        top_k: int,
    ) -> dict[str, Any]:
        """Search Vultr Vector Store, then rerank with VultronRetriever."""
        if not self.vultr.live:
            return {"source": "vultr_vector_store", "query": query, "stage": stage.value, "results": []}

        hits = await self.vultr.search_collection(query, top_n=max(top_k * 2, 8))
        if not hits:
            return {"source": "vultr_vector_store", "query": query, "stage": stage.value, "results": []}

        texts = [(h.get("content") or "")[:1500] for h in hits if h.get("content")]
        if not texts:
            return {"source": "vultr_vector_store", "query": query, "stage": stage.value, "results": []}

        reranked = await self.vultr.rerank(query, texts, top_n=top_k)
        rerank_source = "vultron_retriever"

        results = []
        for r in reranked:
            idx = r["index"]
            if idx < 0 or idx >= len(hits):
                continue
            hit = hits[idx]
            excerpt = (r.get("document", {}) or {}).get("text") or hit.get("content") or ""
            title = hit.get("description") or _title_from_content(excerpt)
            # Filter by document type if requested
            if document_types:
                type_labels = [dt.value for dt in document_types]
                if not any(tl.lower() in title.lower() or tl.lower() in excerpt.lower() for tl in type_labels):
                    continue
            results.append(
                {
                    "citation_id": f"vstore_{str(hit.get('id', ''))[:8]}",
                    "document_id": str(hit.get("id", "")),
                    "document_title": title.split(" (")[0] if " (" in title else title,
                    "document_type": title.split("(")[-1].rstrip(")") if " (" in title else "POLICY",
                    "excerpt": excerpt[:500],
                    "relevance_score": float(r.get("relevance_score", 0)),
                    "retrieval_stage": stage.value,
                    "source": rerank_source,
                    "retriever_model": self.settings.vultr_rerank_model,
                    "vultr_vector_store": True,
                }
            )

        return {
            "source": "vultr_vector_store+vultron_retriever",
            "query": query,
            "stage": stage.value,
            "results": results[:top_k],
            "candidate_count": len(hits),
            "rerank_called": True,
            "retriever_model": self.settings.vultr_rerank_model,
            "vultr_live": True,
        }

    async def retrieve_for_plan_item(self, item: dict[str, Any]) -> dict[str, Any]:
        stage_name = str(item.get("stage", "PLANNING")).upper()
        try:
            stage = RetrievalStage(stage_name)
        except ValueError:
            stage = RetrievalStage.PLANNING
        types = None
        if item.get("document_types"):
            types = []
            for t in item["document_types"]:
                try:
                    types.append(DocumentType(str(t).upper()))
                except ValueError:
                    continue
        top_k = int(item.get("top_k", 5))
        result = await self.retrieve(item.get("query", ""), stage, types, top_k=top_k)
        result["rerank_called"] = result.get("source", "").find("vultron") >= 0 or bool(result.get("results"))
        return result

    async def _vector_search(
        self,
        query: str,
        stage: RetrievalStage,
        document_types: list[DocumentType] | None,
        top_k: int,
    ) -> dict[str, Any]:
        # Coarse recall: all matching docs/chunks, then VultronRetriever ranks
        stmt = (
            select(DocumentChunk, Document)
            .join(Document, DocumentChunk.document_id == Document.id)
        )
        if document_types:
            stmt = stmt.where(Document.document_type.in_([dt.value for dt in document_types]))

        rows = (await self.session.execute(stmt)).all()

        candidates: list[tuple[str, Document, DocumentChunk | None]] = []
        if rows:
            query_embedding = simple_embed(query)

            def cosine(a: list[float], b: list[float]) -> float:
                dot = sum(x * y for x, y in zip(a, b))
                na = sum(x * x for x in a) ** 0.5
                nb = sum(x * x for x in b) ** 0.5
                return dot / (na * nb) if na and nb else 0

            scored = []
            for chunk, doc in rows:
                emb = chunk.embedding
                if emb is None:
                    scored.append((0.0, chunk, doc))
                    continue
                emb_list = list(emb) if not isinstance(emb, list) else emb
                scored.append((cosine(query_embedding, emb_list), chunk, doc))
            scored.sort(key=lambda x: -x[0])
            for _, chunk, doc in scored[: max(top_k * 8, 20)]:
                candidates.append((chunk.content, doc, chunk))
        else:
            stmt = select(Document)
            if document_types:
                stmt = stmt.where(Document.document_type.in_([dt.value for dt in document_types]))
            docs = (await self.session.execute(stmt)).scalars().all()
            for d in docs:
                if d.content:
                    candidates.append((d.content[:2000], d, None))

        if not candidates:
            vultr_only = await self.vultr.search_collection(query, top_n=top_k)
            if vultr_only:
                return {
                    "source": "vultr_vector_store",
                    "query": query,
                    "stage": stage.value,
                    "results": self._vstore_citations(vultr_only, stage),
                }
            return {"source": "vultron", "query": query, "stage": stage.value, "results": []}

        # Cap document length for rerank payload
        texts = [c[0][:1500] for c in candidates]
        try:
            reranked = await self.vultr.rerank(query, texts, top_n=top_k)
            rerank_source = "vultron_retriever" if self.vultr.live else "local_rerank"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Retrieval rerank failed, using embedding order: %s", exc)
            reranked = [
                {"index": i, "relevance_score": 3.0 - i * 0.1, "document": {"text": texts[i]}}
                for i in range(min(top_k, len(texts)))
            ]
            rerank_source = "embedding_fallback"

        results = []
        for r in reranked:
            idx = r["index"]
            if idx < 0 or idx >= len(candidates):
                continue
            text, doc, chunk = candidates[idx]
            results.append(
                {
                    "citation_id": f"cite_{str(chunk.id)[:8]}" if chunk else f"cite_{str(doc.id)[:8]}",
                    "document_id": str(doc.id),
                    "document_title": doc.title,
                    "document_type": doc.document_type,
                    "excerpt": (r.get("document", {}) or {}).get("text") or text[:500],
                    "relevance_score": float(r.get("relevance_score", 0)),
                    "chunk_index": chunk.chunk_index if chunk else 0,
                    "retrieval_stage": stage.value,
                    "source": rerank_source,
                    "retriever_model": self.settings.vultr_rerank_model,
                }
            )

        vultr_hits = await self.vultr.search_collection(query, top_n=top_k)
        if vultr_hits:
            results = self._vstore_citations(vultr_hits, stage) + results

        return {
            "source": "vultron_retriever+vstore" if vultr_hits else rerank_source,
            "query": query,
            "stage": stage.value,
            "results": results[:top_k * 2],
            "candidate_count": len(candidates),
            "rerank_called": True,
            "retriever_model": self.settings.vultr_rerank_model,
            "vultr_live": self.vultr.live,
        }

    def _vstore_citations(
        self, hits: list[dict[str, Any]], stage: RetrievalStage
    ) -> list[dict[str, Any]]:
        out = []
        for hit in hits:
            out.append(
                {
                    "citation_id": f"vstore_{str(hit.get('id', ''))[:8]}",
                    "document_id": str(hit.get("id", "")),
                    "document_title": hit.get("description") or "Enterprise Document",
                    "document_type": "POLICY",
                    "excerpt": (hit.get("content") or "")[:500],
                    "relevance_score": 5.0,
                    "retrieval_stage": stage.value,
                    "source": "vultr_vector_store",
                    "retriever_model": self.settings.vultr_rerank_model,
                }
            )
        return out

    async def _postgres_purchase_history(self, query: str, stage: RetrievalStage) -> dict[str, Any]:
        stmt = select(PurchaseHistory).order_by(PurchaseHistory.purchase_date.desc()).limit(20)
        rows = (await self.session.execute(stmt)).scalars().all()
        qterms = set(query.lower().split())
        supplier_ids = {r.supplier_id for r in rows}
        suppliers = {}
        if supplier_ids:
            sup_rows = (await self.session.execute(select(Supplier).where(Supplier.id.in_(supplier_ids)))).scalars().all()
            suppliers = {s.id: s.name for s in sup_rows}

        results = []
        for row in rows:
            desc = (row.description or "").lower()
            sup_name = (suppliers.get(row.supplier_id) or "").lower()
            if qterms and not any(t in desc or t in sup_name for t in qterms if len(t) > 3):
                continue
            results.append(
                {
                    "citation_id": f"ph_{str(row.id)[:8]}",
                    "document_id": str(row.id),
                    "document_title": f"PO {row.po_number}",
                    "document_type": "PURCHASE_HISTORY",
                    "excerpt": (
                        f"{row.description}: {row.quantity} units @ ${float(row.unit_price_usd):.2f} "
                        f"from {suppliers.get(row.supplier_id, 'Unknown')} on {row.purchase_date.date()}"
                    ),
                    "relevance_score": 4.5,
                    "retrieval_stage": stage.value,
                    "source": "postgres",
                    "data": {
                        "po_number": row.po_number,
                        "quantity": row.quantity,
                        "unit_price_usd": float(row.unit_price_usd),
                        "supplier_name": suppliers.get(row.supplier_id),
                    },
                }
            )
        return {"source": "postgres", "query": query, "stage": stage.value, "results": results[:10]}

    async def _postgres_invoices(self, query: str, stage: RetrievalStage) -> dict[str, Any]:
        stmt = select(Invoice).order_by(Invoice.invoice_date.desc()).limit(10)
        rows = (await self.session.execute(stmt)).scalars().all()
        results = []
        for row in rows:
            results.append(
                {
                    "citation_id": f"inv_{str(row.id)[:8]}",
                    "document_id": str(row.id),
                    "document_title": f"Invoice {row.invoice_number}",
                    "document_type": "INVOICE",
                    "excerpt": (
                        f"Invoice {row.invoice_number}: total ${float(row.total_usd):.2f} "
                        f"(subtotal ${float(row.subtotal_usd):.2f}, shipping ${float(row.shipping_usd):.2f})"
                    ),
                    "relevance_score": 4.2,
                    "retrieval_stage": stage.value,
                    "source": "postgres",
                }
            )
        return {"source": "postgres", "query": query, "stage": stage.value, "results": results}

    async def _postgres_suppliers(self, query: str, stage: RetrievalStage) -> dict[str, Any]:
        stmt = select(Supplier).where(Supplier.is_active.is_(True))
        rows = (await self.session.execute(stmt)).scalars().all()
        results = []
        for row in rows:
            profile = row.profile or {}
            results.append(
                {
                    "citation_id": f"sup_{str(row.id)[:8]}",
                    "document_id": str(row.id),
                    "document_title": f"Supplier Profile: {row.name}",
                    "document_type": "SUPPLIER_PROFILE",
                    "excerpt": (
                        f"{row.name} ({row.tier}): reliability {row.reliability_score:.0%}, "
                        f"risk {row.risk_score:.0%}. {profile.get('summary', '')}"
                    ),
                    "relevance_score": 4.0,
                    "retrieval_stage": stage.value,
                    "source": "postgres",
                    "data": {
                        "supplier_id": str(row.id),
                        "name": row.name,
                        "tier": row.tier,
                        "risk_score": row.risk_score,
                    },
                }
            )
        return {"source": "postgres", "query": query, "stage": stage.value, "results": results}
