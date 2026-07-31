import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.models.candidate import CandidateDocument, DocumentProcessingJob
from app.models.indexing import DocumentChunk, DocumentIndex
from app.models.parsing import CandidateProfile
from app.modules.candidates.service import record_audit
from app.modules.chunking.schemas import ChunkDraft
from app.modules.chunking.service import SectionSplitter, build_candidate_chunks
from app.modules.documents.queue import complete_job
from app.modules.embeddings.providers import EmbeddingProvider
from app.modules.indexing.vector_store import VectorRecord, VectorStore

logger = logging.getLogger("cv_screening.indexing.service")

type SessionFactoryType = async_sessionmaker[AsyncSession]
type StageCallback = Callable[[str, int], Awaitable[None]]


class IndexingProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class IndexingRequest:
    organization_id: int
    candidate_id: int
    document_id: int
    document_version: int
    generation: int
    actor_user_id: int | None
    job_id: int | None = None
    worker_id: str | None = None
    force_new_index: bool = False


@dataclass(frozen=True, slots=True)
class IndexChunk:
    id: int
    chunk_index: int
    chunk_type: str
    section: str
    content: str
    content_hash: str
    page_number: int
    end_page_number: int | None
    vector_store_id: str | None


@dataclass(frozen=True, slots=True)
class IndexContext:
    id: int
    index_version: int
    status: str
    collection_name: str
    embedding_dimension: int | None
    chunks: list[IndexChunk]


@dataclass(frozen=True, slots=True)
class ReindexPreview:
    organization_id: int
    document_id: int
    generation: int
    chunk_count: int
    chunk_types: dict[str, int]


def _vector_id(index_id: int, chunk_id: int) -> str:
    return f"candidate-cv:index:{index_id}:chunk:{chunk_id}"


