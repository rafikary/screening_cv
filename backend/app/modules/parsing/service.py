import asyncio
import json
import logging
import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter, SupabaseStorageError
from app.models.candidate import Candidate, DocumentProcessingJob
from app.models.parsing import (
    CandidateExperience,
    CandidateProfile,
    CandidateSkill,
    ParsedDocument,
)
from app.modules.candidates.schemas import PENDING_CANDIDATE_DISPLAY_NAME
from app.modules.candidates.service import record_audit
from app.modules.chunking.service import SectionSplitter
from app.modules.documents.queue import (
    claim_next_job,
    fail_job,
    mark_job_manual_review,
    recover_expired_jobs,
    renew_job_lease,
    update_job_stage,
)
from app.modules.embeddings.providers import EmbeddingProcessingError, EmbeddingProvider
from app.modules.indexing.service import (
    IndexingProcessingError,
    IndexingRequest,
    index_document,
    mark_index_failed,
)
from app.modules.indexing.vector_store import VectorStore, VectorStoreProcessingError
from app.modules.parsing.normalization import (
    CandidateIdentity,
    extract_candidate_identity,
    normalize_provider_pages,
    sanitized_extraction_text,
)
from app.modules.parsing.providers import (
    LlamaParseAdapter,
    OpenAICandidateProfileExtractor,
    ProviderProcessingError,
)
from app.modules.parsing.quality import (
    EvidenceValidationError,
    assess_parse_quality,
    calculate_total_experience_months,
    reconcile_profile_evidence,
    validate_profile_evidence,
)

logger = logging.getLogger("cv_screening.parsing.service")
type SessionFactoryType = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class ClaimedDocumentJob:
    id: int
    organization_id: int
    generation: int
    worker_id: str
    document_id: int
    candidate_id: int
    file_name: str
    mime_type: str
    storage_bucket: str
    storage_path: str
    document_version: int = 1
    actor_user_id: int | None = None


class StaleProcessingJobError(LookupError):
    pass


def _enrich_candidate_identity(
    candidate: Candidate,
    identity: CandidateIdentity,
) -> list[str]:
    updated_fields: list[str] = []
    if (
        identity.display_name
        and candidate.display_name == PENDING_CANDIDATE_DISPLAY_NAME
    ):
        candidate.display_name = identity.display_name
        updated_fields.append("display_name")
    for field in ("email", "phone", "location"):
        value = getattr(identity, field)
        if value and not getattr(candidate, field):
            setattr(candidate, field, value)
            updated_fields.append(field)
    return updated_fields


def _claimed_job(job: DocumentProcessingJob, worker_id: str) -> ClaimedDocumentJob:
    return ClaimedDocumentJob(
        id=job.id,
        organization_id=job.organization_id,
        generation=job.generation,
        worker_id=worker_id[:160],
        document_id=job.document_id,
        candidate_id=job.document.candidate_id,
        document_version=job.document.document_version,
        actor_user_id=job.created_by,
        file_name=job.document.file_name,
        mime_type=job.document.mime_type,
        storage_bucket=job.document.storage_bucket,
        storage_path=job.document.storage_path,
    )


async def _transition_stage(
    session_factory: SessionFactoryType,
    job: ClaimedDocumentJob,
    settings: Settings,
    stage: str,
    progress: int,
) -> None:
    async with session_factory() as session:
        try:
            await update_job_stage(
                session,
                job.organization_id,
                job.id,
                worker_id=job.worker_id,
                generation=job.generation,
                stage=stage,
                progress=progress,
                lease_seconds=settings.document_job_lease_seconds,
            )
            await session.commit()
        except LookupError as exc:
            await session.rollback()
            raise StaleProcessingJobError(
                "Document processing job is no longer owned"
            ) from exc


async def _lease_heartbeat(
    session_factory: SessionFactoryType,
    job: ClaimedDocumentJob,
    settings: Settings,
    stop: asyncio.Event,
) -> None:
    interval = max(5.0, min(settings.document_job_lease_seconds / 3, 60.0))
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        async with session_factory() as session:
            try:
                await renew_job_lease(
                    session,
                    job.organization_id,
                    job.id,
                    worker_id=job.worker_id,
                    generation=job.generation,
                    lease_seconds=settings.document_job_lease_seconds,
                )
                await session.commit()
            except LookupError:
                await session.rollback()
                return
            except Exception as exc:  # noqa: BLE001 - heartbeat failure must not terminate document processing
                await session.rollback()
                logger.warning(
                    "document_job_heartbeat_failed",
                    extra={
                        "component": "parsing_worker",
                        "error_type": type(exc).__name__,
                    },
                )


