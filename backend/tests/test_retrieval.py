import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.core.dependencies import (
    get_app_settings,
    get_required_db_session,
    get_vector_store_adapter,
)
from app.core.settings import Settings
from app.main import app
from app.models.candidate import Candidate, CandidateDocument
from app.models.indexing import DocumentChunk, DocumentIndex
from app.models.vacancy import Vacancy, VacancyRequirement, VacancyRequirementVersion
from app.modules.embeddings.providers import OpenRouterEmbeddingProvider
from app.modules.indexing.vector_store import (
    ChromaVectorStore,
    VectorSearchHit,
    VectorStoreProcessingError,
)
from app.modules.retrieval import router as retrieval_router
from app.modules.retrieval import service as retrieval_service
from app.modules.retrieval.keyword import KeywordHit, keyword_search, tokenize
from app.modules.retrieval.query_generation import generate_criterion_query
from app.modules.retrieval.reranking import DenseHit, merge_results, rerank_results
from app.modules.retrieval.schemas import EvidenceRetrievalRequest
from app.modules.retrieval.service import (
    RetrievalContext,
    RetrievalProcessingError,
    RetrievalSnapshot,
    RetrievalStateError,
)


def _requirement(
    requirement_id: int,
    name: str,
    *,
    requirement_type: str = "skill",
    minimum_value: Decimal | None = None,
    unit: str | None = None,
) -> VacancyRequirement:
    return VacancyRequirement(
        id=requirement_id,
        organization_id=2,
        version_id=20,
        requirement_type=requirement_type,
        name=name,
        canonical_name=name,
        description=f"Production evidence for {name}",
        is_required=True,
        weight=Decimal(50),
        minimum_value=minimum_value,
        unit=unit,
        evidence=None,
        metadata_json={},
        created_at=datetime.now(UTC),
    )


def _chunk(
    chunk_id: int,
    chunk_index: int,
    content: str,
    *,
    section: str,
    page: int,
) -> DocumentChunk:
    return DocumentChunk(
        id=chunk_id,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        document_index_id=70,
        generation=1,
        chunk_type=section,
        section=section,
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        page_number=page,
        end_page_number=page,
        chunk_index=chunk_index,
        chunking_version="cv-section-v1",
        embedding_provider="openrouter",
        embedding_model="persisted-model",
        vector_store_id=f"idx-70-chunk-{chunk_id}",
        metadata_json={},
        created_at=datetime.now(UTC),
    )


def _context(requirements: list[VacancyRequirement] | None = None) -> RetrievalContext:
    now = datetime.now(UTC)
    selected_requirements = requirements or [_requirement(30, "FastAPI")]
    vacancy = Vacancy(
        id=1,
        organization_id=2,
        title="Backend Engineer",
        description="Build APIs",
        status="published",
        requirement_schema_version="vacancy-requirements-v1",
        active_requirement_version=1,
        created_at=now,
        updated_at=now,
    )
    candidate = Candidate(
        id=5,
        organization_id=2,
        display_name="Candidate",
        status="active",
        created_at=now,
        updated_at=now,
    )
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=100,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="private/candidate.pdf",
        document_version=2,
        processing_status="ready",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    version = VacancyRequirementVersion(
        id=20,
        organization_id=2,
        vacancy_id=1,
        version_number=1,
        status="published",
        source_type="manual",
        schema_version="vacancy-requirements-v1",
        created_at=now,
        updated_at=now,
    )
    version.requirements = selected_requirements
    vacancy.requirement_versions = [version]
    chunks = (
        _chunk(
            80,
            0,
            "Built production REST APIs using Python and FastAPI.",
            section="skills",
            page=1,
        ),
        _chunk(
            81,
            1,
            "Backend Engineer for three years, deploying services with Docker.",
            section="experience",
            page=2,
        ),
    )
    document_index = DocumentIndex(
        id=70,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        parsed_document_id=40,
        candidate_profile_id=50,
        generation=1,
        index_version=3,
        status="active",
        indexing_version="candidate-index-v1",
        chunking_version="cv-section-v1",
        embedding_provider="openrouter",
        embedding_model="persisted-model",
        embedding_dimension=2,
        vector_store_provider="chroma",
        collection_name="private-collection",
        expected_chunk_count=2,
        indexed_chunk_count=2,
        created_at=now,
        updated_at=now,
    )
    return RetrievalContext(
        vacancy=vacancy,
        candidate=candidate,
        document=document,
        requirement_version=version,
        requirements=tuple(selected_requirements),
        document_index=document_index,
        chunks=chunks,
    )


