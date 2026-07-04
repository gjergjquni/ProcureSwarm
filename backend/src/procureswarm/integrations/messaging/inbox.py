"""Redis-backed supplier message inbox — email-like threads visible in demo UI."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from procureswarm.config import Settings, get_settings
from procureswarm.integrations.redis.client import get_redis


def _inbox_key(workflow_id: str, supplier_id: str) -> str:
    return f"inbox:{workflow_id}:{supplier_id}"


def _workflow_inbox_key(workflow_id: str) -> str:
    return f"inbox:{workflow_id}:all"


class MessageInbox:
    """Persistent agent message threads (outbound/inbound) for any integration channel."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._local: dict[str, list[dict[str, Any]]] = {}

    async def append(
        self,
        workflow_id: str,
        supplier_id: str,
        entry: dict[str, Any],
    ) -> dict[str, Any]:
        record = {
            **entry,
            "stored_at": datetime.now(timezone.utc).isoformat(),
        }
        client = await get_redis(self.settings)
        payload = json.dumps(record)
        if client:
            await client.rpush(_inbox_key(workflow_id, supplier_id), payload)
            await client.rpush(_workflow_inbox_key(workflow_id), payload)
            await client.expire(_inbox_key(workflow_id, supplier_id), 86400 * 7)
            return record
        key = f"{workflow_id}:{supplier_id}"
        self._local.setdefault(key, []).append(record)
        return record

    async def get_thread(
        self, workflow_id: str, supplier_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        client = await get_redis(self.settings)
        if client:
            raw = await client.lrange(_inbox_key(workflow_id, supplier_id), -limit, -1)
            return [json.loads(r) for r in raw]
        return self._local.get(f"{workflow_id}:{supplier_id}", [])

    async def get_all_threads(self, workflow_id: str) -> list[dict[str, Any]]:
        client = await get_redis(self.settings)
        if client:
            raw = await client.lrange(_workflow_inbox_key(workflow_id), 0, -1)
            return [json.loads(r) for r in raw]
        return [m for k, msgs in self._local.items() if k.startswith(workflow_id) for m in msgs]