async def _assert_request_is_current(session: AsyncSession, request: IndexingRequest) -> None:
    document = await session.scalar(
        select(CandidateDocument)
        .where(
            CandidateDocument.id == request.document_id,
            CandidateDocument.organization_id == request.organization_id,
            CandidateDocument.candidate_id == request.candidate_id,
            CandidateDocument.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if document is None:
        raise IndexingProcessingError(
            "index_source_not_found",
            "The candidate document is no longer available for indexing",
            retryable=False,
        )
    if request.job_id is not None:
        job = await session.scalar(
            select(DocumentProcessingJob).where(
                DocumentProcessingJob.id == request.job_id,
                DocumentProcessingJob.organization_id == request.organization_id,
                DocumentProcessingJob.document_id == request.document_id,
                DocumentProcessingJob.generation == request.generation,
                DocumentProcessingJob.status == "processing",
                DocumentProcessingJob.locked_by == request.worker_id,
            )
        )
        if job is None or document.processing_generation != request.generation:
            raise IndexingProcessingError(
                "index_job_stale",
                "The document indexing job is no longer current",
                retryable=False,
            )


async def _load_profile(session: AsyncSession, request: IndexingRequest) -> CandidateProfile:
    profile = await session.scalar(
        select(CandidateProfile)
        .where(
            CandidateProfile.organization_id == request.organization_id,
            CandidateProfile.candidate_id == request.candidate_id,
            CandidateProfile.source_document_id == request.document_id,
            CandidateProfile.generation == request.generation,
        )
        .options(
            selectinload(CandidateProfile.parsed_document),
            selectinload(CandidateProfile.experiences),
            selectinload(CandidateProfile.skills),
        )
    )
    if profile is None:
        raise IndexingProcessingError(
            "index_source_not_found",
            "The parsed candidate profile is not available for indexing",
            retryable=False,
        )
    if profile.manual_review_reasons_json:
        raise IndexingProcessingError(
            "index_source_requires_review",
            "The candidate profile requires manual review before indexing",
            retryable=False,
        )
    return profile


def _to_context(document_index: DocumentIndex) -> IndexContext:
    return IndexContext(
        id=document_index.id,
        index_version=document_index.index_version,
        status=document_index.status,
        collection_name=document_index.collection_name,
        embedding_dimension=document_index.embedding_dimension,
        chunks=[
            IndexChunk(
                id=chunk.id,
                chunk_index=chunk.chunk_index,
                chunk_type=chunk.chunk_type,
                section=chunk.section,
                content=chunk.content,
                content_hash=chunk.content_hash,
                page_number=chunk.page_number,
                end_page_number=chunk.end_page_number,
                vector_store_id=chunk.vector_store_id,
            )
            for chunk in document_index.chunks
        ],
    )


async def _prepare_index(
    session_factory: SessionFactoryType,
    request: IndexingRequest,
    settings: Settings,
    splitter: SectionSplitter,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
) -> IndexContext:
    async with session_factory() as session:
        await _assert_request_is_current(session, request)
        profile = await _load_profile(session, request)

        resumable_statuses = ("building",) if request.force_new_index else ("building", "active")
        existing = await session.scalar(
            select(DocumentIndex)
            .where(
                DocumentIndex.organization_id == request.organization_id,
                DocumentIndex.document_id == request.document_id,
                DocumentIndex.generation == request.generation,
                DocumentIndex.indexing_version == settings.indexing_version,
                DocumentIndex.chunking_version == settings.chunking_version,
                DocumentIndex.embedding_provider == embedding_provider.provider_name,
                DocumentIndex.embedding_model == embedding_provider.model_name,
                DocumentIndex.collection_name == settings.chroma_candidate_collection,
                DocumentIndex.status.in_(resumable_statuses),
            )
            .options(selectinload(DocumentIndex.chunks))
            .order_by(DocumentIndex.index_version.desc())
            .limit(1)
        )
        if existing is not None:
            await session.commit()
            return _to_context(existing)

        drafts = build_candidate_chunks(
            profile.parsed_document,
            profile,
            splitter=splitter,
            oversized_section_chars=settings.chunking_oversized_section_chars,
        )
        if not drafts:
            raise IndexingProcessingError(
                "document_chunks_empty",
                "The candidate profile produced no indexable evidence chunks",
                retryable=False,
            )

        current_version = await session.scalar(
            select(func.coalesce(func.max(DocumentIndex.index_version), 0)).where(
                DocumentIndex.document_id == request.document_id
            )
        )
        document_index = DocumentIndex(
            organization_id=request.organization_id,
            candidate_id=request.candidate_id,
            document_id=request.document_id,
            parsed_document_id=profile.parsed_document_id,
            candidate_profile_id=profile.id,
            generation=request.generation,
            index_version=int(current_version or 0) + 1,
            status="building",
            indexing_version=settings.indexing_version,
            chunking_version=settings.chunking_version,
            embedding_provider=embedding_provider.provider_name,
            embedding_model=embedding_provider.model_name,
            vector_store_provider=vector_store.provider_name,
            collection_name=settings.chroma_candidate_collection,
            expected_chunk_count=len(drafts),
            indexed_chunk_count=0,
            created_by=request.actor_user_id,
        )
        document_index.chunks = [
            _chunk_model(request, settings, embedding_provider, document_index, draft)
            for draft in drafts
        ]
        session.add(document_index)
        await session.flush()
        await record_audit(
            session,
            request.organization_id,
            request.actor_user_id,
            "candidate_document.index_build_started",
            "candidate_document",
            request.document_id,
            {
                "generation": request.generation,
                "index_version": document_index.index_version,
                "chunk_count": len(drafts),
                "chunking_version": settings.chunking_version,
                "embedding_provider": embedding_provider.provider_name,
                "embedding_model": embedding_provider.model_name,
                "collection_name": settings.chroma_candidate_collection,
            },
        )
        await session.commit()
        return _to_context(document_index)


def _chunk_model(
    request: IndexingRequest,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    document_index: DocumentIndex,
    draft: ChunkDraft,
) -> DocumentChunk:
    return DocumentChunk(
        organization_id=request.organization_id,
        candidate_id=request.candidate_id,
        document_id=request.document_id,
        document_index=document_index,
        generation=request.generation,
        chunk_type=draft.chunk_type,
        section=draft.section,
        content=draft.content,
        content_hash=draft.content_hash,
        page_number=draft.page_number,
        end_page_number=draft.end_page_number,
        chunk_index=draft.chunk_index,
        chunking_version=settings.chunking_version,
        embedding_provider=embedding_provider.provider_name,
        embedding_model=embedding_provider.model_name,
        metadata_json=draft.metadata,
    )


def _record_metadata(
    request: IndexingRequest,
    settings: Settings,
    context: IndexContext,
    chunk: IndexChunk,
    embedding_provider: EmbeddingProvider,
) -> dict[str, str | int | float | bool]:
    return {
        "organization_id": request.organization_id,
        "candidate_id": request.candidate_id,
        "document_id": request.document_id,
        "document_version": request.document_version,
        "document_generation": request.generation,
        "document_index_id": context.id,
        "index_version": context.index_version,
        "indexing_version": settings.indexing_version,
        "chunk_id": chunk.id,
        "chunk_type": chunk.chunk_type,
        "section": chunk.section,
        "page_number": chunk.page_number,
        "end_page_number": chunk.end_page_number or chunk.page_number,
        "chunk_index": chunk.chunk_index,
        "chunking_version": settings.chunking_version,
        "embedding_provider": embedding_provider.provider_name,
        "embedding_model": embedding_provider.model_name,
        "content_hash": chunk.content_hash,
    }


async def _mark_indexed(
    session_factory: SessionFactoryType,
    request: IndexingRequest,
    context: IndexContext,
    chunk_ids: list[int],
    dimension: int | None,
) -> None:
    async with session_factory() as session:
        await _assert_request_is_current(session, request)
        document_index = await session.scalar(
            select(DocumentIndex)
            .where(
                DocumentIndex.id == context.id,
                DocumentIndex.organization_id == request.organization_id,
                DocumentIndex.status == "building",
            )
            .with_for_update()
        )
        if document_index is None:
            raise IndexingProcessingError(
                "index_version_stale",
                "The document index version is no longer buildable",
                retryable=False,
            )
        if dimension is not None:
            if document_index.embedding_dimension not in (None, dimension):
                raise IndexingProcessingError(
                    "embedding_dimension_changed",
                    "The embedding dimension changed during indexing",
                    retryable=False,
                )
            document_index.embedding_dimension = dimension

        chunks = list(
            await session.scalars(
                select(DocumentChunk)
                .where(
                    DocumentChunk.document_index_id == context.id,
                    DocumentChunk.id.in_(chunk_ids),
                )
                .with_for_update()
            )
        )
        if len(chunks) != len(set(chunk_ids)):
            raise IndexingProcessingError(
                "index_chunk_stale",
                "One or more document chunks are no longer available",
                retryable=False,
            )
        for chunk in chunks:
            chunk.vector_store_id = _vector_id(context.id, chunk.id)
        await session.flush()
        indexed_count = await session.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_index_id == context.id,
                DocumentChunk.vector_store_id.is_not(None),
            )
        )
        document_index.indexed_chunk_count = int(indexed_count or 0)
        document_index.failure_code = None
        document_index.failure_message = None
        await session.commit()


