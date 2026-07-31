import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter, SupabaseStorageError
from app.models.candidate import CandidateDocument, DocumentProcessingJob
from app.models.parsing import CandidateProfile, ParsedDocument
from app.modules.candidates.service import (
    get_candidate_model,
    record_audit,
)
from app.modules.documents.queue import enqueue_document_job, get_active_job
from app.modules.documents.schemas import (
    CandidateDocumentResponse,
    CandidateDocumentStatusResponse,
    CandidateDocumentUploadResponse,
    ProcessingJobResponse,
    ReprocessResponse,
)
from app.modules.feedback.service import redact_document_feedback
from app.modules.indexing.service import document_vector_groups
from app.modules.indexing.vector_store import VectorStore, VectorStoreProcessingError
from app.modules.screening.service import redact_document_screening_evidence
from app.utils.files import ValidatedUpload

logger = logging.getLogger("cv_screening.document_ingestion")


class CandidateDocumentNotFoundError(LookupError):
    pass


class CandidateDocumentConflictError(ValueError):
    pass


class CandidateDocumentStorageError(RuntimeError):
    pass


def processing_job_response(job: DocumentProcessingJob) -> ProcessingJobResponse:
    return ProcessingJobResponse(
        id=job.id,
        document_id=job.document_id,
        generation=job.generation,
        status=job.status,
        progress=job.progress,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        available_at=job.available_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        failure_code=job.failure_code,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _latest_loaded_job(document: CandidateDocument) -> DocumentProcessingJob | None:
    return max(document.processing_jobs, key=lambda item: item.generation, default=None)


def candidate_document_response(
    document: CandidateDocument,
) -> CandidateDocumentResponse:
    latest_job = _latest_loaded_job(document)
    return CandidateDocumentResponse(
        id=document.id,
        organization_id=document.organization_id,
        candidate_id=document.candidate_id,
        file_name=document.file_name,
        mime_type=document.mime_type,
        file_size=document.file_size,
        document_version=document.document_version,
        processing_status=document.processing_status,
        processing_generation=document.processing_generation,
        failure_code=document.failure_code,
        parser_provider=document.parser_provider,
        parser_version=document.parser_version,
        ocr_used=document.ocr_used,
        parse_quality_score=document.parse_quality_score,
        upload_completed_at=document.upload_completed_at,
        created_by=document.created_by,
        created_at=document.created_at,
        updated_at=document.updated_at,
        latest_job=processing_job_response(latest_job) if latest_job else None,
    )


async def get_document_model(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    *,
    include_deleted: bool = False,
    lock: bool = False,
) -> CandidateDocument:
    statement = (
        select(CandidateDocument)
        .where(
            CandidateDocument.id == document_id,
            CandidateDocument.organization_id == organization_id,
        )
        .options(selectinload(CandidateDocument.processing_jobs))
    )
    if not include_deleted:
        statement = statement.where(CandidateDocument.deleted_at.is_(None))
    if lock:
        statement = statement.with_for_update(of=CandidateDocument)
    document = await session.scalar(statement)
    if document is None:
        raise CandidateDocumentNotFoundError("Candidate document not found")
    return document


async def upload_candidate_document(
    session: AsyncSession,
    storage: SupabaseStorageAdapter,
    settings: Settings,
    organization_id: int,
    candidate_id: int,
    actor_user_id: int | None,
    upload: ValidatedUpload,
) -> CandidateDocumentUploadResponse:
    await get_candidate_model(
        session,
        organization_id,
        candidate_id,
        lock=True,
    )
    current_time = datetime.now(UTC)
    existing = await session.scalar(
        select(CandidateDocument)
        .where(
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.candidate_id == candidate_id,
            CandidateDocument.file_hash == upload.file_hash,
            CandidateDocument.deleted_at.is_(None),
        )
        .options(selectinload(CandidateDocument.processing_jobs))
        .with_for_update()
    )

    retry_upload = False
    if existing is not None:
        stale_before = current_time - timedelta(
            seconds=settings.candidate_upload_stale_seconds
        )
        retry_upload = (
            existing.processing_status == "failed"
            and existing.failure_code == "storage_upload_failed"
        ) or (
            existing.processing_status == "uploading"
            and existing.updated_at <= stale_before
        )
        if not retry_upload:
            return CandidateDocumentUploadResponse(
                deduplicated=True,
                document=candidate_document_response(existing),
            )
        document = existing
        document.processing_status = "uploading"
        document.failure_code = None
        document.failure_message = None
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.upload_retried",
            "candidate_document",
            document.id,
            {"document_version": document.document_version},
        )
    else:
        current_version = await session.scalar(
            select(
                func.coalesce(func.max(CandidateDocument.document_version), 0)
            ).where(
                CandidateDocument.organization_id == organization_id,
                CandidateDocument.candidate_id == candidate_id,
            )
        )
        document_version = int(current_version or 0) + 1
        storage_path = (
            f"organizations/{organization_id}/candidates/{candidate_id}/documents/"
            f"v{document_version}/{uuid4()}-{upload.file_name}"
        )
        document = CandidateDocument(
            organization_id=organization_id,
            candidate_id=candidate_id,
            file_name=upload.file_name,
            mime_type=upload.mime_type,
            file_size=upload.file_size,
            file_hash=upload.file_hash,
            storage_bucket=settings.supabase_candidate_bucket,
            storage_path=storage_path,
            document_version=document_version,
            processing_status="uploading",
            processing_generation=0,
            created_by=actor_user_id,
        )
        session.add(document)
        await session.flush()
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.upload_started",
            "candidate_document",
            document.id,
            {
                "document_version": document_version,
                "mime_type": upload.mime_type,
                "file_size": upload.file_size,
            },
        )

    await session.commit()

    try:
        await storage.upload(
            document.storage_bucket,
            document.storage_path,
            upload.content,
            content_type=upload.mime_type,
            upsert=retry_upload,
        )
    except SupabaseStorageError as exc:
        document.processing_status = "failed"
        document.failure_code = "storage_upload_failed"
        document.failure_message = "The candidate document could not be stored"
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.upload_failed",
            "candidate_document",
            document.id,
            {"failure_code": document.failure_code},
        )
        await session.commit()
        raise CandidateDocumentStorageError(document.failure_message) from exc

    document.upload_completed_at = datetime.now(UTC)
    document_id = document.id
    storage_bucket = document.storage_bucket
    storage_path = document.storage_path
    try:
        await enqueue_document_job(
            session,
            document,
            actor_user_id,
            max_attempts=settings.document_job_max_attempts,
        )
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.queued",
            "candidate_document",
            document.id,
            {
                "document_version": document.document_version,
                "processing_generation": document.processing_generation,
            },
        )
        await session.commit()
    except Exception:
        await session.rollback()
        try:
            await storage.delete(storage_bucket, storage_path)
        except SupabaseStorageError as cleanup_exc:
            logger.error(
                "candidate_document_compensation_failed",
                extra={
                    "component": "candidate_document",
                    "error_type": type(cleanup_exc).__name__,
                },
            )
        await _best_effort_mark_upload_failed(
            session,
            organization_id,
            document_id,
            actor_user_id,
            "database_finalize_failed",
            "The candidate document upload could not be finalized",
        )
        raise

    refreshed = await get_document_model(session, organization_id, document_id)
    return CandidateDocumentUploadResponse(
        deduplicated=False,
        document=candidate_document_response(refreshed),
    )


