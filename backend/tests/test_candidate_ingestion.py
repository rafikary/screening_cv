import hashlib
import io
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.settings import Settings
from app.core.supabase import SupabaseStorageError
from app.models.audit import AuditLog
from app.models.candidate import Candidate, CandidateDocument, DocumentProcessingJob
from app.models.parsing import ParsedDocument
from app.modules.candidates import service as candidate_service
from app.modules.candidates.schemas import CandidateCreate, CandidatePatch
from app.modules.candidates.service import (
    CandidateNotFoundError,
    archive_candidate,
    create_candidate,
    delete_candidate,
    get_candidate_model,
)
from app.modules.documents.queue import claim_next_job, fail_job
from app.modules.documents.service import (
    CandidateDocumentNotFoundError,
    CandidateDocumentStorageError,
    delete_candidate_document,
    get_document_model,
    upload_candidate_document,
)
from app.modules.indexing.vector_store import VectorStoreProcessingError
from app.utils.files import (
    DOCX_MIME,
    InvalidUpload,
    UploadTooLarge,
    ValidatedUpload,
    read_validated_upload,
    safe_file_name,
)


def _docx_content() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types />")
        archive.writestr("word/document.xml", "<document />")
    return buffer.getvalue()


class FakeUpload:
    def __init__(self, filename: str, content_type: str, content: bytes) -> None:
        self.filename = filename
        self.content_type = content_type
        self.file = io.BytesIO(content)

    async def read(self, size: int = -1) -> bytes:
        return self.file.read(size)


def _upload(filename: str, content_type: str, content: bytes) -> FakeUpload:
    return FakeUpload(filename, content_type, content)


@pytest.mark.asyncio
async def test_pdf_upload_is_bounded_hashed_and_normalized() -> None:
    content = b"%PDF-1.7\nmock cv content"
    upload = _upload("../Candidate CV.pdf", "application/pdf", content)

    result = await read_validated_upload(upload, max_bytes=1024, chunk_bytes=7)  # type: ignore[arg-type]

    assert result.file_name == "Candidate CV.pdf"
    assert result.mime_type == "application/pdf"
    assert result.file_size == len(content)
    assert result.file_hash == hashlib.sha256(content).hexdigest()
    assert result.content == content


@pytest.mark.asyncio
async def test_docx_requires_real_office_zip_structure() -> None:
    content = _docx_content()
    valid = await read_validated_upload(
        _upload("candidate.docx", DOCX_MIME, content),  # type: ignore[arg-type]
        max_bytes=1024 * 1024,
        chunk_bytes=32,
    )
    assert valid.mime_type == DOCX_MIME

    with pytest.raises(InvalidUpload, match="DOCX structure"):
        await read_validated_upload(
            _upload("candidate.docx", DOCX_MIME, b"PK-not-a-docx"),  # type: ignore[arg-type]
            max_bytes=1024,
            chunk_bytes=32,
        )


@pytest.mark.asyncio
async def test_upload_rejects_size_and_content_type_mismatch() -> None:
    with pytest.raises(UploadTooLarge):
        await read_validated_upload(
            _upload("candidate.pdf", "application/pdf", b"%PDF-" + (b"x" * 20)),  # type: ignore[arg-type]
            max_bytes=10,
            chunk_bytes=4,
        )

    with pytest.raises(InvalidUpload, match="declared MIME"):
        await read_validated_upload(
            _upload("candidate.pdf", DOCX_MIME, b"%PDF-1.7"),  # type: ignore[arg-type]
            max_bytes=1024,
            chunk_bytes=32,
        )


def test_safe_file_name_handles_windows_and_control_paths() -> None:
    assert safe_file_name("C:\\temp\\Candidate\x00 CV.pdf") == "Candidate CV.pdf"
    with pytest.raises(InvalidUpload):
        safe_file_name("../..")


