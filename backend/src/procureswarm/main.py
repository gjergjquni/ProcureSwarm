from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from procureswarm.api.routes import procurement, reference, workflow
from procureswarm.config import get_settings
from procureswarm.db.seed import seed_all
from procureswarm.db.session import AsyncSessionLocal, init_db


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
        return {"status": "ok", "service": "procureswarm", "demo_mode": settings.demo_mode}

    return app


app = create_app()