async def _best_effort_mark_upload_failed(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    actor_user_id: int | None,
    failure_code: str,
    failure_message: str,
) -> None:
    try:
        document = await get_document_model(
            session,
            organization_id,
            document_id,
            lock=True,
        )
        document.processing_status = "failed"
        document.failure_code = failure_code
        document.failure_message = failure_message
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.upload_failed",
            "candidate_document",
            document.id,
            {"failure_code": failure_code},
        )
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - best-effort failure persistence must never mask the original error
        await session.rollback()
        logger.error(
            "candidate_document_failure_state_persist_failed",
            extra={"component": "candidate_document", "error_type": type(exc).__name__},
        )


async def get_candidate_document(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
) -> CandidateDocumentResponse:
    return candidate_document_response(
        await get_document_model(session, organization_id, document_id)
    )


async def get_candidate_document_status(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    document_id: int,
) -> CandidateDocumentStatusResponse:
    document = await get_document_model(session, organization_id, document_id)
    latest_job = _latest_loaded_job(document)
    return CandidateDocumentStatusResponse(
        document_id=document.id,
        candidate_id=document.candidate_id,
        status=document.processing_status,
        generation=document.processing_generation,
        progress=latest_job.progress if latest_job else 0,
        attempt_count=latest_job.attempt_count if latest_job else 0,
        max_attempts=latest_job.max_attempts
        if latest_job
        else settings.document_job_max_attempts,
        failure_code=document.failure_code
        or (latest_job.failure_code if latest_job else None),
        updated_at=document.updated_at,
    )


