from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.candidate import CandidateDocument, DocumentProcessingJob

ACTIVE_JOB_STATUSES = ("queued", "processing")


async def get_active_job(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    *,
    lock: bool = False,
) -> DocumentProcessingJob | None:
    statement = select(DocumentProcessingJob).where(
        DocumentProcessingJob.organization_id == organization_id,
        DocumentProcessingJob.document_id == document_id,
        DocumentProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
    )
    if lock:
        statement = statement.with_for_update()
    return await session.scalar(statement.order_by(DocumentProcessingJob.generation.desc()))


async def get_latest_job(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
) -> DocumentProcessingJob | None:
    return await session.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.organization_id == organization_id,
            DocumentProcessingJob.document_id == document_id,
        )
        .order_by(DocumentProcessingJob.generation.desc())
        .limit(1)
    )


async def enqueue_document_job(
    session: AsyncSession,
    document: CandidateDocument,
    actor_user_id: int | None,
    *,
    max_attempts: int,
    now: datetime | None = None,
) -> tuple[DocumentProcessingJob, bool]:
    existing = await get_active_job(
        session,
        document.organization_id,
        document.id,
        lock=True,
    )
    if existing is not None:
        return existing, False

    queued_at = now or datetime.now(UTC)
    document.processing_generation += 1
    document.processing_status = "queued"
    document.failure_code = None
    document.failure_message = None
    job = DocumentProcessingJob(
        organization_id=document.organization_id,
        document_id=document.id,
        generation=document.processing_generation,
        status="queued",
        progress=0,
        attempt_count=0,
        max_attempts=max_attempts,
        available_at=queued_at,
        created_by=actor_user_id,
    )
    session.add(job)
    await session.flush()
    return job, True