async def _activate_index(
    session_factory: SessionFactoryType,
    request: IndexingRequest,
    context: IndexContext,
) -> None:
    async with session_factory() as session:
        await _assert_request_is_current(session, request)
        document_index = await session.scalar(
            select(DocumentIndex)
            .where(
                DocumentIndex.id == context.id,
                DocumentIndex.organization_id == request.organization_id,
            )
            .with_for_update()
        )
        if document_index is None or document_index.status not in {"building", "active"}:
            raise IndexingProcessingError(
                "index_version_stale",
                "The document index version can no longer be activated",
                retryable=False,
            )
        if document_index.embedding_dimension is None:
            raise IndexingProcessingError(
                "embedding_dimension_missing",
                "The document index has no validated embedding dimension",
                retryable=False,
            )
        if document_index.indexed_chunk_count != document_index.expected_chunk_count:
            raise IndexingProcessingError(
                "index_incomplete",
                "The document index is incomplete",
                retryable=True,
            )

        activated_at = datetime.now(UTC)
        previous = await session.scalar(
            select(DocumentIndex)
            .where(
                DocumentIndex.document_id == request.document_id,
                DocumentIndex.status == "active",
                DocumentIndex.id != document_index.id,
            )
            .with_for_update()
        )
        if previous is not None:
            previous.status = "superseded"
            previous.superseded_at = activated_at
        document_index.status = "active"
        document_index.activated_at = document_index.activated_at or activated_at
        document_index.failure_code = None
        document_index.failure_message = None

        if request.job_id is not None:
            await complete_job(session, request.organization_id, request.job_id)
        await record_audit(
            session,
            request.organization_id,
            request.actor_user_id,
            "candidate_document.index_activated",
            "candidate_document",
            request.document_id,
            {
                "generation": request.generation,
                "index_version": document_index.index_version,
                "chunk_count": document_index.expected_chunk_count,
                "embedding_dimension": document_index.embedding_dimension,
                "previous_index_version": previous.index_version if previous else None,
            },
        )
        await session.commit()


