import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.models.candidate import Candidate, CandidateDocument
from app.models.indexing import DocumentChunk, DocumentIndex
from app.models.vacancy import Vacancy, VacancyRequirement, VacancyRequirementVersion
from app.modules.embeddings.providers import (
    EmbeddingProcessingError,
    EmbeddingProvider,
    create_embedding_provider,
)
from app.modules.indexing.vector_store import VectorSearchHit, VectorStore
from app.modules.retrieval.keyword import keyword_search
from app.modules.retrieval.query_generation import (
    CriterionQuery,
    generate_criterion_query,
)
from app.modules.retrieval.reranking import DenseHit, merge_results, rerank_results
from app.modules.retrieval.schemas import (
    CriterionEvidence,
    EvidenceRetrievalRequest,
    EvidenceRetrievalResponse,
    RetrievedEvidence,
)

logger = logging.getLogger("cv_screening.retrieval")


class RetrievalNotFoundError(LookupError):
    pass


class RetrievalSelectionError(ValueError):
    pass


class RetrievalStateError(RuntimeError):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


class RetrievalProcessingError(RuntimeError):
    def __init__(self, code: str, safe_message: str, *, retryable: bool) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class RetrievalContext:
    vacancy: Vacancy
    candidate: Candidate
    document: CandidateDocument
    requirement_version: VacancyRequirementVersion
    requirements: tuple[VacancyRequirement, ...]
    document_index: DocumentIndex
    chunks: tuple[DocumentChunk, ...]


@dataclass(frozen=True, slots=True)
class RetrievalSnapshot:
    requirement_version_id: int
    document_index_id: int


type ProviderFactory = Callable[[Settings, str, str], EmbeddingProvider]


def _default_provider_factory(
    settings: Settings,
    provider_name: str,
    model_name: str,
) -> EmbeddingProvider:
    return create_embedding_provider(
        settings,
        provider_name=provider_name,
        model_name=model_name,
    )


async def _load_context(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    candidate_id: int,
    payload: EvidenceRetrievalRequest,
    snapshot: RetrievalSnapshot | None = None,
) -> RetrievalContext:
    vacancy = await session.scalar(
        select(Vacancy)
        .where(Vacancy.id == vacancy_id, Vacancy.organization_id == organization_id)
        .options(
            selectinload(Vacancy.requirement_versions).selectinload(
                VacancyRequirementVersion.requirements
            )
        )
    )
    if vacancy is None:
        raise RetrievalNotFoundError("Vacancy not found")
    if vacancy.status != "published":
        raise RetrievalStateError(
            "vacancy_requirements_not_published",
            "The vacancy does not have an active published requirement version",
        )
    if snapshot is None:
        requirement_version = next(
            (
                version
                for version in vacancy.requirement_versions
                if version.version_number == vacancy.active_requirement_version
                and version.status == "published"
            ),
            None,
        )
    else:
        requirement_version = next(
            (
                version
                for version in vacancy.requirement_versions
                if version.id == snapshot.requirement_version_id
                and version.status in {"published", "archived"}
            ),
            None,
        )
    if requirement_version is None:
        raise RetrievalStateError(
            "vacancy_requirements_not_published",
            "The vacancy does not have an active published requirement version",
        )

    candidate = await session.scalar(
        select(Candidate).where(
            Candidate.id == candidate_id,
            Candidate.organization_id == organization_id,
            Candidate.deleted_at.is_(None),
            Candidate.status == "active",
        )
    )
    if candidate is None:
        raise RetrievalNotFoundError("Candidate not found")

    document = await session.scalar(
        select(CandidateDocument).where(
            CandidateDocument.id == payload.document_id,
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.candidate_id == candidate_id,
            CandidateDocument.deleted_at.is_(None),
        )
    )
    if document is None:
        raise RetrievalNotFoundError("Candidate document not found")
    if snapshot is None and document.processing_status != "ready":
        raise RetrievalStateError(
            "candidate_document_not_ready",
            "The selected candidate document is not ready for retrieval",
        )

    index_statement = select(DocumentIndex).where(
        DocumentIndex.organization_id == organization_id,
        DocumentIndex.candidate_id == candidate_id,
        DocumentIndex.document_id == document.id,
    )
    if snapshot is None:
        index_statement = index_statement.where(
            DocumentIndex.generation == document.processing_generation,
            DocumentIndex.status == "active",
        )
    else:
        index_statement = index_statement.where(
            DocumentIndex.id == snapshot.document_index_id,
            DocumentIndex.status.in_(("active", "superseded")),
        )
    document_index = await session.scalar(index_statement)
    if document_index is None:
        raise RetrievalStateError(
            "candidate_document_index_not_active",
            "The selected candidate document does not have an active index",
        )
    if (
        document_index.expected_chunk_count <= 0
        or document_index.indexed_chunk_count != document_index.expected_chunk_count
        or document_index.embedding_dimension is None
    ):
        raise RetrievalStateError(
            "candidate_document_index_incomplete",
            "The selected candidate document index is incomplete",
        )

    chunks = tuple(
        await session.scalars(
            select(DocumentChunk)
            .where(
                DocumentChunk.organization_id == organization_id,
                DocumentChunk.candidate_id == candidate_id,
                DocumentChunk.document_id == document.id,
                DocumentChunk.document_index_id == document_index.id,
                DocumentChunk.generation == document_index.generation,
            )
            .order_by(DocumentChunk.chunk_index, DocumentChunk.id)
        )
    )
    if (
        len(chunks) != document_index.expected_chunk_count
        or any(chunk.vector_store_id is None for chunk in chunks)
    ):
        raise RetrievalStateError(
            "candidate_document_index_incomplete",
            "The selected candidate document index is incomplete",
        )

    requirements = tuple(requirement_version.requirements)
    if payload.requirement_ids is not None:
        requested = set(payload.requirement_ids)
        requirements = tuple(item for item in requirements if item.id in requested)
        if {item.id for item in requirements} != requested:
            raise RetrievalSelectionError(
                "One or more requirements do not belong to the active vacancy version"
            )
    if not requirements:
        raise RetrievalSelectionError("No requirements were selected for retrieval")
    return RetrievalContext(
        vacancy=vacancy,
        candidate=candidate,
        document=document,
        requirement_version=requirement_version,
        requirements=requirements,
        document_index=document_index,
        chunks=chunks,
    )


