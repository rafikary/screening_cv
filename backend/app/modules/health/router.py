from fastapi import APIRouter, Depends

from app.core.dependencies import get_app_settings, get_storage_adapter
from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter
from app.modules.health.schemas import HealthResponse
from app.modules.health.service import (
    get_database_health,
    get_storage_health,
    get_system_health,
)

router = APIRouter(prefix="/api/v1/health", tags=["health"])


@router.get("", response_model=HealthResponse)
async def health(
    settings: Settings = Depends(get_app_settings),
    storage: SupabaseStorageAdapter = Depends(get_storage_adapter),
) -> dict[str, object]:
    return await get_system_health(settings.app_name, storage)


@router.get("/database", response_model=HealthResponse)
async def database_health(settings: Settings = Depends(get_app_settings)) -> dict[str, object]:
    component = await get_database_health()
    return {
        "status": component["status"],
        "service": settings.app_name,
        "database": component,
    }


@router.get("/storage", response_model=HealthResponse)
async def storage_health(
    settings: Settings = Depends(get_app_settings),
    storage: SupabaseStorageAdapter = Depends(get_storage_adapter),
) -> dict[str, object]:
    component = await get_storage_health(storage)
    return {
        "status": component["status"],
        "service": settings.app_name,
        "storage": component,
    }