async def index_document(
    session_factory: SessionFactoryType,
    request: IndexingRequest,
    settings: Settings,
    splitter: SectionSplitter,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    *,
    stage_callback: StageCallback | None = None,
) -> IndexContext:
    if stage_callback:
        await stage_callback("chunking", 80)
    context = await _prepare_index(
        session_factory,
        request,
        settings,
        splitter,
        embedding_provider,
        vector_store,
    )
    if context.status == "active":
        if request.job_id is not None:
            await _activate_index(session_factory, request, context)
        return context

    if stage_callback:
        await stage_callback("embedding", 84)
    total = len(context.chunks)
    for batch_start in range(0, total, settings.embedding_batch_size):
        batch = context.chunks[batch_start : batch_start + settings.embedding_batch_size]
        ids = [_vector_id(context.id, chunk.id) for chunk in batch]
        lookup_started = time.perf_counter()
        existing_ids = await vector_store.existing_ids(context.collection_name, ids)
        lookup_latency_ms = round((time.perf_counter() - lookup_started) * 1000, 2)
        pending = [chunk for chunk in batch if _vector_id(context.id, chunk.id) not in existing_ids]
        if not pending and context.embedding_dimension is None:
            pending = [batch[0]]

        dimension: int | None = context.embedding_dimension
        if pending:
            started = time.perf_counter()
            vectors = await embedding_provider.embed_documents([chunk.content for chunk in pending])
            embedding_latency_ms = round((time.perf_counter() - started) * 1000, 2)
            dimension = len(vectors[0])
            records = [
                VectorRecord(
                    id=_vector_id(context.id, chunk.id),
                    embedding=vector,
                    document=chunk.content,
                    metadata=_record_metadata(request, settings, context, chunk, embedding_provider),
                )
                for chunk, vector in zip(pending, vectors, strict=True)
            ]
            upsert_started = time.perf_counter()
            await vector_store.upsert(context.collection_name, records)
            upsert_latency_ms = round((time.perf_counter() - upsert_started) * 1000, 2)
        else:
            embedding_latency_ms = 0.0
            upsert_latency_ms = 0.0

        logger.info(
            "document_embedding_batch_indexed",
            extra={
                "component": "indexing",
                "organization_id": request.organization_id,
                "document_id": request.document_id,
                "document_index_id": context.id,
                "batch_size": len(batch),
                "provider_call_count": len(pending),
                "existing_vector_count": len(existing_ids),
                "embedding_latency_ms": embedding_latency_ms,
                "vector_lookup_latency_ms": lookup_latency_ms,
                "vector_upsert_latency_ms": upsert_latency_ms,
            },
        )

        await _mark_indexed(
            session_factory,
            request,
            context,
            [chunk.id for chunk in batch],
            dimension,
        )
        context = IndexContext(
            id=context.id,
            index_version=context.index_version,
            status=context.status,
            collection_name=context.collection_name,
            embedding_dimension=dimension,
            chunks=[
                IndexChunk(
                    id=chunk.id,
                    chunk_index=chunk.chunk_index,
                    chunk_type=chunk.chunk_type,
                    section=chunk.section,
                    content=chunk.content,
                    content_hash=chunk.content_hash,
                    page_number=chunk.page_number,
                    end_page_number=chunk.end_page_number,
                    vector_store_id=_vector_id(context.id, chunk.id),
                )
                for chunk in context.chunks
            ],
        )
        if stage_callback:
            progress = min(94, 84 + round(10 * (batch_start + len(batch)) / total))
            await stage_callback("embedding", progress)

    if stage_callback:
        await stage_callback("indexing", 96)
    vector_ids = [_vector_id(context.id, chunk.id) for chunk in context.chunks]
    validation_started = time.perf_counter()
    valid = await vector_store.validate(context.collection_name, vector_ids)
    logger.info(
        "document_vector_index_validated",
        extra={
            "component": "indexing",
            "organization_id": request.organization_id,
            "document_id": request.document_id,
            "document_index_id": context.id,
            "vector_count": len(vector_ids),
            "validation_latency_ms": round((time.perf_counter() - validation_started) * 1000, 2),
            "valid": valid,
        },
    )
    if not valid:
        raise IndexingProcessingError(
            "vector_index_validation_failed",
            "The vector index could not be validated",
            retryable=True,
        )
    await _activate_index(session_factory, request, context)
    return IndexContext(
        id=context.id,
        index_version=context.index_version,
        status="active",
        collection_name=context.collection_name,
        embedding_dimension=context.embedding_dimension,
        chunks=context.chunks,
    )


