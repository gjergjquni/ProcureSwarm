"""Redis-backed negotiation blackboard — shared intelligence bus for buyer/supplier agents."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import redis.asyncio as aioredis

from procureswarm.config import Settings, get_settings
from procureswarm.integrations.redis.client import get_redis

logger = logging.getLogger(__name__)


def _board_key(workflow_id: str) -> str:
    return f"neg:board:{workflow_id}"


def _channel(workflow_id: str) -> str:
    return f"neg:channel:{workflow_id}"


def _meta_key(workflow_id: str) -> str:
    return f"neg:meta:{workflow_id}"


class NegotiationBlackboard:
    """
    Enterprise negotiation intelligence bus:
    - List of bid posts (Redis LIST)
    - Pub/sub for live agent coordination
    - Hash metadata (round, status)
    Falls back to in-process store only if Redis is down.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._fallback: dict[str, list[dict[str, Any]]] = {}

    async def _client(self) -> aioredis.Redis | None:
        return await get_redis(self.settings)

    async def post_bid(self, workflow_id: str, post: dict[str, Any]) -> dict[str, Any]:
        entry = {
            **post,
            "board_id": post.get("board_id") or f"bid_{uuid.uuid4().hex[:8]}",
            "posted_at": datetime.now(timezone.utc).isoformat(),
            "source": "redis" if await self._client() else "local",
        }
        client = await self._client()
        if client:
            key = _board_key(workflow_id)
            payload = json.dumps(entry)
            await client.rpush(key, payload)
            await client.expire(key, 86400 * 7)
            await client.publish(_channel(workflow_id), payload)
            await client.hset(
                _meta_key(workflow_id),
                mapping={
                    "last_post_at": entry["posted_at"],
                    "post_count": await client.llen(key),
                },
            )
            logger.debug(
                "Blackboard post workflow=%s supplier=%s",
                workflow_id,
                post.get("supplier_name"),
            )
            return entry

        self._fallback.setdefault(workflow_id, []).append(entry)
        return entry

    async def get_posts(self, workflow_id: str, limit: int = 100) -> list[dict[str, Any]]:
        client = await self._client()
        if client:
            raw = await client.lrange(_board_key(workflow_id), -limit, -1)
            return [json.loads(p) for p in raw]
        return list(self._fallback.get(workflow_id, []))

    async def best_competitor(
        self, workflow_id: str, exclude_supplier_id: str
    ) -> dict[str, Any] | None:
        posts = await self.get_posts(workflow_id)
        best = None
        for post in posts:
            if post.get("supplier_id") == exclude_supplier_id:
                continue
            price = post.get("unit_price_usd")
            if price is None:
                continue
            if best is None or price < best["unit_price_usd"]:
                best = post
        return best

    async def publish_event(self, workflow_id: str, event: dict[str, Any]) -> None:
        """Broadcast agent activity (messages, intents) on pub/sub."""
        client = await self._client()
        payload = json.dumps({**event, "event_at": datetime.now(timezone.utc).isoformat()})
        if client:
            await client.publish(_channel(workflow_id), payload)

    async def set_round(self, workflow_id: str, round_num: int) -> None:
        client = await self._client()
        if client:
            await client.hset(_meta_key(workflow_id), mapping={"current_round": round_num})

    async def snapshot(self, workflow_id: str) -> dict[str, Any]:
        posts = await self.get_posts(workflow_id)
        client = await self._client()
        meta: dict[str, Any] = {}
        if client:
            meta = await client.hgetall(_meta_key(workflow_id))
        return {
            "workflow_id": workflow_id,
            "board_posts": posts,
            "meta": meta,
            "backend": "redis" if client else "local",
        }

    async def ping(self) -> bool:
        client = await self._client()
        if not client:
            return False
        try:
            return bool(await client.ping())
        except Exception:  # noqa: BLE001
            return False
