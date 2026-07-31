import logging
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.settings import Settings, get_settings

logger = logging.getLogger("cv_screening.database")


def normalize_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url.removeprefix("postgresql://")
    return url


def create_database_engine(settings: Settings) -> AsyncEngine | None:
    if not settings.database_url:
        return None

    return create_async_engine(
        normalize_database_url(settings.database_url),
        echo=False,
        pool_pre_ping=True,
        pool_recycle=settings.database_pool_recycle,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout,
        connect_args={
            "statement_cache_size": 0,
            "timeout": settings.database_connect_timeout_seconds,
        },
    )


settings = get_settings()
engine = create_database_engine(settings)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False) if engine else None


async def get_db_session() -> AsyncIterator[AsyncSession]:
    if SessionFactory is None:
        raise RuntimeError("DATABASE_URL is not configured")
    async with SessionFactory() as session:
        yield session


async def check_database_health() -> dict[str, object]:
    if engine is None:
        return {"status": "not_configured", "configured": False}

    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return {"status": "ok", "configured": True}
    except (SQLAlchemyError, OSError) as exc:
        logger.error(
            "database_health_check_failed",
            extra={"component": "database", "error_type": type(exc).__name__},
        )
        return {"status": "error", "configured": True}


async def dispose_database_engine() -> None:
    if engine is not None:
        await engine.dispose()