def test_candidate_input_normalizes_contact_fields_and_rejects_empty_patch() -> None:
    candidate = CandidateCreate(
        display_name="  Jane Doe  ",
        email="  JANE@EXAMPLE.COM  ",
        phone=" +62 812-3456 ",
    )
    assert candidate.display_name == "Jane Doe"
    assert candidate.email == "jane@example.com"
    assert candidate.phone == "+62 812-3456"

    with pytest.raises(ValueError, match="At least one"):
        CandidatePatch()


class FakeStorage:
    def __init__(self, *, fail_upload: bool = False, fail_delete: bool = False) -> None:
        self.fail_upload = fail_upload
        self.fail_delete = fail_delete
        self.uploads: list[tuple[str, str, bytes, str, bool]] = []
        self.deletes: list[tuple[str, str]] = []

    async def upload(
        self,
        bucket: str,
        path: str,
        content: bytes,
        *,
        content_type: str,
        upsert: bool,
    ) -> None:
        if self.fail_upload:
            raise SupabaseStorageError("upload unavailable")
        self.uploads.append((bucket, path, content, content_type, upsert))

    async def delete(self, bucket: str, path: str) -> None:
        if self.fail_delete:
            raise SupabaseStorageError("delete unavailable")
        self.deletes.append((bucket, path))


class FakeSession:
    def __init__(
        self,
        scalar_results: list[Any],
        document: CandidateDocument | None = None,
        many_results: list[list[Any]] | None = None,
        execute_results: list[list[Any]] | None = None,
    ) -> None:
        self.scalar_results = list(scalar_results)
        self.many_results = list(many_results or [])
        self.execute_results = list(execute_results or [])
        self.document = document
        self.candidate: Candidate | None = None
        self.added: list[Any] = []
        self.executed: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.next_id = 100

    async def scalar(self, _statement: object) -> Any:
        if not self.scalar_results:
            raise AssertionError("Unexpected scalar call")
        result = self.scalar_results.pop(0)
        if result == "document":
            return self.document
        if result == "candidate":
            return self.candidate
        return result

    async def scalars(self, _statement: object) -> list[Any]:
        return self.many_results.pop(0) if self.many_results else []

    async def execute(self, statement: object) -> list[Any]:
        self.executed.append(statement)
        return self.execute_results.pop(0) if self.execute_results else []

    def add(self, item: Any) -> None:
        self.added.append(item)
        if isinstance(item, Candidate):
            self.candidate = item
        if isinstance(item, CandidateDocument):
            self.document = item
        if isinstance(item, DocumentProcessingJob) and self.document is not None:
            self.document.processing_jobs.append(item)

    async def flush(self) -> None:
        now = datetime.now(UTC)
        for item in self.added:
            if getattr(item, "id", None) is None:
                item.id = self.next_id
                self.next_id += 1
            if (
                hasattr(item, "created_at")
                and getattr(item, "created_at", None) is None
            ):
                item.created_at = now
            if (
                hasattr(item, "updated_at")
                and getattr(item, "updated_at", None) is None
            ):
                item.updated_at = now

    async def commit(self) -> None:
        self.commits += 1
        now = datetime.now(UTC)
        for item in self.added:
            if hasattr(item, "updated_at"):
                item.updated_at = now

    async def rollback(self) -> None:
        self.rollbacks += 1


def _candidate() -> Candidate:
    now = datetime.now(UTC)
    candidate = Candidate(
        id=5,
        organization_id=2,
        display_name="Candidate",
        status="active",
        created_at=now,
        updated_at=now,
    )
    candidate.documents = []
    return candidate


def _validated_pdf() -> ValidatedUpload:
    content = b"%PDF-1.7\nCV"
    return ValidatedUpload(
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        content=content,
    )