async def reprocess_candidate_document(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    document_id: int,
    actor_user_id: int | None,
) -> ReprocessResponse:
    document = await get_document_model(
        session,
        organization_id,
        document_id,
        lock=True,
    )
    if document.processing_status in {"uploading", "deleting", "deleted"}:
        raise CandidateDocumentConflictError(
            f"Document cannot be reprocessed while status is {document.processing_status}"
        )
    if document.upload_completed_at is None or document.failure_code in {
        "storage_upload_failed",
        "storage_delete_failed",
    }:
        raise CandidateDocumentConflictError(
            "Document is not available in private storage"
        )

    existing = await get_active_job(session, organization_id, document.id, lock=True)
    if existing is not None:
        return ReprocessResponse(
            deduplicated=True,
            job=processing_job_response(existing),
        )

    job, _ = await enqueue_document_job(
        session,
        document,
        actor_user_id,
        max_attempts=settings.document_job_max_attempts,
    )
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate_document.reprocess_requested",
        "candidate_document",
        document.id,
        {"processing_generation": document.processing_generation},
    )
    await session.commit()
    return ReprocessResponse(
        deduplicated=False,
        job=processing_job_response(job),
    )


async def delete_candidate_document(
    session: AsyncSession,
    storage: SupabaseStorageAdapter,
    vector_store: VectorStore,
    organization_id: int,
    document_id: int,
    actor_user_id: int | None,
) -> None:
    document = await get_document_model(
        session,
        organization_id,
        document_id,
        include_deleted=True,
        lock=True,
    )
    if document.deleted_at is not None:
        return

    delete_requested_at = datetime.now(UTC)
    document.processing_status = "deleting"
    for job in document.processing_jobs:
        if job.status in {"queued", "processing"}:
            job.status = "cancelled"
            job.completed_at = delete_requested_at
            job.locked_by = None
            job.locked_at = None
            job.lease_expires_at = None
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate_document.delete_requested",
        "candidate_document",
        document.id,
    )
    await session.commit()

    vector_groups = await document_vector_groups(session, organization_id, document_id)
    try:
        for collection_name, vector_ids in vector_groups.items():
            await vector_store.delete(collection_name, vector_ids)
    except VectorStoreProcessingError as exc:
        document.processing_status = "failed"
        document.failure_code = exc.code
        document.failure_message = exc.safe_message
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.delete_failed",
            "candidate_document",
            document.id,
            {"failure_code": exc.code},
        )
        await session.commit()
        raise CandidateDocumentStorageError(exc.safe_message) from exc

    parsed_documents = list(
        await session.scalars(
            select(ParsedDocument).where(
                ParsedDocument.organization_id == organization_id,
                ParsedDocument.document_id == document_id,
                ParsedDocument.raw_parse_storage_path.is_not(None),
            )
        )
    )
    try:
        await storage.delete(document.storage_bucket, document.storage_path)
        for parsed_document in parsed_documents:
            if (
                parsed_document.raw_parse_storage_bucket
                and parsed_document.raw_parse_storage_path
            ):
                await storage.delete(
                    parsed_document.raw_parse_storage_bucket,
                    parsed_document.raw_parse_storage_path,
                )
    except SupabaseStorageError as exc:
        document.processing_status = "failed"
        document.failure_code = "storage_delete_failed"
        document.failure_message = "The private candidate document could not be deleted"
        await record_audit(
            session,
            organization_id,
            actor_user_id,
            "candidate_document.delete_failed",
            "candidate_document",
            document.id,
            {"failure_code": document.failure_code},
        )
        await session.commit()
        raise CandidateDocumentStorageError(document.failure_message) from exc

    deleted_at = datetime.now(UTC)
    document.processing_status = "deleted"
    document.deleted_at = deleted_at
    document.storage_deleted_at = deleted_at
    document.failure_code = None
    document.failure_message = None
    await redact_document_screening_evidence(
        session,
        organization_id,
        document_id,
        now=deleted_at,
    )
    await redact_document_feedback(
        session,
        organization_id,
        document_id,
        now=deleted_at,
    )
    await session.execute(
        delete(CandidateProfile).where(
            CandidateProfile.organization_id == organization_id,
            CandidateProfile.source_document_id == document_id,
        )
    )
    await session.execute(
        delete(ParsedDocument).where(
            ParsedDocument.organization_id == organization_id,
            ParsedDocument.document_id == document_id,
        )
    )
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate_document.deleted",
        "candidate_document",
        document.id,
    )
    await session.commit()
