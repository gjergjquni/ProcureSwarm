from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.db.models import Document, Supplier
from procureswarm.db.session import get_db
from procureswarm.domain.schemas import DocumentResponse, SupplierResponse
from procureswarm.tools.registry import list_tools

router = APIRouter(tags=["reference"])


@router.get("/suppliers", response_model=list[SupplierResponse])
async def list_suppliers(db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(select(Supplier).where(Supplier.is_active.is_(True)))
    return result.scalars().all()


@router.get("/documents", response_model=list[DocumentResponse])
async def list_documents(db: Annotated[AsyncSession, Depends(get_db)]):
    result = await db.execute(select(Document).order_by(Document.title))
    return result.scalars().all()


@router.get("/tools")
async def get_agent_tools():
    return {"tools": list_tools()}