@pytest.mark.asyncio
async def test_candidate_create_persists_audit_and_minimal_list_contract() -> None:
    session = FakeSession(["candidate"])

    result = await create_candidate(
        session,  # type: ignore[arg-type]
        2,
        None,
        CandidateCreate(
            display_name="Jane Doe",
            email="jane@example.com",
            phone="+62 812 3456",
            location="Jakarta",
        ),
    )

    assert result.organization_id == 2
    assert result.display_name == "Jane Doe"
    assert result.documents == []
    assert any(
        isinstance(item, AuditLog) and item.action == "candidate.created"
        for item in session.added
    )


@pytest.mark.asyncio
async def test_candidate_archive_cancels_active_document_jobs() -> None:
    candidate = _candidate()
    now = datetime.now(UTC)
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
        document_version=1,
        processing_status="parsing",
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
        progress=30,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        created_at=now,
        updated_at=now,
    )
    document.processing_jobs = [job]
    candidate.documents = [document]
    session = FakeSession([candidate], document=document)

    await archive_candidate(
        session,  # type: ignore[arg-type]
        2,
        5,
        None,
    )

    assert candidate.status == "archived"
    assert candidate.deleted_at is not None
    assert job.status == "cancelled"
    assert document.processing_status == "failed"
    assert document.failure_code == "candidate_archived"
    sql = "\n".join(
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in session.executed
    )
    assert "UPDATE screening_runs" in sql
    assert "screening_runs.organization_id" in sql