def _vector_hit(
    context: RetrievalContext, chunk: DocumentChunk, distance: float
) -> VectorSearchHit:
    return VectorSearchHit(
        id=chunk.vector_store_id or "",
        document=chunk.content,
        distance=distance,
        metadata={
            "organization_id": context.vacancy.organization_id,
            "candidate_id": context.candidate.id,
            "document_id": context.document.id,
            "document_version": context.document.document_version,
            "document_generation": context.document.processing_generation,
            "document_index_id": context.document_index.id,
            "index_version": context.document_index.index_version,
            "embedding_provider": context.document_index.embedding_provider,
            "embedding_model": context.document_index.embedding_model,
            "chunk_id": chunk.id,
            "content_hash": chunk.content_hash,
        },
    )


def test_criterion_queries_are_separate_versioned_and_type_specific() -> None:
    skill = generate_criterion_query(
        _requirement(30, "FastAPI"),
        query_version="criterion-query-v1",
    )
    experience = generate_criterion_query(
        _requirement(
            31,
            "backend development",
            requirement_type="experience",
            minimum_value=Decimal(2),
            unit="years",
        ),
        query_version="criterion-query-v1",
    )

    assert skill.requirement_id == 30
    assert "professional usage of FastAPI" in skill.text
    assert skill.exact_phrases == ("fastapi",)
    assert "skills" in skill.preferred_sections
    assert "at least 2 years" in experience.text
    assert experience.text != skill.text


def test_education_and_achievement_queries_include_equivalent_evidence_sections() -> (
    None
):
    education = generate_criterion_query(
        _requirement(
            32, "Computer Science or equivalent", requirement_type="education"
        ),
        query_version="criterion-query-v2",
    )
    achievement = generate_criterion_query(
        _requirement(33, "API performance impact", requirement_type="achievement"),
        query_version="criterion-query-v2",
    )

    assert {"education", "certifications", "projects", "experience"}.issubset(
        education.preferred_sections
    )
    assert "equivalent qualification" in education.text
    assert {"achievements", "experience", "projects"}.issubset(
        achievement.preferred_sections
    )
    assert "demonstrated impact" in achievement.text


def test_domain_query_searches_conceptually_equivalent_business_processes() -> None:
    domain = generate_criterion_query(
        _requirement(34, "ERP", requirement_type="domain_knowledge"),
        query_version="criterion-query-v3",
    )

    assert "conceptually equivalent" in domain.text
    assert "business processes and workflows" in domain.text
    assert {"experience", "projects", "summary"}.issubset(domain.preferred_sections)


def test_keyword_tokenization_preserves_technical_terms_and_exact_match_ranks_first() -> (
    None
):
    assert tokenize("C++ C# Node.js ASP.NET PostgreSQL") == [
        "c++",
        "c#",
        "node.js",
        "asp.net",
        "postgresql",
    ]
    context = _context()
    query = generate_criterion_query(
        context.requirements[0], query_version="criterion-query-v1"
    )

    hits = keyword_search(context.chunks, query, limit=5)

    assert hits[0].chunk_id == 80
    assert hits[0].score == pytest.approx(1.0)
    assert all(0 < hit.score <= 1 for hit in hits)


def test_keyword_exact_match_respects_token_boundaries() -> None:
    requirement = _requirement(30, "Java")
    query = generate_criterion_query(requirement, query_version="criterion-query-v1")
    javascript = _chunk(
        90,
        0,
        "Built frontend applications with JavaScript.",
        section="skills",
        page=1,
    )

    assert keyword_search([javascript], query, limit=5) == []


def test_retrieval_settings_require_ordered_thresholds_and_top_k() -> None:
    with pytest.raises(ValidationError, match="thresholds must be ordered"):
        Settings(retrieval_min_score=0.8, retrieval_moderate_score=0.4)
    with pytest.raises(ValidationError, match="default top_k"):
        Settings(retrieval_default_top_k=10, retrieval_max_top_k=5)


def test_merge_deduplicates_strategies_and_reranker_is_deterministic() -> None:
    context = _context()
    chunks = {chunk.id: chunk for chunk in context.chunks}
    merged = merge_results(
        chunks,
        [DenseHit(80, 0.9), DenseHit(81, 0.5)],
        [KeywordHit(80, 1.0)],
        rrf_k=60,
    )
    ranked = rerank_results(
        merged,
        preferred_sections=frozenset({"skills"}),
        settings=Settings(),
        top_k=5,
    )

    assert len(merged) == 2
    assert ranked[0].chunk.id == 80
    assert ranked[0].matched_by == ("dense", "keyword")
    assert ranked[0].evidence_strength == 3
    assert ranked[0].reranker_score == pytest.approx(0.955)


