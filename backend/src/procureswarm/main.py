from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from procureswarm.api.routes import integrations, procurement, reference, workflow
from procureswarm.config import get_settings
from procureswarm.db.seed import seed_all, sync_webhook_integrations
from procureswarm.db.session import AsyncSessionLocal, init_db
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.integrations.redis.client import close_redis, get_redis
from procureswarm.integrations.redis.blackboard import NegotiationBlackboard
from procureswarm.integrations.vultr.auth import resolve_inference_api_key, vultr_connectivity_report
from procureswarm.integrations.vultr.client import VultrInferenceClient
from procureswarm.integrations.vultr.vector_sync import sync_documents_to_vultr


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await init_db()
    await get_redis(settings)

    # Resolve Vultr Serverless Inference key (account key != inference key)
    vultr_sync_result: dict = {"skipped": True}
    try:
        inference_key = await resolve_inference_api_key(settings)
        app.state.vultr_inference_key = inference_key
    except RuntimeError as exc:
        app.state.vultr_inference_key = None
        import logging

        logging.getLogger(__name__).warning("Vultr inference key not resolved: %s", exc)

    async with AsyncSessionLocal() as session:
        from sqlalchemy import select
        from procureswarm.db.models import Tenant

        existing = (await session.execute(select(Tenant).limit(1))).scalar_one_or_none()
        if not existing:
            await seed_all(session)
        else:
            await sync_webhook_integrations(session)

        if app.state.vultr_inference_key:
            vultr_sync_result = await sync_documents_to_vultr(session, settings)
            app.state.vultr_sync = vultr_sync_result

        await session.commit()
    yield
    await close_redis()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="ProcureSwarm API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(procurement.router, prefix="/v1")
    app.include_router(workflow.router, prefix="/v1")
    app.include_router(reference.router, prefix="/v1")
    app.include_router(integrations.router, prefix="/v1")

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "service": "procureswarm",
            "demo_mode": settings.demo_mode,
            "live_llm": settings.use_live_llm,
            "provider": "vultr" if settings.use_live_llm else "offline",
            "n8n_suppliers": {
                "dell": bool(settings.n8n_webhook_dell.strip()),
                "lenovo": bool(settings.n8n_webhook_lenovo.strip()),
                "hp": bool(settings.n8n_webhook_hp.strip()),
                "apple": bool(settings.n8n_webhook_apple.strip()),
            },
            "models": {
                "reasoning": settings.vultr_reasoning_model,
                "chat": settings.vultr_chat_model,
                "negotiation": settings.vultr_negotiation_model,
                "retriever": settings.vultr_rerank_model,
            },
        }

    @app.get("/health/diagnostics")
    async def health_diagnostics():
        """Judge-friendly connectivity check — hits real APIs when configured."""
        checks: dict = {
            "database": {"ok": False},
            "redis": {"ok": False},
            "vultr_inference_key": {"ok": False},
            "vultr_vector_store": {"ok": False},
            "vultr_chat": {"ok": False, "skipped": not settings.use_live_llm},
            "vultr_rerank": {"ok": False, "skipped": not settings.use_live_llm},
        }
        try:
            async with AsyncSessionLocal() as session:
                from sqlalchemy import select
                from procureswarm.db.models import Tenant

                tenant = (await session.execute(select(Tenant).limit(1))).scalar_one_or_none()
                checks["database"] = {"ok": tenant is not None, "seeded": tenant is not None}
        except Exception as exc:
            checks["database"] = {"ok": False, "error": str(exc)}

        try:
            board = NegotiationBlackboard(settings)
            checks["redis"] = {"ok": await board.ping(), "url": settings.redis_url}
        except Exception as exc:
            checks["redis"] = {"ok": False, "error": str(exc)}

        if settings.use_live_llm:
            try:
                vultr_report = await vultr_connectivity_report(settings)
                checks["vultr_inference_key"] = {
                    "ok": vultr_report.get("inference_key_resolved", False),
                }
                checks["vultr_vector_store"] = {
                    "ok": vultr_report.get("vector_store_ok", False),
                    "collection_id": vultr_report.get("collection_id"),
                    "items": vultr_report.get("collection_items", 0),
                }
                checks["vultr_rerank"] = {
                    "ok": vultr_report.get("rerank_ok", False),
                    "model": settings.vultr_rerank_model,
                    "skipped": False,
                }
            except Exception as exc:
                checks["vultr_rerank"] = {"ok": False, "error": str(exc)}

            try:
                llm = LLMClient(settings)
                reply = await llm.chat(
                    [{"role": "user", "content": "Reply with exactly: OK"}],
                    purpose="reasoning",
                    temperature=0,
                    max_tokens=16,
                )
                checks["vultr_chat"] = {
                    "ok": "OK" in (reply or "").upper(),
                    "model": settings.vultr_reasoning_model,
                    "sample": (reply or "")[:80],
                    "skipped": False,
                }
            except Exception as exc:
                checks["vultr_chat"] = {"ok": False, "error": str(exc)}

        all_ok = all(
            c.get("ok") or c.get("skipped")
            for c in checks.values()
        )
        return {"status": "ok" if all_ok else "degraded", "checks": checks}

    return app


app = create_app()