@pytest.mark.asyncio
async def test_candidate_delete_archives_before_deleting_every_live_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate = _candidate()
    now = datetime.now(UTC)
    first = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="first.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/first.pdf",
        document_version=1,
        processing_status="processing",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    second = CandidateDocument(
        id=11,
        organization_id=2,
        candidate_id=5,
        file_name="second.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="b" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v2/second.pdf",
        document_version=2,
        processing_status="ready",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    candidate.documents = [first, second]
    session = FakeSession([candidate])
    archived: list[int] = []
    deleted_documents: list[int] = []

    async def fake_archive(
        _session: object,
        _organization_id: int,
        candidate_id: int,
        _actor_user_id: int | None,
    ) -> None:
        archived.append(candidate_id)

    async def fake_delete_document(
        _session: object,
        _storage: object,
        _vector_store: object,
        _organization_id: int,
        document_id: int,
        _actor_user_id: int | None,
    ) -> None:
        deleted_documents.append(document_id)

    monkeypatch.setattr(candidate_service, "archive_candidate", fake_archive)
    monkeypatch.setattr(
        "app.modules.documents.service.delete_candidate_document",
        fake_delete_document,
    )

    await delete_candidate(
        session,  # type: ignore[arg-type]
        FakeStorage(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        2,
        5,
        None,
    )

    assert archived == [5]
    assert deleted_documents == [10, 11]
    assert any(
        isinstance(item, AuditLog) and item.action == "candidate.deleted"
        for item in session.added
    )


@pytest.mark.asyncio
async def test_ingest_uploads_private_object_and_creates_durable_job() -> None:
    session = FakeSession([_candidate(), None, 0, None, "document"])
    storage = FakeStorage()
    settings = Settings(_env_file=None)

    result = await upload_candidate_document(
        session,  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        settings,
        2,
        5,
        None,
        _validated_pdf(),
    )

    assert not result.deduplicated
    assert result.document.processing_status == "queued"
    assert result.document.latest_job is not None
    assert result.document.latest_job.status == "queued"
    assert storage.uploads[0][0] == "candidate-cvs"
    assert storage.uploads[0][1].startswith(
        "organizations/2/candidates/5/documents/v1/"
    )
    assert "storage_path" not in result.model_dump_json()
    assert "file_hash" not in result.model_dump_json()
    assert any(isinstance(item, AuditLog) for item in session.added)


@pytest.mark.asyncio
async def test_ingest_duplicate_returns_existing_without_storage_call() -> None:
    now = datetime.now(UTC)
    existing = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash=_validated_pdf().file_hash,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
        document_version=1,
        processing_status="queued",
        processing_generation=1,
        created_at=now,
        updated_at=now,
    )
    existing.processing_jobs = []
    session = FakeSession([_candidate(), existing], document=existing)
    storage = FakeStorage()

    result = await upload_candidate_document(
        session,  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        Settings(_env_file=None),
        2,
        5,
        None,
        _validated_pdf(),
    )

    assert result.deduplicated
    assert not storage.uploads
    assert session.commits == 0


@pytest.mark.asyncio
async def test_storage_failure_is_persisted_with_safe_code() -> None:
    session = FakeSession([_candidate(), None, 0])
    storage = FakeStorage(fail_upload=True)

    with pytest.raises(CandidateDocumentStorageError, match="could not be stored"):
        await upload_candidate_document(
            session,  # type: ignore[arg-type]
            storage,  # type: ignore[arg-type]
            Settings(_env_file=None),
            2,
            5,
            None,
            _validated_pdf(),
        )

    assert session.document is not None
    assert session.document.processing_status == "failed"
    assert session.document.failure_code == "storage_upload_failed"
    assert "upload unavailable" not in (session.document.failure_message or "")


@pytest.mark.asyncio
async def test_queue_claim_uses_postgresql_skip_locked() -> None:
    class CaptureSession:
        statement: object | None = None

        async def scalar(self, statement: object) -> None:
            self.statement = statement

    session = CaptureSession()
    result = await claim_next_job(
        session,  # type: ignore[arg-type]
        "worker-1",
        lease_seconds=300,
    )

    assert result is None
    assert session.statement is not None
    sql = str(session.statement.compile(dialect=postgresql.dialect()))  # type: ignore[union-attr]
    assert "FOR UPDATE SKIP LOCKED" in sql


@pytest.mark.asyncio
async def test_candidate_and_document_lookups_are_organization_scoped() -> None:
    class CaptureSession:
        statements: list[object]

        def __init__(self) -> None:
            self.statements = []

        async def scalar(self, statement: object) -> None:
            self.statements.append(statement)

    candidate_session = CaptureSession()
    with pytest.raises(CandidateNotFoundError):
        await get_candidate_model(
            candidate_session,  # type: ignore[arg-type]
            7,
            11,
        )
    candidate_sql = str(
        candidate_session.statements[0].compile(dialect=postgresql.dialect())  # type: ignore[union-attr]
    )
    assert "candidates.organization_id" in candidate_sql
    assert "candidates.deleted_at IS NULL" in candidate_sql

    document_session = CaptureSession()
    with pytest.raises(CandidateDocumentNotFoundError):
        await get_document_model(
            document_session,  # type: ignore[arg-type]
            7,
            22,
        )
    document_sql = str(
        document_session.statements[0].compile(dialect=postgresql.dialect())  # type: ignore[union-attr]
    )
    assert "candidate_documents.organization_id" in document_sql
    assert "candidate_documents.deleted_at IS NULL" in document_sql


@pytest.mark.asyncio
async def test_retryable_job_failure_requeues_with_backoff() -> None:
    now = datetime.now(UTC)
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
        document_version=1,
        processing_status="processing",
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
        progress=25,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        locked_at=now,
        lease_expires_at=now,
        created_at=now,
        updated_at=now,
    )
    job.document = document
    session = FakeSession([job], document=document)

    result = await fail_job(
        session,  # type: ignore[arg-type]
        2,
        20,
        failure_code="provider_timeout",
        safe_failure_message="The parser timed out",
        retryable=True,
        retry_base_seconds=30,
        now=now,
    )

    assert result.status == "queued"
    assert result.available_at == now + timedelta(seconds=30)
    assert result.locked_by is None
    assert document.processing_status == "queued"