@pytest.mark.asyncio
async def test_openrouter_batches_search_query_embeddings() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenRouterEmbeddingProvider(
        Settings(
            openrouter_api_key="server-only",
            embedding_max_retries=0,
            embedding_input_type_enabled=True,
        ),
        client,
    )
    vectors = await provider.embed_queries(["FastAPI", "Docker"])
    await client.aclose()

    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert json.loads(requests[0].content)["input_type"] == "search_query"


@pytest.mark.asyncio
async def test_openrouter_omits_optional_input_type_for_default_nemotron_route() -> (
    None
):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenRouterEmbeddingProvider(
        Settings(
            openrouter_api_key="server-only",
            embedding_max_retries=0,
            embedding_input_type_enabled=False,
        ),
        client,
    )
    await provider.embed_query("FastAPI")
    await client.aclose()

    assert "input_type" not in json.loads(requests[0].content)


@pytest.mark.asyncio
async def test_chroma_query_applies_filters_and_validates_nested_response() -> None:
    class Collection:
        def __init__(self) -> None:
            self.query_arguments: dict[str, Any] = {}

        def query(self, **kwargs: Any) -> dict[str, Any]:
            self.query_arguments = kwargs
            return {
                "ids": [["vector-1"]],
                "documents": [["canonical evidence"]],
                "metadatas": [[{"organization_id": 2, "chunk_id": 80}]],
                "distances": [[0.125]],
            }

    class Client:
        def __init__(self) -> None:
            self.collection = Collection()

        def get_or_create_collection(self, **_kwargs: Any) -> Collection:
            return self.collection

    client = Client()
    store = ChromaVectorStore(Settings(), client)
    where = {"$and": [{"organization_id": {"$eq": 2}}, {"candidate_id": {"$eq": 5}}]}
    groups = await store.query(
        "candidate_cv_chunks_v1",
        [[1.0, 0.0]],
        n_results=5,
        where=where,
    )

    assert groups[0][0].distance == pytest.approx(0.125)
    assert client.collection.query_arguments["where"] == where
    assert client.collection.query_arguments["include"] == [
        "documents",
        "metadatas",
        "distances",
    ]


@pytest.mark.asyncio
async def test_chroma_query_rejects_malformed_response_safely() -> None:
    class Collection:
        def query(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "ids": [["id"]],
                "documents": None,
                "metadatas": [[]],
                "distances": [[]],
            }

    class Client:
        def get_or_create_collection(self, **_kwargs: Any) -> Collection:
            return Collection()

    store = ChromaVectorStore(Settings(), Client())
    with pytest.raises(VectorStoreProcessingError) as caught:
        await store.query("collection", [[1.0]], n_results=1, where={})

    assert caught.value.code == "vector_store_response_invalid"
    assert "None" not in caught.value.safe_message


@pytest.mark.asyncio
async def test_context_loader_builds_scoped_queries_for_every_canonical_record() -> (
    None
):
    context = _context()

    class Session:
        def __init__(self) -> None:
            self.scalar_results = [
                context.vacancy,
                context.candidate,
                context.document,
                context.document_index,
            ]
            self.statements: list[Any] = []

        async def scalar(self, statement: Any) -> Any:
            self.statements.append(statement)
            return self.scalar_results.pop(0)

        async def scalars(self, statement: Any) -> list[DocumentChunk]:
            self.statements.append(statement)
            return list(context.chunks)

    session = Session()
    loaded = await retrieval_service._load_context(
        session,  # type: ignore[arg-type]
        2,
        1,
        5,
        EvidenceRetrievalRequest(document_id=10, requirement_ids=[30]),
    )

    sql = "\n".join(str(statement) for statement in session.statements)
    assert loaded.document_index.id == 70
    assert [item.id for item in loaded.requirements] == [30]
    assert "vacancies.organization_id" in sql
    assert "candidates.organization_id" in sql
    assert "candidate_documents.organization_id" in sql
    assert "candidate_documents.candidate_id" in sql
    assert "document_indexes.organization_id" in sql
    assert "document_indexes.candidate_id" in sql
    assert "document_chunks.organization_id" in sql
    assert "document_chunks.candidate_id" in sql
    assert "document_chunks.document_index_id" in sql


