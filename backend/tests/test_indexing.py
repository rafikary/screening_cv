import math
from datetime import UTC, datetime
from typing import Any, cast

import httpx
import pytest
from sqlalchemy import Table

from app.core.settings import Settings
from app.models.audit import AuditLog
from app.models.candidate import CandidateDocument, DocumentProcessingJob
from app.models.indexing import DocumentChunk, DocumentIndex
from app.models.parsing import (
    CandidateExperience,
    CandidateProfile,
    CandidateSkill,
    ParsedDocument,
)
from app.modules.chunking.service import (
    ChonkieSectionSplitter,
    SplitChunk,
    build_candidate_chunks,
)
from app.modules.embeddings.providers import (
    EmbeddingProcessingError,
    OpenRouterEmbeddingProvider,
    validated_vectors,
)
from app.modules.indexing import service as indexing_service
from app.modules.indexing.service import (
    IndexChunk,
    IndexContext,
    IndexingProcessingError,
    IndexingRequest,
    index_document,
)
from app.modules.indexing.vector_store import ChromaVectorStore, VectorRecord
from app.modules.parsing.schemas import DetectedSection


def _parsed_profile() -> tuple[ParsedDocument, CandidateProfile]:
    now = datetime.now(UTC)
    sections = [
        DetectedSection(
            name="personal_information",
            heading="Personal Information",
            start_page=1,
            end_page=1,
            content="Email: private@example.com\nGender: Female",
        ),
        DetectedSection(
            name="summary",
            heading="Summary",
            start_page=1,
            end_page=1,
            content="Backend engineer focused on reliable APIs.",
        ),
        DetectedSection(
            name="skills",
            heading="Skills",
            start_page=1,
            end_page=1,
            content="Python and FastAPI",
        ),
        DetectedSection(
            name="experience",
            heading="Experience",
            start_page=2,
            end_page=2,
            content="Backend Engineer at Company A",
        ),
        DetectedSection(
            name="projects",
            heading="Projects",
            start_page=2,
            end_page=3,
            content=("<!-- page:2 -->\nBuilt an internal platform. " * 5)
            + ("<!-- page:3 -->\nImproved retrieval quality. " * 5),
        ),
    ]
    parsed = ParsedDocument(
        id=30,
        organization_id=2,
        document_id=10,
        generation=1,
        normalized_text="normalized",
        pages_json=[],
        sections_json=[section.model_dump(mode="json") for section in sections],
        parse_metadata_json={},
        quality_signals_json={},
        parse_quality_score=90,
        schema_version="candidate-parse-v1",
        quality_version="parse-quality-v1",
        parser_provider="llamaparse",
        parser_version="agentic:latest",
        created_at=now,
    )
    profile = CandidateProfile(
        id=40,
        organization_id=2,
        candidate_id=5,
        source_document_id=10,
        parsed_document_id=30,
        generation=1,
        summary="Backend engineer",
        total_experience_months=18,
        profile_schema_version="candidate-profile-v1",
        extraction_provider="openai",
        extraction_model="gpt-5.6-terra",
        extraction_prompt_version="candidate-profile-openai-v1",
        extraction_quality_score=90,
        manual_review_reasons_json=[],
        created_at=now,
        updated_at=now,
    )
    profile.parsed_document = parsed
    profile.experiences = [
        CandidateExperience(
            id=50,
            organization_id=2,
            candidate_profile_id=40,
            company="Company A",
            position="Backend Engineer",
            start_date="2023-01",
            end_date="2024-06",
            is_current=False,
            dates_ambiguous=False,
            description="Built production APIs.",
            source_page=2,
            source_text="Backend Engineer at Company A",
            created_at=now,
        )
    ]
    profile.skills = [
        CandidateSkill(
            id=60,
            organization_id=2,
            candidate_profile_id=40,
            name="FastAPI",
            canonical_name="FastAPI",
            evidence_level=4,
            experience_months=18,
            source_section="experience",
            source_page=2,
            source_text="Built production APIs with FastAPI.",
            created_at=now,
        )
    ]
    return parsed, profile


