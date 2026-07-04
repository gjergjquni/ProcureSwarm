import asyncio

import httpx
from sqlalchemy import select

from procureswarm.config import get_settings
from procureswarm.db.models import Document, DocumentChunk
from procureswarm.db.session import AsyncSessionLocal, init_db
from procureswarm.integrations.vultr.client import VultrInferenceClient


async def main() -> None:
    await init_db()
    settings = get_settings()
    client = VultrInferenceClient(settings)
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(select(DocumentChunk, Document).join(Document).limit(5))).all()
        texts = [c.content[:1500] for c, _d in rows]

    print("texts", len(texts), "live", client.live, "model", settings.vultr_rerank_model)
    try:
        r = await client.rerank("enterprise laptop procurement policy", texts, top_n=3)
        print("ok", len(r))
    except Exception as exc:
        print("FAIL", exc)
        payload = {
            "model": settings.vultr_rerank_model,
            "query": "enterprise laptop procurement policy",
            "documents": texts[:2],
            "top_n": 2,
        }
        async with httpx.AsyncClient(timeout=30.0) as h:
            resp = await h.post(
                f"{settings.vultr_inference_base_url.rstrip('/')}/rerank",
                headers={
                    "Authorization": f"Bearer {settings.inference_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            print("status", resp.status_code)
            print(resp.text[:800])


if __name__ == "__main__":
    asyncio.run(main())
