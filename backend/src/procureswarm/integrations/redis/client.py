"""Async Redis connection pool for negotiation blackboard and pub/sub."""

from __future__ import annotations

import logging

import redis.asyncio as aioredis

from procureswarm.config import Settings, get_settings

logger = logging.getLogger(__name__)

_redis: aioredis.Redis | None = None


async def get_redis(settings: Settings | None = None) -> aioredis.Redis | None:
    """Return shared Redis client, or None if connection fails."""
    global _redis
    settings = settings or get_settings()
    if _redis is not None:
        return _redis
    try:
        client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
        await client.ping()
        _redis = client
        logger.info("Redis connected at %s", settings.redis_url)
        return _redis
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis unavailable (%s) — negotiation blackboard degraded", exc)
        return None


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None