async def _embed_queries(
    provider: EmbeddingProvider,
    queries: Sequence[CriterionQuery],
    *,
    batch_size: int,
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(queries), batch_size):
        batch = queries[start : start + batch_size]
        result = await provider.embed_queries([query.text for query in batch])
        if len(result) != len(batch):
            raise EmbeddingProcessingError(
                "embedding_count_mismatch",
                "The embedding provider returned an unexpected vector count",
                retryable=True,
            )
        vectors.extend(result)
    return vectors


def _where_filter(context: RetrievalContext) -> dict[str, object]:
    return {
        "$and": [
            {"organization_id": {"$eq": context.vacancy.organization_id}},
            {"candidate_id": {"$eq": context.candidate.id}},
            {"document_id": {"$eq": context.document.id}},
            {"document_generation": {"$eq": context.document_index.generation}},
            {"document_index_id": {"$eq": context.document_index.id}},
        ]
    }


def _validate_dense_hits(
    context: RetrievalContext,
    hits: Sequence[VectorSearchHit],
) -> list[DenseHit]:
    chunks = {chunk.id: chunk for chunk in context.chunks}
    expected_metadata = {
        "organization_id": context.vacancy.organization_id,
        "candidate_id": context.candidate.id,
        "document_id": context.document.id,
        "document_version": context.document.document_version,
        "document_generation": context.document_index.generation,
        "document_index_id": context.document_index.id,
        "index_version": context.document_index.index_version,
        "embedding_provider": context.document_index.embedding_provider,
        "embedding_model": context.document_index.embedding_model,
    }
    output: list[DenseHit] = []
    seen: set[int] = set()
    for hit in hits:
        chunk_id = hit.metadata.get("chunk_id")
        if not isinstance(chunk_id, int) or isinstance(chunk_id, bool):
            raise RetrievalProcessingError(
                "vector_store_isolation_violation",
                "The vector index failed canonical evidence validation",
                retryable=False,
            )
        chunk = chunks.get(chunk_id)
        metadata_valid = all(hit.metadata.get(key) == value for key, value in expected_metadata.items())
        if (
            chunk is None
            or chunk_id in seen
            or not metadata_valid
            or hit.id != chunk.vector_store_id
            or hit.metadata.get("content_hash") != chunk.content_hash
            or hit.document != chunk.content
        ):
            raise RetrievalProcessingError(
                "vector_store_isolation_violation",
                "The vector index failed canonical evidence validation",
                retryable=False,
            )
        seen.add(chunk_id)
        output.append(DenseHit(chunk_id=chunk_id, score=max(0.0, min(1.0, 1.0 - hit.distance))))
    return output