def test_section_aware_chunks_preserve_evidence_and_only_split_oversized_sections() -> (
    None
):
    parsed, profile = _parsed_profile()

    class Splitter:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def split(self, text: str) -> list[SplitChunk]:
            self.calls.append(text)
            midpoint = len(text) // 2
            return [
                SplitChunk(text=text[:midpoint], start_index=0, end_index=midpoint),
                SplitChunk(
                    text=text[midpoint:], start_index=midpoint, end_index=len(text)
                ),
            ]

    splitter = Splitter()
    chunks = build_candidate_chunks(
        parsed,
        profile,
        splitter=splitter,
        oversized_section_chars=120,
    )

    assert [chunk.chunk_type for chunk in chunks] == [
        "work_experience",
        "skills",
        "summary",
        "projects",
        "projects",
    ]
    assert len(splitter.calls) == 1
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))
    assert chunks[0].page_number == 2
    assert chunks[-1].page_number in {2, 3}
    assert all(len(chunk.content_hash) == 64 for chunk in chunks)
    combined = " ".join(chunk.content for chunk in chunks)
    assert "private@example.com" not in combined
    assert "Gender: Female" not in combined
    assert "Backend Engineer at Company A" in combined
    assert "FastAPI" in combined


def test_chonkie_recursive_splitter_is_used_for_long_structured_text() -> None:
    splitter = ChonkieSectionSplitter(chunk_size=120)
    chunks = splitter.split(
        ("One evidence sentence. Another evidence sentence.\n\n" * 20).strip()
    )

    assert len(chunks) > 1
    assert chunks[0].start_index == 0
    assert all(chunk.text.strip() for chunk in chunks)


@pytest.mark.asyncio
async def test_openrouter_embeddings_preserve_batch_order_and_normalize_vectors() -> (
    None
):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "model": "nvidia/nemotron-3-embed-1b:free",
                "data": [
                    {"index": 1, "embedding": [0.0, 5.0]},
                    {"index": 0, "embedding": [3.0, 4.0]},
                ],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenRouterEmbeddingProvider(
        Settings(
            openrouter_api_key="server-only-secret",
            embedding_max_retries=0,
            embedding_input_type_enabled=True,
        ),
        client,
    )
    vectors = await provider.embed_documents(["first", "second"])
    await client.aclose()

    assert vectors[0] == pytest.approx([0.6, 0.8])
    assert vectors[1] == pytest.approx([0.0, 1.0])
    assert all(
        math.isclose(math.sqrt(sum(value * value for value in vector)), 1.0)
        for vector in vectors
    )
    assert requests[0].url.path == "/api/v1/embeddings"
    assert requests[0].headers["authorization"] == "Bearer server-only-secret"
    assert '"input_type":"search_document"' in requests[0].content.decode()


@pytest.mark.asyncio
async def test_openrouter_auth_error_is_safe_and_nonretryable() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(401, json={"error": {"message": "raw"}})
        )
    )
    provider = OpenRouterEmbeddingProvider(
        Settings(openrouter_api_key="secret", embedding_max_retries=0),
        client,
    )

    with pytest.raises(EmbeddingProcessingError) as caught:
        await provider.embed_query("query")
    await client.aclose()

    assert caught.value.code == "embedding_authentication_failed"
    assert caught.value.retryable is False
    assert "raw" not in str(caught.value)


def test_embedding_validation_rejects_inconsistent_and_nonfinite_vectors() -> None:
    with pytest.raises(EmbeddingProcessingError, match="dimensions"):
        validated_vectors([[1.0, 2.0], [1.0]], expected_count=2, normalize=True)
    with pytest.raises(EmbeddingProcessingError, match="non-finite"):
        validated_vectors([[float("nan")]], expected_count=1, normalize=True)


@pytest.mark.asyncio
async def test_chroma_adapter_uses_cosine_idempotent_upsert_and_delete() -> None:
    class Collection:
        def __init__(self) -> None:
            self.ids = {"existing"}
            self.upserts: list[dict[str, Any]] = []
            self.deletes: list[list[str]] = []

        def get(self, *, ids: list[str], include: list[str]) -> dict[str, list[str]]:
            assert include == []
            return {"ids": [item for item in ids if item in self.ids]}

        def upsert(self, **kwargs: Any) -> None:
            self.upserts.append(kwargs)
            self.ids.update(kwargs["ids"])

        def delete(self, *, ids: list[str]) -> None:
            self.deletes.append(ids)
            self.ids.difference_update(ids)

    class Client:
        def __init__(self) -> None:
            self.collection = Collection()
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def get_or_create_collection(
            self, *, name: str, configuration: dict[str, Any]
        ) -> Collection:
            self.calls.append((name, configuration))
            return self.collection

    client = Client()
    store = ChromaVectorStore(Settings(), client)
    assert await store.existing_ids("candidate_cv_chunks_v1", ["existing", "new"]) == {
        "existing"
    }
    record = VectorRecord(
        id="new",
        embedding=[0.1, 0.2],
        document="evidence",
        metadata={"organization_id": 2, "candidate_id": 5},
    )
    await store.upsert("candidate_cv_chunks_v1", [record])
    assert await store.validate("candidate_cv_chunks_v1", ["existing", "new"])
    await store.delete("candidate_cv_chunks_v1", ["new"])

    assert client.calls[0] == ("candidate_cv_chunks_v1", {"hnsw": {"space": "cosine"}})
    assert client.collection.upserts[0]["ids"] == ["new"]
    assert client.collection.deletes == [["new"]]