def _artifact_payload(settings: Settings, parse_result, normalized, quality) -> bytes:
    payload = {
        "schema_version": settings.parsing_schema_version,
        "quality_version": settings.parsing_quality_version,
        "parser_provider": parse_result.parser_provider,
        "parser_version": parse_result.parser_version,
        "normalized_text": normalized.normalized_text,
        "pages": [page.model_dump(mode="json") for page in normalized.pages],
        "sections": [
            section.model_dump(mode="json") for section in normalized.sections
        ],
        "parse_metadata": parse_result.metadata,
        "quality_signals": quality.signals,
        "parse_quality_score": str(quality.score),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


async def _persist_result(
    session_factory: SessionFactoryType,
    job: ClaimedDocumentJob,
    settings: Settings,
    parse_result,
    normalized,
    extraction,
    quality,
    artifact_path: str,
    identity: CandidateIdentity | None = None,
) -> bool:
    async with session_factory() as session:
        processing_job = await session.scalar(
            select(DocumentProcessingJob)
            .where(
                DocumentProcessingJob.id == job.id,
                DocumentProcessingJob.organization_id == job.organization_id,
                DocumentProcessingJob.generation == job.generation,
                DocumentProcessingJob.status == "processing",
                DocumentProcessingJob.locked_by == job.worker_id,
            )
            .options(selectinload(DocumentProcessingJob.document))
            .with_for_update()
        )
        if (
            processing_job is None
            or processing_job.document.processing_generation != job.generation
            or processing_job.document.deleted_at is not None
        ):
            raise StaleProcessingJobError(
                "Document processing job is no longer current"
            )

        existing = await session.scalar(
            select(ParsedDocument).where(
                ParsedDocument.organization_id == job.organization_id,
                ParsedDocument.document_id == job.document_id,
                ParsedDocument.generation == job.generation,
            )
        )
        if existing is not None:
            raise StaleProcessingJobError(
                "Processing generation has already been persisted"
            )

        parsed_document = ParsedDocument(
            organization_id=job.organization_id,
            document_id=job.document_id,
            generation=job.generation,
            normalized_text=normalized.normalized_text,
            pages_json=[page.model_dump(mode="json") for page in normalized.pages],
            sections_json=[
                section.model_dump(mode="json") for section in normalized.sections
            ],
            parse_metadata_json=parse_result.metadata,
            quality_signals_json=quality.signals,
            parse_quality_score=quality.score,
            schema_version=settings.parsing_schema_version,
            quality_version=settings.parsing_quality_version,
            parser_provider=parse_result.parser_provider,
            parser_version=parse_result.parser_version,
            provider_job_id=parse_result.provider_job_id,
            raw_parse_storage_bucket=settings.supabase_artifact_bucket,
            raw_parse_storage_path=artifact_path,
            ocr_used=parse_result.ocr_used,
        )
        session.add(parsed_document)
        await session.flush()

        profile_data = extraction.profile
        profile = CandidateProfile(
            organization_id=job.organization_id,
            candidate_id=job.candidate_id,
            source_document_id=job.document_id,
            parsed_document_id=parsed_document.id,
            generation=job.generation,
            summary=profile_data.summary,
            total_experience_months=calculate_total_experience_months(profile_data),
            education_level=profile_data.education_level,
            profile_schema_version=settings.candidate_profile_schema_version,
            extraction_provider=extraction.metadata.provider,
            extraction_model=extraction.metadata.model,
            extraction_prompt_version=extraction.metadata.prompt_version,
            extraction_quality_score=quality.extraction_score,
            manual_review_reasons_json=quality.manual_review_reasons,
        )
        profile.experiences = [
            CandidateExperience(
                organization_id=job.organization_id,
                company=item.company,
                position=item.position,
                start_date=item.start_date,
                end_date=item.end_date,
                is_current=item.is_current,
                dates_ambiguous=item.dates_ambiguous,
                description=item.description,
                source_page=item.source_page,
                source_text=item.source_text,
            )
            for item in profile_data.experiences
        ]
        profile.skills = [
            CandidateSkill(
                organization_id=job.organization_id,
                name=item.name,
                canonical_name=item.canonical_name,
                evidence_level=item.evidence_level,
                experience_months=item.experience_months,
                source_section=item.source_section,
                source_page=item.source_page,
                source_text=item.source_text,
            )
            for item in profile_data.skills
        ]
        session.add(profile)

        document = processing_job.document
        updated_identity_fields: list[str] = []
        candidate: Candidate | None = None
        if identity is not None:
            candidate = await session.scalar(
                select(Candidate)
                .where(
                    Candidate.id == job.candidate_id,
                    Candidate.organization_id == job.organization_id,
                    Candidate.deleted_at.is_(None),
                )
                .with_for_update()
            )
            if candidate is None:
                raise StaleProcessingJobError("Candidate is no longer available")
            updated_identity_fields = _enrich_candidate_identity(candidate, identity)
        if updated_identity_fields:
            assert candidate is not None
            await record_audit(
                session,
                job.organization_id,
                processing_job.created_by,
                "candidate.identity_extracted",
                "candidate",
                candidate.id,
                {"updated_fields": updated_identity_fields},
            )

        document.parser_provider = parse_result.parser_provider
        document.parser_version = parse_result.parser_version
        document.ocr_used = parse_result.ocr_used
        document.parse_quality_score = quality.score
        await record_audit(
            session,
            job.organization_id,
            processing_job.created_by,
            "candidate_document.parsed",
            "candidate_document",
            job.document_id,
            {
                "generation": job.generation,
                "status": "manual_review"
                if quality.manual_review_reasons
                else "chunking",
                "parse_quality_score": str(quality.score),
                "parser_provider": parse_result.parser_provider,
                "parser_version": parse_result.parser_version,
                "profile_schema_version": settings.candidate_profile_schema_version,
                "extraction_model": extraction.metadata.model,
                "extraction_prompt_version": extraction.metadata.prompt_version,
            },
        )
        if quality.manual_review_reasons:
            await mark_job_manual_review(session, job.organization_id, job.id)
        else:
            processing_job.progress = 80
            processing_job.document.processing_status = "chunking"
        await session.commit()
        return not quality.manual_review_reasons


async def _record_failure(
    session_factory: SessionFactoryType,
    job: ClaimedDocumentJob,
    settings: Settings,
    error: ProviderProcessingError,
) -> bool:
    async with session_factory() as session:
        try:
            failed_job = await fail_job(
                session,
                job.organization_id,
                job.id,
                failure_code=error.code,
                safe_failure_message=error.safe_message,
                retryable=error.retryable,
                retry_base_seconds=settings.document_job_retry_base_seconds,
            )
            action = (
                "candidate_document.processing_attempt_failed"
                if error.retryable
                else "candidate_document.processing_failed"
            )
            await record_audit(
                session,
                job.organization_id,
                failed_job.created_by,
                action,
                "candidate_document",
                job.document_id,
                {
                    "generation": job.generation,
                    "failure_code": error.code,
                    "retryable": error.retryable,
                },
            )
            await session.commit()
            return failed_job.status == "failed"
        except LookupError:
            await session.rollback()
            return False


async def _phase3_generation_status(
    session_factory: SessionFactoryType,
    job: ClaimedDocumentJob,
) -> str:
    async with session_factory() as session:
        profile = await session.scalar(
            select(CandidateProfile).where(
                CandidateProfile.organization_id == job.organization_id,
                CandidateProfile.source_document_id == job.document_id,
                CandidateProfile.generation == job.generation,
            )
        )
        if profile is None:
            return "missing"
        return "manual_review" if profile.manual_review_reasons_json else "ready"


def _indexing_request(job: ClaimedDocumentJob) -> IndexingRequest:
    return IndexingRequest(
        organization_id=job.organization_id,
        candidate_id=job.candidate_id,
        document_id=job.document_id,
        document_version=job.document_version,
        generation=job.generation,
        actor_user_id=job.actor_user_id,
        job_id=job.id,
        worker_id=job.worker_id,
    )


def _as_provider_error(
    error: IndexingProcessingError
    | EmbeddingProcessingError
    | VectorStoreProcessingError,
) -> ProviderProcessingError:
    return ProviderProcessingError(
        error.code,
        error.safe_message,
        retryable=error.retryable,
    )


async def process_claimed_job(
    session_factory: SessionFactoryType,
    storage: SupabaseStorageAdapter,
    parser: LlamaParseAdapter,
    extractor: OpenAICandidateProfileExtractor,
    settings: Settings,
    job: ClaimedDocumentJob,
    *,
    splitter: SectionSplitter | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    vector_store: VectorStore | None = None,
) -> None:
    stop_heartbeat = asyncio.Event()
    heartbeat = asyncio.create_task(
        _lease_heartbeat(session_factory, job, settings, stop_heartbeat)
    )
    artifact_path: str | None = None
    artifact_uploaded = False
    processing_started = time.perf_counter()
    try:
        phase3_status = await _phase3_generation_status(session_factory, job)
        should_index = phase3_status == "ready"
        if phase3_status == "manual_review":
            async with session_factory() as session:
                await mark_job_manual_review(session, job.organization_id, job.id)
                await session.commit()
            return
        if phase3_status == "missing":
            await _transition_stage(session_factory, job, settings, "downloading", 10)
            stage_started = time.perf_counter()
            try:
                content = await storage.download(job.storage_bucket, job.storage_path)
            except SupabaseStorageError as exc:
                raise ProviderProcessingError(
                    "candidate_document_download_failed",
                    "The private candidate document could not be downloaded",
                    retryable=True,
                ) from exc
            download_latency_ms = round((time.perf_counter() - stage_started) * 1000, 2)

            await _transition_stage(session_factory, job, settings, "parsing", 30)
            stage_started = time.perf_counter()
            parse_result = await parser.parse(
                file_name=job.file_name, mime_type=job.mime_type, content=content
            )
            parser_latency_ms = round((time.perf_counter() - stage_started) * 1000, 2)
            del content

            await _transition_stage(session_factory, job, settings, "normalizing", 60)
            stage_started = time.perf_counter()
            normalized = normalize_provider_pages(parse_result.pages)
            if not normalized.normalized_text.strip():
                raise ProviderProcessingError(
                    "normalized_parse_empty",
                    "The parsed document has no usable normalized content",
                    retryable=True,
                )
            normalization_latency_ms = round(
                (time.perf_counter() - stage_started) * 1000, 2
            )
            identity = extract_candidate_identity(normalized)

            await _transition_stage(session_factory, job, settings, "extracting", 75)
            model_input = sanitized_extraction_text(
                normalized.sections,
                settings.parsing_extraction_max_chars,
            )
            stage_started = time.perf_counter()
            extraction = await extractor.extract(model_input)
            extraction_latency_ms = round(
                (time.perf_counter() - stage_started) * 1000, 2
            )
            evidence_resolution = reconcile_profile_evidence(
                extraction.profile,
                normalized,
            )
            extraction = extraction.model_copy(
                update={"profile": evidence_resolution.profile}
            )
            try:
                validate_profile_evidence(extraction.profile, normalized)
            except EvidenceValidationError as exc:
                raise ProviderProcessingError(
                    "profile_evidence_invalid",
                    "Candidate profile evidence did not match the parsed document",
                    retryable=True,
                ) from exc
            quality = assess_parse_quality(
                normalized,
                extraction.profile,
                manual_review_threshold=settings.parsing_manual_review_threshold,
            )
            quality = quality.model_copy(
                update={
                    "signals": {
                        **quality.signals,
                        "profile_evidence_canonicalized": (
                            evidence_resolution.canonicalized_count
                        ),
                        "profile_evidence_dropped": evidence_resolution.dropped_count,
                    }
                }
            )
            if (
                evidence_resolution.canonicalized_count
                or evidence_resolution.dropped_count
            ):
                logger.info(
                    "candidate_profile_evidence_reconciled",
                    extra={
                        "component": "profile_extraction",
                        "canonicalized_count": (
                            evidence_resolution.canonicalized_count
                        ),
                        "dropped_count": evidence_resolution.dropped_count,
                    },
                )
            parse_result.metadata.update(
                {
                    "download_latency_ms": download_latency_ms,
                    "parser_latency_ms": parser_latency_ms,
                    "normalization_latency_ms": normalization_latency_ms,
                    "extraction_latency_ms": extraction_latency_ms,
                    "processing_latency_ms": round(
                        (time.perf_counter() - processing_started) * 1000, 2
                    ),
                }
            )

            artifact_path = (
                f"organizations/{job.organization_id}/candidates/{job.candidate_id}/"
                f"documents/{job.document_id}/generations/{job.generation}/normalized-parse.json"
            )
            try:
                await storage.upload(
                    settings.supabase_artifact_bucket,
                    artifact_path,
                    _artifact_payload(settings, parse_result, normalized, quality),
                    content_type="application/json",
                    upsert=True,
                )
                artifact_uploaded = True
            except SupabaseStorageError as exc:
                raise ProviderProcessingError(
                    "parse_artifact_upload_failed",
                    "The normalized parse artifact could not be stored",
                    retryable=True,
                ) from exc

            should_index = await _persist_result(
                session_factory,
                job,
                settings,
                parse_result,
                normalized,
                extraction,
                quality,
                artifact_path,
                identity,
            )
            artifact_uploaded = False

        if should_index:
            if splitter is None or embedding_provider is None or vector_store is None:
                raise IndexingProcessingError(
                    "indexing_dependencies_missing",
                    "The document indexing pipeline is not configured",
                    retryable=False,
                )
            await index_document(
                session_factory,
                _indexing_request(job),
                settings,
                splitter,
                embedding_provider,
                vector_store,
                stage_callback=lambda stage, progress: _transition_stage(
                    session_factory, job, settings, stage, progress
                ),
            )
    except StaleProcessingJobError:
        logger.info(
            "stale_document_processing_job", extra={"component": "parsing_worker"}
        )
    except ProviderProcessingError as exc:
        await _record_failure(session_factory, job, settings, exc)
    except (
        IndexingProcessingError,
        EmbeddingProcessingError,
        VectorStoreProcessingError,
    ) as exc:
        provider_error = _as_provider_error(exc)
        terminal = await _record_failure(session_factory, job, settings, provider_error)
        if terminal and embedding_provider is not None:
            await mark_index_failed(
                session_factory,
                _indexing_request(job),
                settings,
                embedding_provider,
                IndexingProcessingError(
                    provider_error.code,
                    provider_error.safe_message,
                    retryable=provider_error.retryable,
                ),
            )
    except Exception as exc:  # noqa: BLE001 - worker boundary converts unknown failures into durable retries
        logger.error(
            "unexpected_document_processing_failure",
            extra={"component": "parsing_worker", "error_type": type(exc).__name__},
        )
        internal_error = ProviderProcessingError(
            "document_processing_internal_error",
            "Candidate document processing failed unexpectedly",
            retryable=True,
        )
        terminal = await _record_failure(
            session_factory,
            job,
            settings,
            internal_error,
        )
        if terminal and embedding_provider is not None:
            await mark_index_failed(
                session_factory,
                _indexing_request(job),
                settings,
                embedding_provider,
                IndexingProcessingError(
                    internal_error.code,
                    internal_error.safe_message,
                    retryable=True,
                ),
            )
    finally:
        stop_heartbeat.set()
        await heartbeat
        if artifact_uploaded and artifact_path:
            try:
                await storage.delete(settings.supabase_artifact_bucket, artifact_path)
            except SupabaseStorageError:
                logger.warning(
                    "orphan_parse_artifact_cleanup_failed",
                    extra={"component": "parsing_worker"},
                )


async def run_processing_cycle(
    session_factory: SessionFactoryType,
    storage: SupabaseStorageAdapter,
    parser: LlamaParseAdapter,
    extractor: OpenAICandidateProfileExtractor,
    splitter: SectionSplitter,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    settings: Settings,
    worker_id: str,
) -> bool:
    async with session_factory() as session:
        await recover_expired_jobs(
            session,
            retry_base_seconds=settings.document_job_retry_base_seconds,
        )
        job = await claim_next_job(
            session,
            worker_id,
            lease_seconds=settings.document_job_lease_seconds,
        )
        if job is None:
            await session.commit()
            return False
        claimed = _claimed_job(job, worker_id)
        await session.commit()
    await process_claimed_job(
        session_factory,
        storage,
        parser,
        extractor,
        settings,
        claimed,
        splitter=splitter,
        embedding_provider=embedding_provider,
        vector_store=vector_store,
    )
    return True