def _criterion_response(
    query: CriterionQuery,
    context: RetrievalContext,
    dense_hits: Sequence[VectorSearchHit],
    settings: Settings,
    top_k: int,
) -> CriterionEvidence:
    chunks = {chunk.id: chunk for chunk in context.chunks}
    dense = _validate_dense_hits(context, dense_hits)
    keywords = keyword_search(
        context.chunks,
        query,
        limit=settings.retrieval_keyword_candidates,
    )
    merged = merge_results(chunks, dense, keywords, rrf_k=settings.retrieval_rrf_k)
    ranked = rerank_results(
        merged,
        preferred_sections=query.preferred_sections,
        settings=settings,
        top_k=top_k,
    )
    evidence = [
        RetrievedEvidence(
            document_chunk_id=hit.chunk.id,
            page=hit.chunk.page_number,
            end_page=hit.chunk.end_page_number or hit.chunk.page_number,
            section=hit.chunk.section,
            chunk_type=hit.chunk.chunk_type,
            text=hit.chunk.content,
            matched_by=list(hit.matched_by),
            dense_score=round(hit.dense_score, 6) if hit.dense_score is not None else None,
            keyword_score=round(hit.keyword_score, 6) if hit.keyword_score is not None else None,
            retrieval_score=round(hit.retrieval_score, 6),
            reranker_score=round(hit.reranker_score, 6),
            evidence_strength=hit.evidence_strength,
        )
        for hit in ranked
    ]
    return CriterionEvidence(
        requirement_id=query.requirement_id,
        requirement_type=query.requirement_type,
        requirement_name=query.requirement_name,
        query=query.text,
        status="found" if evidence else "not_found",
        evidence=evidence,
    )


async def retrieve_candidate_evidence(
    session: AsyncSession,
    settings: Settings,
    vector_store: VectorStore,
    organization_id: int,
    vacancy_id: int,
    candidate_id: int,
    payload: EvidenceRetrievalRequest,
    *,
    provider_factory: ProviderFactory = _default_provider_factory,
    snapshot: RetrievalSnapshot | None = None,
) -> EvidenceRetrievalResponse:
    top_k = payload.top_k or settings.retrieval_default_top_k
    if top_k > settings.retrieval_max_top_k:
        raise RetrievalSelectionError(
            f"top_k must not exceed the configured limit of {settings.retrieval_max_top_k}"
        )
    started = time.perf_counter()
    context = await _load_context(
        session,
        organization_id,
        vacancy_id,
        candidate_id,
        payload,
        snapshot,
    )
    if context.document_index.vector_store_provider != vector_store.provider_name:
        raise RetrievalProcessingError(
            "vector_store_provider_unsupported",
            "The indexed vector store provider is not supported",
            retryable=False,
        )
    queries = [
        generate_criterion_query(requirement, query_version=settings.retrieval_query_version)
        for requirement in context.requirements
    ]
    provider = provider_factory(
        settings,
        context.document_index.embedding_provider,
        context.document_index.embedding_model,
    )
    try:
        embeddings = await _embed_queries(
            provider,
            queries,
            batch_size=settings.embedding_batch_size,
        )
        expected_dimension = context.document_index.embedding_dimension
        if any(len(vector) != expected_dimension for vector in embeddings):
            raise RetrievalProcessingError(
                "retrieval_embedding_dimension_mismatch",
                "The query embedding is incompatible with the active document index",
                retryable=False,
            )
        dense_groups = await vector_store.query(
            context.document_index.collection_name,
            embeddings,
            n_results=min(settings.retrieval_dense_candidates, len(context.chunks)),
            where=_where_filter(context),
        )
    finally:
        await provider.aclose()
    if len(dense_groups) != len(queries):
        raise RetrievalProcessingError(
            "vector_store_response_invalid",
            "The vector store returned an invalid search response",
            retryable=True,
        )

    criteria = [
        _criterion_response(query, context, hits, settings, top_k)
        for query, hits in zip(queries, dense_groups, strict=True)
    ]
    logger.info(
        "candidate_evidence_retrieved",
        extra={
            "component": "retrieval",
            "organization_id": organization_id,
            "vacancy_id": vacancy_id,
            "candidate_id": candidate_id,
            "document_id": context.document.id,
            "document_index_id": context.document_index.id,
            "requirement_count": len(criteria),
            "evidence_count": sum(len(item.evidence) for item in criteria),
            "not_found_count": sum(item.status == "not_found" for item in criteria),
            "retrieval_version": settings.retrieval_version,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        },
    )
    return EvidenceRetrievalResponse(
        vacancy_id=vacancy_id,
        candidate_id=candidate_id,
        document_id=context.document.id,
        document_version=context.document.document_version,
        document_generation=context.document_index.generation,
        document_index_id=context.document_index.id,
        index_version=context.document_index.index_version,
        indexing_version=context.document_index.indexing_version,
        chunking_version=context.document_index.chunking_version,
        requirement_version_id=context.requirement_version.id,
        requirement_version=context.requirement_version.version_number,
        retrieval_version=settings.retrieval_version,
        query_version=settings.retrieval_query_version,
        reranker_version=settings.retrieval_reranker_version,
        embedding_provider=context.document_index.embedding_provider,
        embedding_model=context.document_index.embedding_model,
        criteria=criteria,
    )
