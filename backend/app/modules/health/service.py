from app.core.database import check_database_health
from app.core.supabase import SupabaseStorageAdapter
from app.modules.health.schemas import ComponentHealth, HealthStatus


def aggregate_status(*statuses: HealthStatus) -> HealthStatus:
    if "error" in statuses:
        return "error"
    if any(status == "not_configured" for status in statuses):
        return "degraded"
    return "ok"


async def get_database_health() -> dict[str, object]:
    return await check_database_health()


async def get_storage_health(storage: SupabaseStorageAdapter) -> dict[str, object]:
    return await storage.health()


async def get_system_health(service_name: str, storage: SupabaseStorageAdapter) -> dict[str, object]:
    database = await get_database_health()
    storage_health = await get_storage_health(storage)
    status = aggregate_status(
        ComponentHealth.model_validate(database).status,
        ComponentHealth.model_validate(storage_health).status,
    )
    return {
        "status": status,
        "service": service_name,
        "database": database,
        "storage": storage_health,
    }
