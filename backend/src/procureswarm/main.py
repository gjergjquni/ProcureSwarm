from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from procureswarm.api.routes import procurement, reference, workflow
from procureswarm.config import get_settings
from procureswarm.db.seed import seed_all
from procureswarm.db.session import AsyncSessionLocal, init_db
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.integrations.vultr.client import VultrInferenceClient


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await init_db()
    async with AsyncSessionLocal() as session:
        from sqlalchemy import select
        from procureswarm.db.models import Tenant

        existing = (await session.execute(select(Tenant).limit(1))).scalar_one_or_none()
        if not existing:
            await seed_all(session)
            await session.commit()
    yield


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

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "service": "procureswarm",
            "demo_mode": settings.demo_mode,
            "live_llm": settings.use_live_llm,
            "provider": "vultr" if settings.use_live_llm else "offline",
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

        if settings.use_live_llm and settings.vultr_inference_api_key:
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
                }
            except Exception as exc:
                checks["vultr_chat"] = {"ok": False, "error": str(exc)}

            try:
                vultr = VultrInferenceClient(settings)
                ranked = await vultr.rerank(
                    "procurement laptop warranty policy",
                    ["warranty 3 years minimum", "shipping terms net30"],
                    top_n=1,
                )
                checks["vultr_rerank"] = {
                    "ok": bool(ranked),
                    "model": settings.vultr_rerank_model,
                    "results": len(ranked),
                }
            except Exception as exc:
                checks["vultr_rerank"] = {"ok": False, "error": str(exc)}

        all_ok = all(
            c.get("ok") or c.get("skipped")
            for c in checks.values()
        )
        return {"status": "ok" if all_ok else "degraded", "checks": checks}

    return app


app = create_app()
