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

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.vultr_inference_base_url.rstrip("/")
        self.api_key = settings.inference_api_key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @property
    def live(self) -> bool:
        return bool(self.api_key) and not self.settings.demo_mode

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

        # VultronRetriever accepts plain text strings for text docs
        payload = {
            "model": model or self.settings.vultr_rerank_model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }

        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                f"{self.base_url}/rerank",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            # Normalize shape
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