@pytest.mark.asyncio
async def test_context_loader_can_replay_an_archived_immutable_snapshot() -> None:
    context = _context()
    context.vacancy.active_requirement_version = 2
    context.requirement_version.status = "archived"
    context.document.processing_status = "queued"
    context.document.processing_generation = 2
    context.document_index.status = "superseded"

    class Session:
        def __init__(self) -> None:
            self.scalar_results = [
                context.vacancy,
                context.candidate,
                context.document,
                context.document_index,
            ]
            self.statements: list[Any] = []

        async def scalar(self, statement: Any) -> Any:
            self.statements.append(statement)
            return self.scalar_results.pop(0)

        async def scalars(self, statement: Any) -> list[DocumentChunk]:
            self.statements.append(statement)
            return list(context.chunks)

    session = Session()
    loaded = await retrieval_service._load_context(
        session,  # type: ignore[arg-type]
        2,
        1,
        5,
        EvidenceRetrievalRequest(document_id=10),
        RetrievalSnapshot(requirement_version_id=20, document_index_id=70),
    )

    sql = "\n".join(str(statement) for statement in session.statements)
    assert loaded.requirement_version.id == 20
    assert loaded.requirement_version.status == "archived"
    assert loaded.document_index.id == 70
    assert "document_indexes.id" in sql
    assert "document_chunks.generation" in sql


@pytest.mark.asyncio
async def test_retrieval_uses_persisted_model_strict_filters_and_canonical_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requirements = [
        _requirement(30, "FastAPI"),
        _requirement(31, "Docker", requirement_type="skill"),
    ]
    context = _context(requirements)

    async def load_context(*_args: Any, **_kwargs: Any) -> RetrievalContext:
        return context

    monkeypatch.setattr(retrieval_service, "_load_context", load_context)
    provider_arguments: list[tuple[str, str]] = []

    class Provider:
        provider_name = "openrouter"
        model_name = "persisted-model"

        def __init__(self) -> None:
            self.closed = False

        async def embed_documents(self, _texts: list[str]) -> list[list[float]]:
            return []

        async def embed_query(self, _text: str) -> list[float]:
            return [1.0, 0.0]

        async def embed_queries(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        async def aclose(self) -> None:
            self.closed = True

    provider = Provider()

    def provider_factory(
        _settings: Settings, provider_name: str, model_name: str
    ) -> Provider:
        provider_arguments.append((provider_name, model_name))
        return provider

    class Store:
        provider_name = "chroma"

        def __init__(self) -> None:
            self.where: dict[str, Any] = {}
            self.collection_name = ""

        async def query(
            self,
            collection_name: str,
            query_embeddings: list[list[float]],
            *,
            n_results: int,
            where: dict[str, Any],
        ) -> list[list[VectorSearchHit]]:
            assert len(query_embeddings) == 2
            assert n_results == 2
            self.where = where
            self.collection_name = collection_name
            return [
                [_vector_hit(context, context.chunks[0], 0.1)],
                [_vector_hit(context, context.chunks[1], 0.15)],
            ]

    store = Store()
    response = await retrieval_service.retrieve_candidate_evidence(
        object(),  # type: ignore[arg-type]
        Settings(),
        store,  # type: ignore[arg-type]
        2,
        1,
        5,
        EvidenceRetrievalRequest(document_id=10, top_k=3),
        provider_factory=provider_factory,  # type: ignore[arg-type]
    )

    assert provider_arguments == [("openrouter", "persisted-model")]
    assert provider.closed is True
    assert store.collection_name == "private-collection"
    filters = store.where["$and"]
    assert {next(iter(item)): next(iter(item.values()))["$eq"] for item in filters} == {
        "organization_id": 2,
        "candidate_id": 5,
        "document_id": 10,
        "document_generation": 1,
        "document_index_id": 70,
    }
    assert [criterion.status for criterion in response.criteria] == ["found", "found"]
    assert response.document_version == 2
    assert response.indexing_version == "candidate-index-v1"
    assert response.chunking_version == "cv-section-v1"
    assert response.criteria[0].evidence[0].document_chunk_id == 80
    assert response.criteria[0].evidence[0].text == context.chunks[0].content
    serialized = response.model_dump_json()
    assert "private-collection" not in serialized
    assert "idx-70-chunk" not in serialized
    assert "content_hash" not in serialized


@pytest.mark.asyncio
async def test_retrieval_returns_explicit_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context([_requirement(30, "Kubernetes")])

    async def load_context(*_args: Any, **_kwargs: Any) -> RetrievalContext:
        return context

    monkeypatch.setattr(retrieval_service, "_load_context", load_context)

    class Provider:
        provider_name = "openrouter"
        model_name = "persisted-model"

        async def embed_queries(self, _texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0]]

        async def aclose(self) -> None:
            return None

    class Store:
        provider_name = "chroma"

        async def query(
            self, *_args: Any, **_kwargs: Any
        ) -> list[list[VectorSearchHit]]:
            return [[]]

    response = await retrieval_service.retrieve_candidate_evidence(
        object(),  # type: ignore[arg-type]
        Settings(),
        Store(),  # type: ignore[arg-type]
        2,
        1,
        5,
        EvidenceRetrievalRequest(document_id=10),
        provider_factory=lambda *_args: Provider(),  # type: ignore[arg-type]
    )

    assert response.criteria[0].status == "not_found"
    assert response.criteria[0].evidence == []


