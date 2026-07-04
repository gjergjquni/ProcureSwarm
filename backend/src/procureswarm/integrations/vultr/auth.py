"""Resolve the correct Vultr Serverless Inference API key (not the account API key)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from procureswarm.config import Settings

logger = logging.getLogger(__name__)

REDIS_INFERENCE_KEY = "procureswarm:inference_api_key"


async def _validate_inference_key(base_url: str, api_key: str) -> bool:
    if not api_key:
        return False
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            return resp.status_code == 200
    except Exception:  # noqa: BLE001
        return False


async def _fetch_inference_key_from_account(account_api_key: str) -> str | None:
    """Fetch Serverless Inference key via Vultr account API (v2/inference)."""
    if not account_api_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                "https://api.vultr.com/v2/inference",
                headers={"Authorization": f"Bearer {account_api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
            subs = data.get("subscriptions") or data.get("inferences") or []
            for sub in subs:
                key = sub.get("api_key")
                if key and sub.get("status", "active") == "active":
                    return str(key)
            if subs:
                key = subs[0].get("api_key")
                return str(key) if key else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not fetch inference key from Vultr account API: %s", exc)
    return None


async def _store_inference_key(settings: Settings, api_key: str) -> None:
    try:
        from procureswarm.integrations.redis.client import get_redis

        client = await get_redis(settings)
        if client and api_key:
            await client.set(REDIS_INFERENCE_KEY, api_key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not cache inference API key in Redis: %s", exc)


async def get_cached_inference_key(settings: Settings) -> str | None:
    try:
        from procureswarm.integrations.redis.client import get_redis

        client = await get_redis(settings)
        if client:
            cached = await client.get(REDIS_INFERENCE_KEY)
            if cached:
                return cached
    except Exception:  # noqa: BLE001
        pass
    return None


async def resolve_inference_api_key(settings: Settings) -> str:
    """
    Return a working Serverless Inference API key.
    Account API keys (VULTR_API_KEY) cannot call api.vultrinference.com.
    """
    base = settings.vultr_inference_base_url

    cached = await get_cached_inference_key(settings)
    if cached and await _validate_inference_key(base, cached):
        return cached

    candidates: list[str] = []
    if settings.vultr_inference_api_key:
        candidates.append(settings.vultr_inference_api_key.strip())

    fetched = await _fetch_inference_key_from_account(settings.vultr_api_key)
    if fetched and fetched not in candidates:
        candidates.append(fetched)

    for key in candidates:
        if await _validate_inference_key(base, key):
            await _store_inference_key(settings, key)
            logger.info("Vultr Serverless Inference API key resolved and validated")
            return key

    raise RuntimeError(
        "No valid Vultr Serverless Inference API key. "
        "Set VULTR_INFERENCE_API_KEY or VULTR_API_KEY (account key to auto-fetch inference key)."
    )


async def _probe_vector_store(settings: Settings, api_key: str) -> dict[str, Any]:
    """Check vector store by listing collections and running a probe search."""
    from procureswarm.integrations.vultr.client import VultrInferenceClient

    vultr = VultrInferenceClient(settings, api_key=api_key)
    collection_id = settings.vultr_vector_collection_id or await vultr._collection_id_from_redis()
    if not collection_id:
        for coll in await vultr.list_collections():
            if coll.get("name") == settings.vultr_vector_collection_name:
                collection_id = coll.get("id")
                break

    probe_hits = await vultr.search_collection("procurement approval policy", top_n=1)
    return {
        "collection_id": collection_id,
        "collection_items": len(probe_hits) if probe_hits else 0,
        "vector_store_ok": bool(collection_id and probe_hits),
        "probe_hit": bool(probe_hits),
    }


async def vultr_connectivity_report(settings: Settings) -> dict[str, Any]:
    """Judge-friendly report of Vultr retrieval stack."""
    report: dict[str, Any] = {
        "inference_key_resolved": False,
        "models_ok": False,
        "rerank_ok": False,
        "vector_store_ok": False,
        "collection_id": None,
        "collection_items": 0,
    }
    try:
        key = await resolve_inference_api_key(settings)
        report["inference_key_resolved"] = True
        base = settings.vultr_inference_base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=30.0) as client:
            models = await client.get(f"{base}/models", headers=headers)
            report["models_ok"] = models.status_code == 200

            rerank = await client.post(
                f"{base}/rerank",
                headers=headers,
                json={
                    "model": settings.vultr_rerank_model,
                    "query": "procurement policy warranty",
                    "documents": ["warranty 3 years", "approval matrix tier 1"],
                    "top_n": 1,
                },
            )
            report["rerank_ok"] = rerank.status_code == 200

            probe = await _probe_vector_store(settings, key)
            report["collection_id"] = probe.get("collection_id")
            report["collection_items"] = probe.get("collection_items", 0)
            report["vector_store_ok"] = probe.get("vector_store_ok", False)
    except Exception as exc:  # noqa: BLE001
        report["error"] = str(exc)
    return report
