"""Vultr Serverless Inference: chat helpers + VultronRetriever rerank (retrieval only)."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

import httpx

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import extract_message_text

logger = logging.getLogger(__name__)


class VultrInferenceClient:
    """Low-level Vultr client. VultronRetriever is used ONLY for document ranking."""

    def __init__(self, settings: Settings, api_key: str | None = None) -> None:
        self.settings = settings
        self.base_url = settings.vultr_inference_base_url.rstrip("/")
        self._api_key = (api_key or settings.vultr_inference_api_key or "").strip()

    async def ensure_api_key(self) -> str:
        """Resolve and cache a working Serverless Inference key."""
        if self._api_key:
            from procureswarm.integrations.vultr.auth import _validate_inference_key

            if await _validate_inference_key(self.base_url, self._api_key):
                return self._api_key
        from procureswarm.integrations.vultr.auth import resolve_inference_api_key

        self._api_key = await resolve_inference_api_key(self.settings)
        return self._api_key

    @property
    def api_key(self) -> str:
        return self._api_key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    @property
    def live(self) -> bool:
        if self.settings.demo_mode:
            return False
        return bool(
            self._api_key or self.settings.vultr_inference_api_key or self.settings.vultr_api_key
        )

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 2048,
        tools: list[dict[str, Any]] | None = None,
    ) -> str:
        if not self.live:
            return "Demo mode — enable VULTR_INFERENCE_API_KEY and set DEMO_MODE=false."

        payload: dict[str, Any] = {
            "model": model or self.settings.vultr_chat_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            message = data["choices"][0]["message"]
            return extract_message_text(message)

    async def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int = 5,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rank documents with VultronRetriever (/v1/rerank). Not a reasoning model."""
        if not documents:
            return []

        if not self.live:
            return self._demo_rerank(query, documents, top_n)

        await self.ensure_api_key()
        payload = {
            "model": model or self.settings.vultr_rerank_model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }

        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(
                    f"{self.base_url}/rerank",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:200] if exc.response is not None else str(exc)
            logger.warning(
                "VultronRetriever rerank failed (%s) — using local keyword fallback: %s",
                exc.response.status_code if exc.response else "?",
                detail,
            )
            return self._demo_rerank(query, documents, top_n)
        except Exception as exc:  # noqa: BLE001
            logger.warning("VultronRetriever rerank error — using local fallback: %s", exc)
            return self._demo_rerank(query, documents, top_n)

        normalized = []
        for r in results:
            doc = r.get("document") or {}
            text = doc.get("text") if isinstance(doc, dict) else str(doc)
            if text is None and isinstance(doc, dict):
                text = documents[r["index"]] if r.get("index", -1) < len(documents) else ""
            normalized.append(
                {
                    "index": r["index"],
                    "relevance_score": float(r.get("relevance_score", 0)),
                    "document": {"text": text or documents[r["index"]]},
                }
            )
        return normalized

    async def rerank_images(
        self,
        query: str,
        image_data_uris: list[str],
        top_n: int = 5,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rank page images with VultronRetriever (visual retrieval, no OCR)."""
        if not image_data_uris:
            return []
        if not self.live:
            return [{"index": i, "relevance_score": 3.0 - i * 0.1, "document": {"text": f"page_{i}"}} for i in range(min(top_n, len(image_data_uris)))]

        docs = [
            {"content": [{"type": "image_url", "image_url": {"url": uri}}]}
            for uri in image_data_uris
        ]
        payload = {
            "model": model or self.settings.vultr_rerank_model,
            "query": query,
            "documents": docs,
            "top_n": min(top_n, len(docs)),
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.base_url}/rerank",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            return resp.json().get("results", [])

    def _demo_rerank(self, query: str, documents: list[str], top_n: int) -> list[dict[str, Any]]:
        query_terms = set(re.findall(r"\w+", query.lower()))
        scored: list[tuple[int, float]] = []
        for i, doc in enumerate(documents):
            doc_terms = set(re.findall(r"\w+", doc.lower()))
            overlap = len(query_terms & doc_terms)
            score = overlap / max(len(query_terms), 1) * 4.5 + 1.0
            scored.append((i, score))
        scored.sort(key=lambda x: -x[1])
        return [
            {"index": idx, "relevance_score": score, "document": {"text": documents[idx]}}
            for idx, score in scored[:top_n]
        ]

    async def create_collection(self, name: str) -> str | None:
        if not self.live:
            return None
        await self.ensure_api_key()
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self.base_url}/vector_store",
                headers=self._headers(),
                json={"name": name},
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("id") or data.get("collection", {}).get("id")

    async def add_collection_item(
        self, collection_id: str, content: str, description: str = ""
    ) -> None:
        if not self.live or not collection_id:
            return
        await self.ensure_api_key()
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{self.base_url}/vector_store/{collection_id}/items",
                headers=self._headers(),
                json={"content": content[:8000], "description": description[:500]},
            )
            resp.raise_for_status()

    async def search_collection(self, query: str, top_n: int = 5) -> list[dict[str, Any]]:
        collection_id = self.settings.vultr_vector_collection_id
        if not collection_id:
            collection_id = await self._collection_id_from_redis()
        if not self.live or not collection_id:
            return []
        await self.ensure_api_key()
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"{self.base_url}/vector_store/{collection_id}/search",
                    headers=self._headers(),
                    json={"input": query, "top_n": top_n},
                )
                resp.raise_for_status()
                return resp.json().get("results", [])[:top_n]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Vultr vector store search failed: %s", exc)
            return []

    async def list_collections(self) -> list[dict[str, Any]]:
        if not self.live:
            return []
        await self.ensure_api_key()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{self.base_url}/vector_store",
                headers=self._headers(),
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else data.get("collections", [])

    async def _collection_id_from_redis(self) -> str | None:
        try:
            from procureswarm.integrations.redis.client import get_redis

            client = await get_redis(self.settings)
            if client:
                cid = await client.get("procureswarm:vultr_collection_id")
                return cid or None
        except Exception:  # noqa: BLE001
            pass
        return None

    async def store_collection_id(self, collection_id: str) -> None:
        try:
            from procureswarm.integrations.redis.client import get_redis

            client = await get_redis(self.settings)
            if client and collection_id:
                await client.set("procureswarm:vultr_collection_id", collection_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not store collection id in Redis: %s", exc)


def simple_embed(text: str, dim: int = 384) -> list[float]:
    """Deterministic local embedding for coarse candidate recall before VultronRetriever."""
    vec = [0.0] * dim
    tokens = re.findall(r"\w+", text.lower())
    for token in tokens:
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        for i in range(dim):
            vec[i % dim] += ((h >> (i % 32)) & 1) * 2 - 1
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]