@pytest.mark.asyncio
async def test_retrieval_fails_closed_on_cross_candidate_vector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context()

    async def load_context(*_args: Any, **_kwargs: Any) -> RetrievalContext:
        return context

    monkeypatch.setattr(retrieval_service, "_load_context", load_context)
    leaked_hit = _vector_hit(context, context.chunks[0], 0.1)
    leaked_hit.metadata["candidate_id"] = 999

    class Provider:
        provider_name = "openrouter"
        model_name = "persisted-model"

        async def embed_queries(self, _texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0]]

        async def aclose(self) -> None:
            return None

    class Store:
        provider_name = "chroma"

        async def query(
            self, *_args: Any, **_kwargs: Any
        ) -> list[list[VectorSearchHit]]:
            return [[leaked_hit]]

    with pytest.raises(RetrievalProcessingError) as caught:
        await retrieval_service.retrieve_candidate_evidence(
            object(),  # type: ignore[arg-type]
            Settings(),
            Store(),  # type: ignore[arg-type]
            2,
            1,
            5,
            EvidenceRetrievalRequest(document_id=10),
            provider_factory=lambda *_args: Provider(),  # type: ignore[arg-type]
        )

    assert caught.value.code == "vector_store_isolation_violation"
    assert "999" not in caught.value.safe_message


@pytest.mark.asyncio
async def test_retrieval_closes_provider_on_dimension_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context()

    async def load_context(*_args: Any, **_kwargs: Any) -> RetrievalContext:
        return context

    monkeypatch.setattr(retrieval_service, "_load_context", load_context)

    class Provider:
        provider_name = "openrouter"
        model_name = "persisted-model"

        def __init__(self) -> None:
            self.closed = False

        async def embed_queries(self, _texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0]]

        async def aclose(self) -> None:
            self.closed = True

    provider = Provider()

    class Store:
        provider_name = "chroma"

        async def query(
            self, *_args: Any, **_kwargs: Any
        ) -> list[list[VectorSearchHit]]:
            raise AssertionError("vector query must not run")

    with pytest.raises(RetrievalProcessingError) as caught:
        await retrieval_service.retrieve_candidate_evidence(
            object(),  # type: ignore[arg-type]
            Settings(),
            Store(),  # type: ignore[arg-type]
            2,
            1,
            5,
            EvidenceRetrievalRequest(document_id=10),
            provider_factory=lambda *_args: provider,  # type: ignore[arg-type]
        )

    assert caught.value.code == "retrieval_embedding_dimension_mismatch"
    assert provider.closed is True


@pytest.mark.asyncio
async def test_retrieval_api_maps_state_failures_to_controlled_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_session() -> Any:
        yield object()

    async def fake_settings() -> Settings:
        return Settings()

    class Store:
        provider_name = "chroma"

    async def fake_store() -> Store:
        return Store()

    async def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise RetrievalStateError(
            "candidate_document_not_ready",
            "The selected candidate document is not ready for retrieval",
        )

    monkeypatch.setattr(retrieval_router, "retrieve_candidate_evidence", fail)
    app.dependency_overrides[get_required_db_session] = fake_session
    app.dependency_overrides[get_app_settings] = fake_settings
    app.dependency_overrides[get_vector_store_adapter] = fake_store
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            response = await client.post(
                "/api/v1/vacancies/1/candidates/5/evidence",
                headers={"X-Organization-Id": "2"},
                json={"document_id": 10},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "candidate_document_not_ready",
        "message": "The selected candidate document is not ready for retrieval",
    }
