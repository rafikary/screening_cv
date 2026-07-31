from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.screening import ScreeningRun

ACTIVE_RUN_STATUSES = ("queued", "processing")


async def get_active_run(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    candidate_id: int,
    *,
    lock: bool = False,
) -> ScreeningRun | None:
    statement = select(ScreeningRun).where(
        ScreeningRun.organization_id == organization_id,
        ScreeningRun.vacancy_id == vacancy_id,
        ScreeningRun.candidate_id == candidate_id,
        ScreeningRun.status.in_(ACTIVE_RUN_STATUSES),
    )
    if lock:
        statement = statement.with_for_update()
    return await session.scalar(statement.order_by(ScreeningRun.id.desc()))


async def recover_expired_runs(
    session: AsyncSession,
    *,
    retry_base_seconds: int,
    batch_size: int = 25,
    now: datetime | None = None,
) -> int:
    current_time = now or datetime.now(UTC)
    runs = list(
        await session.scalars(
            select(ScreeningRun)
            .where(
                ScreeningRun.status == "processing",
                ScreeningRun.lease_expires_at.is_not(None),
                ScreeningRun.lease_expires_at < current_time,
            )
            .order_by(ScreeningRun.lease_expires_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    )
    for run in runs:
        run.locked_by = None
        run.locked_at = None
        run.lease_expires_at = None
        run.failure_code = "screening_worker_lease_expired"
        run.failure_message = "The screening worker lease expired"
        if run.attempt_count >= run.max_attempts:
            run.status = "failed"
            run.completed_at = current_time
        else:
            delay = min(retry_base_seconds * (2 ** max(run.attempt_count - 1, 0)), 3600)
            run.status = "queued"
            run.available_at = current_time + timedelta(seconds=delay)
    return len(runs)


async def claim_next_run(
    session: AsyncSession,
    worker_id: str,
    *,
    lease_seconds: int,
    now: datetime | None = None,
) -> ScreeningRun | None:
    current_time = now or datetime.now(UTC)
    run = await session.scalar(
        select(ScreeningRun)
        .where(
            ScreeningRun.status == "queued",
            ScreeningRun.available_at <= current_time,
            ScreeningRun.attempt_count < ScreeningRun.max_attempts,
            ScreeningRun.source_deleted_at.is_(None),
        )
        .order_by(ScreeningRun.available_at.asc(), ScreeningRun.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if run is None:
        return None
    run.status = "processing"
    run.progress = 5
    run.attempt_count += 1
    run.locked_by = worker_id[:160]
    run.locked_at = current_time
    run.lease_expires_at = current_time + timedelta(seconds=lease_seconds)
    run.started_at = run.started_at or current_time
    run.failure_code = None
    run.failure_message = None
    await session.flush()
    return run


async def update_run_progress(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    *,
    worker_id: str,
    progress: int,
    lease_seconds: int,
    now: datetime | None = None,
) -> ScreeningRun:
    if progress < 1 or progress > 99:
        raise ValueError("Screening progress must be between 1 and 99")
    run = await _get_owned_processing_run(session, organization_id, run_id, worker_id)
    run.progress = progress
    run.lease_expires_at = (now or datetime.now(UTC)) + timedelta(seconds=lease_seconds)
    await session.flush()
    return run


async def fail_run(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    *,
    worker_id: str,
    failure_code: str,
    safe_failure_message: str,
    retryable: bool,
    retry_base_seconds: int,
    now: datetime | None = None,
) -> ScreeningRun:
    current_time = now or datetime.now(UTC)
    run = await _get_owned_processing_run(session, organization_id, run_id, worker_id)
    run.failure_code = failure_code[:120]
    run.failure_message = safe_failure_message[:500]
    run.locked_by = None
    run.locked_at = None
    run.lease_expires_at = None
    if retryable and run.attempt_count < run.max_attempts:
        delay = min(retry_base_seconds * (2 ** max(run.attempt_count - 1, 0)), 3600)
        run.status = "queued"
        run.progress = 0
        run.available_at = current_time + timedelta(seconds=delay)
    else:
        run.status = "failed"
        run.completed_at = current_time
    await session.flush()
    return run


async def _get_owned_processing_run(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    worker_id: str,
) -> ScreeningRun:
    run = await session.scalar(
        select(ScreeningRun)
        .where(
            ScreeningRun.id == run_id,
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.status == "processing",
            ScreeningRun.locked_by == worker_id[:160],
            ScreeningRun.source_deleted_at.is_(None),
        )
        .with_for_update()
    )
    if run is None:
        raise LookupError("Owned screening run not found")
    return run
