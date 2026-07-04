"""Sync enterprise documents to Vultr Vector Store for semantic retrieval."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.config import Settings
from procureswarm.db.models import Document
from procureswarm.integrations.vultr.auth import resolve_inference_api_key
from procureswarm.integrations.vultr.client import VultrInferenceClient

logger = logging.getLogger(__name__)


async def get_collection_stats(
    vultr: VultrInferenceClient, settings: Settings, collection_id: str | None = None
) -> dict:
    """Return collection id and item count from Vultr Vector Store."""
    cid = collection_id or settings.vultr_vector_collection_id
    if not cid:
        cid = await vultr._collection_id_from_redis()
    if not cid:
        return {"collection_id": None, "item_count": 0}

    for coll in await vultr.list_collections():
        if coll.get("id") == cid or coll.get("name") == settings.vultr_vector_collection_name:
            probe = await vultr.search_collection("procurement policy", top_n=1)
            return {
                "collection_id": coll.get("id") or cid,
                "item_count": 1 if probe else 0,
                "probe_ok": bool(probe),
            }
    return {"collection_id": cid, "item_count": 0}


async def sync_documents_to_vultr(
    session: AsyncSession, settings: Settings, *, force: bool = False
) -> dict:
    """
    Upload all enterprise documents to Vultr Vector Store.
    Creates collection if missing; stores collection id in Redis.
    """
    if settings.demo_mode:
        return {"synced": 0, "skipped": True, "reason": "demo_mode"}

    try:
        api_key = await resolve_inference_api_key(settings)
    except RuntimeError as exc:
        logger.warning("Vultr vector sync skipped: %s", exc)
        return {"synced": 0, "skipped": True, "reason": str(exc)}

    vultr = VultrInferenceClient(settings, api_key=api_key)
    collection_id = settings.vultr_vector_collection_id

    if not collection_id:
        for coll in await vultr.list_collections():
            if coll.get("name") == settings.vultr_vector_collection_name:
                collection_id = coll.get("id")
                break

    if not collection_id:
        collection_id = await vultr.create_collection(settings.vultr_vector_collection_name)
        logger.info("Created Vultr vector collection: %s", collection_id)

    if not collection_id:
        return {"synced": 0, "skipped": True, "reason": "could not create collection"}

    await vultr.store_collection_id(collection_id)

    docs = (await session.execute(select(Document))).scalars().all()
    doc_count = sum(1 for d in docs if d.content)
    stats = await get_collection_stats(vultr, settings, collection_id)
    existing = stats.get("item_count", 0)
    probe_ok = stats.get("probe_ok", False)

    if not force and probe_ok and doc_count > 0:
        logger.info(
            "Vultr vector store already has %s items (>= %s docs) — skipping upload",
            existing,
            doc_count,
        )
        return {
            "synced": 0,
            "skipped": True,
            "reason": "already_synced",
            "collection_id": collection_id,
            "collection_name": settings.vultr_vector_collection_name,
            "existing_items": existing,
            "document_count": doc_count,
        }

    synced = 0
    errors = 0
    for doc in docs:
        if not doc.content:
            continue
        try:
            await vultr.add_collection_item(
                collection_id,
                doc.content[:8000],
                description=f"{doc.title} ({doc.document_type})",
            )
            synced += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("Failed to upload doc %s to Vultr: %s", doc.title, exc)

    logger.info(
        "Vultr vector store sync complete: %s documents uploaded to collection %s",
        synced,
        collection_id,
    )
    return {
        "synced": synced,
        "errors": errors,
        "collection_id": collection_id,
        "collection_name": settings.vultr_vector_collection_name,
        "skipped": False,
        "document_count": doc_count,
    }
