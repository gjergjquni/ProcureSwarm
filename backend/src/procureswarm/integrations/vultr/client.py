import hashlib
import json
import re
from typing import Any

import httpx

from procureswarm.config import Settings


class VultrInferenceClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.vultr_inference_base_url.rstrip("/")
        self.api_key = settings.vultr_api_key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 2048,
        tools: list[dict[str, Any]] | None = None,
    ) -> str:
        if not self.settings.use_vultr:
            return self._demo_completion(messages)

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
            return message.get("content") or ""

    async def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int = 5,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        if not documents:
            return []

        if not self.settings.use_vultr:
            return self._demo_rerank(query, documents, top_n)

        payload = {
            "model": model or self.settings.vultr_rerank_model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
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

    def _demo_completion(self, messages: list[dict[str, str]]) -> str:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")

        if "JSON" in system or "json" in user.lower():
            seed = int(hashlib.md5(user.encode()).hexdigest()[:8], 16)
            return json.dumps(
                {
                    "summary": "Procurement plan for IT hardware refresh",
                    "retrieval_tasks": [
                        {"stage": "PLANNING", "query": "procurement policy IT hardware", "source": "vector"},
                        {"stage": "PLANNING", "query": "historical laptop purchases", "source": "postgres"},
                    ],
                    "negotiation_strategy": {"max_rounds": 4, "priority": ["price", "warranty", "delivery"]},
                    "seed": seed % 1000,
                }
            )
        return "Analysis complete. Proceeding with enterprise procurement workflow."


def simple_embed(text: str, dim: int = 384) -> list[float]:
    """Deterministic local embedding for demo when Vultr embeddings unavailable."""
    vec = [0.0] * dim
    tokens = re.findall(r"\w+", text.lower())
    for token in tokens:
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        for i in range(dim):
            vec[i % dim] += ((h >> (i % 32)) & 1) * 2 - 1
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]
