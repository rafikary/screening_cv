from collections.abc import AsyncIterator
from functools import lru_cache

from fastapi import Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.settings import Settings, get_settings
from app.core.supabase import SupabaseStorageAdapter
from app.modules.indexing.vector_store import ChromaVectorStore


@lru_cache(maxsize=1)
def _storage_adapter() -> SupabaseStorageAdapter:
    return SupabaseStorageAdapter(get_settings())


async def get_storage_adapter() -> SupabaseStorageAdapter:
    return _storage_adapter()


@lru_cache(maxsize=1)
def _vector_store_adapter() -> ChromaVectorStore:
    return ChromaVectorStore(get_settings())


async def get_vector_store_adapter() -> ChromaVectorStore:
    return _vector_store_adapter()


async def get_app_settings() -> Settings:
    return get_settings()


async def get_required_db_session() -> AsyncIterator[AsyncSession]:
    try:
        async for session in get_db_session():
            yield session
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Database is not configured"
        ) from exc


async def get_organization_id(
    x_organization_id: str | None = Header(default=None, alias="X-Organization-Id"),
) -> int:
    if not x_organization_id:
        raise HTTPException(
            status_code=400, detail="X-Organization-Id header is required"
        )
    try:
        organization_id = int(x_organization_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="X-Organization-Id must be a positive integer"
        ) from exc
    if organization_id <= 0:
        raise HTTPException(
            status_code=400, detail="X-Organization-Id must be a positive integer"
        )
    return organization_id


async def get_actor_user_id(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> int | None:
    if not x_user_id:
        return None
    try:
        user_id = int(x_user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="X-User-Id must be a positive integer"
        ) from exc
    if user_id <= 0:
        raise HTTPException(
            status_code=400, detail="X-User-Id must be a positive integer"
        )
    return user_id


async def get_required_actor_user_id(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> int:
    actor_user_id = await get_actor_user_id(x_user_id)
    if actor_user_id is None:
        raise HTTPException(status_code=400, detail="X-User-Id header is required")
    return actor_user_id