@pytest.mark.asyncio
async def test_document_delete_cancels_job_and_removes_private_object() -> None:
    now = datetime.now(UTC)
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
        document_version=1,
        processing_status="queued",
        processing_generation=1,
        upload_completed_at=now,
        created_at=now,
        updated_at=now,
    )
    job = DocumentProcessingJob(
        id=20,
        organization_id=2,
        document_id=10,
        generation=1,
        status="queued",
        progress=0,
        attempt_count=0,
        max_attempts=3,
        available_at=now,
        created_at=now,
        updated_at=now,
    )
    document.processing_jobs = [job]
    artifact_path = (
        "organizations/2/candidates/5/documents/10/generations/1/normalized-parse.json"
    )
    parsed_document = ParsedDocument(
        id=30,
        organization_id=2,
        document_id=10,
        generation=1,
        normalized_text="normalized",
        pages_json=[],
        sections_json=[],
        parse_metadata_json={},
        quality_signals_json={},
        parse_quality_score=90,
        schema_version="candidate-parse-v1",
        quality_version="parse-quality-v1",
        parser_provider="llamaparse",
        parser_version="agentic:latest",
        raw_parse_storage_bucket="processing-artifacts",
        raw_parse_storage_path=artifact_path,
        created_at=now,
    )
    session = FakeSession(
        [document],
        document=document,
        many_results=[[parsed_document]],
        execute_results=[[("candidate_cv_chunks_v1", "vector-1")]],
    )
    storage = FakeStorage()

    class FakeVectorStore:
        def __init__(self) -> None:
            self.deletes: list[tuple[str, list[str]]] = []

        async def delete(self, _collection_name: str, _ids: list[str]) -> None:
            self.deletes.append((_collection_name, _ids))

    vector_store = FakeVectorStore()

    await delete_candidate_document(
        session,  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        vector_store,  # type: ignore[arg-type]
        2,
        10,
        None,
    )

    assert job.status == "cancelled"
    assert document.processing_status == "deleted"
    assert document.deleted_at is not None
    assert storage.deletes == [
        ("candidate-cvs", document.storage_path),
        ("processing-artifacts", artifact_path),
    ]
    assert vector_store.deletes == [("candidate_cv_chunks_v1", ["vector-1"])]
    assert len(session.executed) == 8
    sql = " ".join(
        " ".join(str(statement.compile(dialect=postgresql.dialect())).split())
        for statement in session.executed
    )
    assert "DELETE FROM candidate_profiles" in sql
    assert "DELETE FROM parsed_documents" in sql
    assert "UPDATE screening_evidence" in sql
    assert "UPDATE screening_runs" in sql
    assert "UPDATE screening_feedback" in sql
    assert "UPDATE screening_decisions" in sql
    assert "organization_id" in sql


@pytest.mark.asyncio
async def test_document_delete_stops_before_storage_when_vector_cleanup_fails() -> None:
    now = datetime.now(UTC)
    document = CandidateDocument(
        id=10,
        organization_id=2,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        file_size=12,
        file_hash="a" * 64,
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
        document_version=1,
        processing_status="ready",
        processing_generation=1,
        upload_completed_at=now,
        created_at=now,
        updated_at=now,
    )
    document.processing_jobs = []
    session = FakeSession(
        [document],
        document=document,
        execute_results=[[("candidate_cv_chunks_v1", "vector-1")]],
    )
    storage = FakeStorage()

    class FailingVectorStore:
        async def delete(self, _collection_name: str, _ids: list[str]) -> None:
            raise VectorStoreProcessingError(
                "vector_store_delete_failed",
                "Candidate evidence could not be removed from the vector store",
                retryable=True,
            )

    with pytest.raises(CandidateDocumentStorageError, match="vector store"):
        await delete_candidate_document(
            session,  # type: ignore[arg-type]
            storage,  # type: ignore[arg-type]
            FailingVectorStore(),  # type: ignore[arg-type]
            2,
            10,
            None,
        )

    assert document.processing_status == "failed"
    assert document.failure_code == "vector_store_delete_failed"
    assert storage.deletes == []
