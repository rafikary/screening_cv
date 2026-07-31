from typing import Literal

from pydantic import BaseModel

HealthStatus = Literal["ok", "not_configured", "error", "degraded"]


class ComponentHealth(BaseModel):
    status: HealthStatus
    configured: bool


class HealthResponse(BaseModel):
    status: HealthStatus
    service: str
    database: ComponentHealth | None = None
    storage: ComponentHealth | None = None