async def mark_index_failed(
    session_factory: SessionFactoryType,
    request: IndexingRequest,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    error: IndexingProcessingError,
) -> None:
    async with session_factory() as session:
        document_index = await session.scalar(
            select(DocumentIndex)
            .where(
                DocumentIndex.organization_id == request.organization_id,
                DocumentIndex.document_id == request.document_id,
                DocumentIndex.generation == request.generation,
                DocumentIndex.indexing_version == settings.indexing_version,
                DocumentIndex.chunking_version == settings.chunking_version,
                DocumentIndex.embedding_provider == embedding_provider.provider_name,
                DocumentIndex.embedding_model == embedding_provider.model_name,
                DocumentIndex.status == "building",
            )
            .order_by(DocumentIndex.index_version.desc())
            .limit(1)
            .with_for_update()
        )
        if document_index is None:
            return
        document_index.status = "failed"
        document_index.failure_code = error.code[:120]
        document_index.failure_message = error.safe_message[:500]
        await record_audit(
            session,
            request.organization_id,
            request.actor_user_id,
            "candidate_document.index_failed",
            "candidate_document",
            request.document_id,
            {"generation": request.generation, "failure_code": error.code},
        )
        await session.commit()


async def preview_document_chunks(
    session: AsyncSession,
    request: IndexingRequest,
    settings: Settings,
    splitter: SectionSplitter,
) -> ReindexPreview:
    profile = await _load_profile(session, request)
    drafts = build_candidate_chunks(
        profile.parsed_document,
        profile,
        splitter=splitter,
        oversized_section_chars=settings.chunking_oversized_section_chars,
    )
    return ReindexPreview(
        organization_id=request.organization_id,
        document_id=request.document_id,
        generation=request.generation,
        chunk_count=len(drafts),
        chunk_types=dict(sorted(Counter(draft.chunk_type for draft in drafts).items())),
    )


async def load_reindex_request(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    generation: int | None,
    actor_user_id: int | None,
) -> IndexingRequest:
    document = await session.scalar(
        select(CandidateDocument).where(
            CandidateDocument.id == document_id,
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.deleted_at.is_(None),
        )
    )
    if document is None:
        raise IndexingProcessingError(
            "index_source_not_found",
            "The candidate document was not found",
            retryable=False,
        )
    if document.processing_status not in {"ready", "failed"}:
        raise IndexingProcessingError(
            "index_source_busy",
            "The candidate document is currently being processed",
            retryable=False,
        )
    profile_statement = select(CandidateProfile).where(
        CandidateProfile.organization_id == organization_id,
        CandidateProfile.source_document_id == document_id,
    )
    if generation is not None:
        profile_statement = profile_statement.where(CandidateProfile.generation == generation)
    profile = await session.scalar(profile_statement.order_by(CandidateProfile.generation.desc()).limit(1))
    if profile is None:
        raise IndexingProcessingError(
            "index_source_not_found",
            "The parsed candidate profile was not found",
            retryable=False,
        )
    if profile.manual_review_reasons_json:
        raise IndexingProcessingError(
            "index_source_requires_review",
            "The candidate profile requires manual review before indexing",
            retryable=False,
        )
    return IndexingRequest(
        organization_id=organization_id,
        candidate_id=document.candidate_id,
        document_id=document.id,
        document_version=document.document_version,
        generation=profile.generation,
        actor_user_id=actor_user_id,
        force_new_index=True,
    )


async def document_vector_groups(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
) -> dict[str, list[str]]:
    rows = await session.execute(
        select(DocumentIndex.collection_name, DocumentChunk.vector_store_id)
        .join(DocumentChunk, DocumentChunk.document_index_id == DocumentIndex.id)
        .where(
            DocumentIndex.organization_id == organization_id,
            DocumentIndex.document_id == document_id,
            DocumentChunk.vector_store_id.is_not(None),
        )
    )
    groups: dict[str, list[str]] = {}
    for collection_name, vector_store_id in rows:
        groups.setdefault(collection_name, []).append(vector_store_id)
    return groups