async def recover_expired_jobs(
    session: AsyncSession,
    *,
    retry_base_seconds: int,
    batch_size: int = 25,
    now: datetime | None = None,
) -> int:
    current_time = now or datetime.now(UTC)
    jobs = list(
        await session.scalars(
            select(DocumentProcessingJob)
            .where(
                DocumentProcessingJob.status == "processing",
                DocumentProcessingJob.lease_expires_at.is_not(None),
                DocumentProcessingJob.lease_expires_at < current_time,
            )
            .options(selectinload(DocumentProcessingJob.document))
            .order_by(DocumentProcessingJob.lease_expires_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    )
    for job in jobs:
        job.locked_by = None
        job.locked_at = None
        job.lease_expires_at = None
        job.failure_code = "worker_lease_expired"
        job.failure_message = "The processing worker lease expired"
        if job.attempt_count >= job.max_attempts:
            job.status = "failed"
            job.completed_at = current_time
            job.document.processing_status = "failed"
            job.document.failure_code = job.failure_code
            job.document.failure_message = job.failure_message
        else:
            delay = min(retry_base_seconds * (2 ** max(job.attempt_count - 1, 0)), 3600)
            job.status = "queued"
            job.available_at = current_time + timedelta(seconds=delay)
            job.document.processing_status = "queued"
    return len(jobs)


async def claim_next_job(
    session: AsyncSession,
    worker_id: str,
    *,
    lease_seconds: int,
    now: datetime | None = None,
) -> DocumentProcessingJob | None:
    current_time = now or datetime.now(UTC)
    job = await session.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.status == "queued",
            DocumentProcessingJob.available_at <= current_time,
            DocumentProcessingJob.attempt_count < DocumentProcessingJob.max_attempts,
        )
        .options(selectinload(DocumentProcessingJob.document))
        .order_by(DocumentProcessingJob.available_at.asc(), DocumentProcessingJob.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None

    job.status = "processing"
    job.attempt_count += 1
    job.locked_by = worker_id[:160]
    job.locked_at = current_time
    job.lease_expires_at = current_time + timedelta(seconds=lease_seconds)
    job.started_at = job.started_at or current_time
    job.failure_code = None
    job.failure_message = None
    job.document.processing_status = "processing"
    job.document.failure_code = None
    job.document.failure_message = None
    await session.flush()
    return job


async def update_job_progress(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    progress: int,
) -> DocumentProcessingJob:
    if progress < 0 or progress > 99:
        raise ValueError("In-progress job progress must be between 0 and 99")
    job = await _get_processing_job(session, organization_id, job_id)
    job.progress = progress
    await session.flush()
    return job


async def update_job_stage(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    worker_id: str,
    generation: int,
    stage: str,
    progress: int,
    lease_seconds: int,
    now: datetime | None = None,
) -> DocumentProcessingJob:
    allowed_stages = {
        "downloading",
        "parsing",
        "normalizing",
        "extracting",
        "chunking",
        "embedding",
        "indexing",
    }
    if stage not in allowed_stages:
        raise ValueError(f"Unsupported document processing stage: {stage}")
    if progress < 1 or progress > 99:
        raise ValueError("Stage progress must be between 1 and 99")
    current_time = now or datetime.now(UTC)
    job = await _get_owned_processing_job(
        session,
        organization_id,
        job_id,
        worker_id=worker_id,
        generation=generation,
    )
    job.progress = progress
    job.lease_expires_at = current_time + timedelta(seconds=lease_seconds)
    job.document.processing_status = stage
    await session.flush()
    return job


async def renew_job_lease(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    worker_id: str,
    generation: int,
    lease_seconds: int,
    now: datetime | None = None,
) -> None:
    current_time = now or datetime.now(UTC)
    job = await _get_owned_processing_job(
        session,
        organization_id,
        job_id,
        worker_id=worker_id,
        generation=generation,
    )
    job.lease_expires_at = current_time + timedelta(seconds=lease_seconds)
    await session.flush()


async def complete_job(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    now: datetime | None = None,
) -> DocumentProcessingJob:
    current_time = now or datetime.now(UTC)
    job = await _get_processing_job(session, organization_id, job_id)
    job.status = "completed"
    job.progress = 100
    job.completed_at = current_time
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None
    job.failure_code = None
    job.failure_message = None
    job.document.processing_status = "ready"
    job.document.failure_code = None
    job.document.failure_message = None
    await session.flush()
    return job


async def mark_job_manual_review(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    now: datetime | None = None,
) -> DocumentProcessingJob:
    current_time = now or datetime.now(UTC)
    job = await _get_processing_job(session, organization_id, job_id)
    job.status = "manual_review"
    job.progress = 100
    job.completed_at = current_time
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None
    job.failure_code = None
    job.failure_message = None
    job.document.processing_status = "manual_review"
    job.document.failure_code = None
    job.document.failure_message = None
    await session.flush()
    return job


async def fail_job(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    failure_code: str,
    safe_failure_message: str,
    retryable: bool,
    retry_base_seconds: int,
    now: datetime | None = None,
) -> DocumentProcessingJob:
    current_time = now or datetime.now(UTC)
    job = await _get_processing_job(session, organization_id, job_id)
    job.failure_code = failure_code[:120]
    job.failure_message = safe_failure_message[:500]
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None
    if retryable and job.attempt_count < job.max_attempts:
        delay = min(retry_base_seconds * (2 ** max(job.attempt_count - 1, 0)), 3600)
        job.status = "queued"
        job.available_at = current_time + timedelta(seconds=delay)
        job.document.processing_status = "queued"
    else:
        job.status = "failed"
        job.completed_at = current_time
        job.document.processing_status = "failed"
    job.document.failure_code = job.failure_code
    job.document.failure_message = job.failure_message
    await session.flush()
    return job


async def _get_processing_job(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
) -> DocumentProcessingJob:
    job = await session.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.id == job_id,
            DocumentProcessingJob.organization_id == organization_id,
            DocumentProcessingJob.status == "processing",
        )
        .options(selectinload(DocumentProcessingJob.document))
        .with_for_update()
    )
    if job is None:
        raise LookupError("Active processing job not found")
    return job


async def _get_owned_processing_job(
    session: AsyncSession,
    organization_id: int,
    job_id: int,
    *,
    worker_id: str,
    generation: int,
) -> DocumentProcessingJob:
    job = await session.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.id == job_id,
            DocumentProcessingJob.organization_id == organization_id,
            DocumentProcessingJob.generation == generation,
            DocumentProcessingJob.status == "processing",
            DocumentProcessingJob.locked_by == worker_id[:160],
        )
        .options(selectinload(DocumentProcessingJob.document))
        .with_for_update()
    )
    if (
        job is None
        or job.document.processing_generation != generation
        or job.document.deleted_at is not None
    ):
        raise LookupError("Owned processing job not found")
    return job