def _index_context() -> IndexContext:
    return IndexContext(
        id=70,
        index_version=2,
        status="building",
        collection_name="candidate_cv_chunks_v1",
        embedding_dimension=None,
        chunks=[
            IndexChunk(
                id=80 + index,
                chunk_index=index,
                chunk_type="skills",
                section="skills",
                content=f"Evidence {index}",
                content_hash=str(index) * 64,
                page_number=index + 1,
                end_page_number=index + 1,
                vector_store_id=None,
            )
            for index in range(3)
        ],
    )


@pytest.mark.asyncio
async def test_index_orchestration_resumes_existing_vectors_and_validates_before_activation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _index_context()
    marked: list[tuple[list[int], int | None]] = []
    activated: list[int] = []
    stages: list[tuple[str, int]] = []

    async def prepare(*_args: Any) -> IndexContext:
        return context

    async def mark(*_args: Any) -> None:
        marked.append((_args[-2], _args[-1]))

    async def activate(*_args: Any) -> None:
        activated.append(_args[-1].id)

    monkeypatch.setattr(indexing_service, "_prepare_index", prepare)
    monkeypatch.setattr(indexing_service, "_mark_indexed", mark)
    monkeypatch.setattr(indexing_service, "_activate_index", activate)

    class Provider:
        provider_name = "openrouter"
        model_name = "nvidia/nemotron-3-embed-1b:free"

        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        async def embed_documents(self, texts: list[str]) -> list[list[float]]:
            self.calls.append(texts)
            return [[1.0, 0.0] for _ in texts]

        async def embed_query(self, _text: str) -> list[float]:
            return [1.0, 0.0]

    class Store:
        provider_name = "chroma"

        def __init__(self) -> None:
            self.records: list[VectorRecord] = []

        async def existing_ids(self, _collection: str, ids: list[str]) -> set[str]:
            return {ids[0]}

        async def upsert(self, _collection: str, records: list[VectorRecord]) -> None:
            self.records.extend(records)

        async def validate(self, _collection: str, _ids: list[str]) -> bool:
            return True

        async def delete(self, _collection: str, _ids: list[str]) -> None:
            return None

    async def stage(stage_name: str, progress: int) -> None:
        stages.append((stage_name, progress))

    provider = Provider()
    store = Store()
    request = IndexingRequest(2, 5, 10, 1, 1, None)
    result = await index_document(
        object(),  # type: ignore[arg-type]
        request,
        Settings(embedding_batch_size=3),
        object(),  # type: ignore[arg-type]
        provider,  # type: ignore[arg-type]
        store,  # type: ignore[arg-type]
        stage_callback=stage,
    )

    assert result.status == "active"
    assert provider.calls == [["Evidence 1", "Evidence 2"]]
    assert len(store.records) == 2
    assert {record.metadata["organization_id"] for record in store.records} == {2}
    assert {record.metadata["candidate_id"] for record in store.records} == {5}
    assert marked == [([80, 81, 82], 2)]
    assert activated == [70]
    assert stages[0] == ("chunking", 80)
    assert stages[-1] == ("indexing", 96)


@pytest.mark.asyncio
async def test_index_orchestration_does_not_activate_failed_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _index_context()
    activated = False

    async def prepare(*_args: Any) -> IndexContext:
        return context

    async def mark(*_args: Any) -> None:
        return None

    async def activate(*_args: Any) -> None:
        nonlocal activated
        activated = True

    monkeypatch.setattr(indexing_service, "_prepare_index", prepare)
    monkeypatch.setattr(indexing_service, "_mark_indexed", mark)
    monkeypatch.setattr(indexing_service, "_activate_index", activate)

    class Provider:
        provider_name = "openrouter"
        model_name = "model"

        async def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        async def embed_query(self, _text: str) -> list[float]:
            return [1.0, 0.0]

    class Store:
        provider_name = "chroma"

        async def existing_ids(self, _collection: str, _ids: list[str]) -> set[str]:
            return set()

        async def upsert(self, _collection: str, _records: list[VectorRecord]) -> None:
            return None

        async def validate(self, _collection: str, _ids: list[str]) -> bool:
            return False

        async def delete(self, _collection: str, _ids: list[str]) -> None:
            return None

    with pytest.raises(IndexingProcessingError, match="validated"):
        await index_document(
            object(),  # type: ignore[arg-type]
            IndexingRequest(2, 5, 10, 1, 1, None),
            Settings(),
            object(),  # type: ignore[arg-type]
            Provider(),  # type: ignore[arg-type]
            Store(),  # type: ignore[arg-type]
        )

    assert activated is False


@pytest.mark.asyncio
async def test_activation_supersedes_previous_index_and_completes_job_atomically() -> (
    None
):
    now = datetime.now(UTC)
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=100,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="private/document.pdf",
        document_version=1,
        processing_status="indexing",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    job = DocumentProcessingJob(
        id=20,
        organization_id=2,
        document_id=10,
        generation=1,
        status="processing",
        progress=96,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        created_at=now,
        updated_at=now,
    )
    job.document = document
    current = DocumentIndex(
        id=70,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        parsed_document_id=30,
        candidate_profile_id=40,
        generation=1,
        index_version=2,
        status="building",
        indexing_version="candidate-index-v1",
        chunking_version="cv-section-v1",
        embedding_provider="openrouter",
        embedding_model="model",
        embedding_dimension=2,
        vector_store_provider="chroma",
        collection_name="candidate_cv_chunks_v1",
        expected_chunk_count=3,
        indexed_chunk_count=3,
        created_at=now,
        updated_at=now,
    )
    previous = DocumentIndex(
        id=69,
        organization_id=2,
        candidate_id=5,
        document_id=10,
        parsed_document_id=29,
        candidate_profile_id=39,
        generation=1,
        index_version=1,
        status="active",
        indexing_version="candidate-index-v1",
        chunking_version="cv-section-v1",
        embedding_provider="openrouter",
        embedding_model="model",
        embedding_dimension=2,
        vector_store_provider="chroma",
        collection_name="candidate_cv_chunks_v1",
        expected_chunk_count=2,
        indexed_chunk_count=2,
        activated_at=now,
        created_at=now,
        updated_at=now,
    )

    class Session:
        def __init__(self) -> None:
            self.results = [document, job, current, previous, job]
            self.added: list[Any] = []
            self.committed = False

        async def scalar(self, _statement: Any) -> Any:
            return self.results.pop(0)

        async def flush(self) -> None:
            return None

        async def commit(self) -> None:
            self.committed = True

        def add(self, item: Any) -> None:
            self.added.append(item)

    class Context:
        def __init__(self, session: Session) -> None:
            self.session = session

        async def __aenter__(self) -> Session:
            return self.session

        async def __aexit__(self, *_args: object) -> None:
            return None

    class Factory:
        def __init__(self, session: Session) -> None:
            self.session = session

        def __call__(self) -> Context:
            return Context(self.session)

    session = Session()
    request = IndexingRequest(
        organization_id=2,
        candidate_id=5,
        document_id=10,
        document_version=1,
        generation=1,
        actor_user_id=77,
        job_id=20,
        worker_id="worker-1",
    )
    await indexing_service._activate_index(
        Factory(session),  # type: ignore[arg-type]
        request,
        _index_context(),
    )

    assert current.status == "active"
    assert current.activated_at is not None
    assert previous.status == "superseded"
    assert previous.superseded_at is not None
    assert document.processing_status == "ready"
    assert job.status == "completed"
    assert job.progress == 100
    assert session.committed is True
    assert any(isinstance(item, AuditLog) for item in session.added)


def test_index_models_enforce_one_active_version_and_never_store_vectors_in_postgres() -> (
    None
):
    table = cast(Table, DocumentIndex.__table__)
    active_index = next(
        index for index in table.indexes if index.name == "ux_document_indexes_active"
    )

    assert active_index.unique is True
    assert (
        str(active_index.dialect_options["postgresql"]["where"]) == "status = 'active'"
    )
    assert "embedding" not in DocumentChunk.__table__.columns
    assert "vector_store_id" in DocumentChunk.__table__.columns
