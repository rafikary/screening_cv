import logging
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.settings import Settings
from app.models.audit import AuditLog
from app.models.candidate import Candidate, CandidateDocument, DocumentProcessingJob
from app.models.parsing import CandidateProfile, ParsedDocument
from app.modules.candidates.schemas import PENDING_CANDIDATE_DISPLAY_NAME
from app.modules.parsing.normalization import (
    CandidateIdentity,
    extract_candidate_identity,
    normalize_provider_pages,
    sanitized_extraction_text,
)
from app.modules.parsing.providers import (
    PROFILE_PROMPTS,
    LlamaParseAdapter,
    OpenAICandidateProfileExtractor,
    ProviderProcessingError,
)
from app.modules.parsing.quality import (
    EvidenceValidationError,
    assess_parse_quality,
    calculate_total_experience_months,
    validate_profile_evidence,
)
from app.modules.parsing.queries import (
    ParseResultNotFoundError,
    get_candidate_profile,
    get_parsed_document,
)
from app.modules.parsing.schemas import (
    CandidateExperienceExtraction,
    CandidateProfileExtraction,
    CandidateSkillExtraction,
    ExtractionMetadata,
    ParsedPage,
    ProfileExtractionResult,
    ProviderParseResult,
)
from app.modules.parsing.service import (
    ClaimedDocumentJob,
    StaleProcessingJobError,
    _enrich_candidate_identity,
    _persist_result,
    _record_failure,
    process_claimed_job,
)


def _pages() -> list[ParsedPage]:
    return [
        ParsedPage(
            page_number=1,
            markdown="# Skills\nPython and FastAPI used for production APIs.",
            confidence=0.98,
        ),
        ParsedPage(
            page_number=2,
            markdown=(
                "# Work Experience\nBackend Engineer at Company A\n"
                "2023-01 - 2024-06\nDeveloped production APIs using FastAPI."
            ),
            confidence=0.96,
        ),
    ]


def _profile() -> CandidateProfileExtraction:
    return CandidateProfileExtraction(
        summary="Backend engineer with production API experience.",
        education_level=None,
        skills=[
            CandidateSkillExtraction(
                name="FastAPI",
                canonical_name="FastAPI",
                evidence_level=4,
                experience_months=18,
                source_section="experience",
                source_page=2,
                source_text="Developed production APIs using FastAPI.",
            )
        ],
        experiences=[
            CandidateExperienceExtraction(
                company="Company A",
                position="Backend Engineer",
                start_date="2023-01",
                end_date="2024-06",
                description="Developed production APIs.",
                source_page=2,
                source_text="Backend Engineer at Company A",
            )
        ],
    )


def _parse_result() -> ProviderParseResult:
    return ProviderParseResult(
        pages=_pages(),
        provider_job_id="provider-job",
        parser_provider="llamaparse",
        parser_version="agentic:latest",
        metadata={"page_count": 2},
    )


def _extraction_result() -> ProfileExtractionResult:
    return ProfileExtractionResult(
        profile=_profile(),
        metadata=ExtractionMetadata(
            provider="openai",
            model="gpt-5.6-terra",
            prompt_version="candidate-profile-openai-v1",
        ),
    )


def test_normalization_detects_bilingual_sections_and_retains_pages() -> None:
    parsed = normalize_provider_pages(
        [
            ParsedPage(
                page_number=2, markdown="# Pengalaman Kerja\nMembangun REST API."
            ),
            ParsedPage(page_number=1, markdown="# Keahlian\nPython\r\n\r\nFastAPI"),
        ]
    )

    assert [page.page_number for page in parsed.pages] == [1, 2]
    assert [section.name for section in parsed.sections] == ["skills", "experience"]
    assert "<!-- page:1 -->" in parsed.normalized_text
    assert "<!-- page:2 -->" in parsed.normalized_text


def test_sanitized_model_input_removes_contacts_and_protected_traits() -> None:
    parsed = normalize_provider_pages(
        [
            ParsedPage(
                page_number=1,
                markdown=(
                    "# Personal Information\nEmail: private@example.com\nGender: Female\n"
                    "# Skills\nPhone: +62 812 3456 7890\nPython production experience"
                ),
            )
        ]
    )

    model_input = sanitized_extraction_text(parsed.sections, 10_000)

    assert "private@example.com" not in model_input
    assert "+62 812" not in model_input
    assert "Gender" not in model_input
    assert "Python production experience" in model_input
    assert "<!-- page:1 -->" in model_input


def test_sanitized_model_input_preserves_dates_while_redacting_phone() -> None:
    parsed = normalize_provider_pages(
        [
            ParsedPage(
                page_number=1,
                markdown=(
                    "# Work Experience\n"
                    "AI Engineer at Contoso\n"
                    "2023-01 - 2025-06 | emergency contact +62 812 3456 7890\n"
                    "Built production retrieval systems."
                ),
            )
        ]
    )

    model_input = sanitized_extraction_text(parsed.sections, 10_000)

    assert "2023-01 - 2025-06" in model_input
    assert "+62 812 3456 7890" not in model_input
    assert "[redacted-phone]" in model_input


def test_candidate_identity_is_extracted_locally_from_cv_header() -> None:
    parsed = normalize_provider_pages(
        [
            ParsedPage(
                page_number=1,
                markdown=(
                    "# BUDI SANTOSO\n"
                    "Email: budi@example.com\n"
                    "Phone: +62 812 3456 7890\n"
                    "Domisili: Jakarta, Indonesia\n"
                    "Gender: Male\n"
                    "# Skills\nPython"
                ),
            )
        ]
    )

    identity = extract_candidate_identity(parsed)

    assert identity.display_name == "Budi Santoso"
    assert identity.email == "budi@example.com"
    assert identity.phone == "+62 812 3456 7890"
    assert identity.location == "Jakarta, Indonesia"
    assert "budi@example.com" not in sanitized_extraction_text(parsed.sections, 10_000)


def test_candidate_identity_enrichment_preserves_manual_values() -> None:
    candidate = Candidate(
        display_name=PENDING_CANDIDATE_DISPLAY_NAME,
        email="verified@example.com",
        phone=None,
        location=None,
        organization_id=2,
        status="active",
    )

    fields = _enrich_candidate_identity(
        candidate,
        CandidateIdentity(
            display_name="Budi Santoso",
            email="cv@example.com",
            phone="+62 812 3456 7890",
            location="Jakarta",
        ),
    )

    assert candidate.display_name == "Budi Santoso"
    assert candidate.email == "verified@example.com"
    assert candidate.phone == "+62 812 3456 7890"
    assert candidate.location == "Jakarta"
    assert fields == ["display_name", "phone", "location"]


def test_profile_schema_rejects_ambiguous_date_format_and_current_end_date() -> None:
    with pytest.raises(ValueError, match="YYYY-MM"):
        CandidateExperienceExtraction(
            company="Company",
            start_date="January 2024",
            source_page=1,
            source_text="Company",
        )

    with pytest.raises(ValueError, match="null end_date"):
        CandidateExperienceExtraction(
            company="Company",
            start_date="2024-01",
            end_date="2024-06",
            is_current=True,
            source_page=1,
            source_text="Company",
        )


def test_evidence_must_be_verbatim_on_the_claimed_page() -> None:
    parsed = normalize_provider_pages(_pages())
    validate_profile_evidence(_profile(), parsed)

    invalid = _profile().model_copy(deep=True)
    invalid.skills[0].source_text = "Invented Kubernetes leadership evidence"
    with pytest.raises(EvidenceValidationError, match="skill:page:2"):
        validate_profile_evidence(invalid, parsed)


def test_total_experience_counts_overlapping_months_once() -> None:
    profile = CandidateProfileExtraction(
        experiences=[
            CandidateExperienceExtraction(
                company="A",
                start_date="2024-01",
                end_date="2024-03",
                source_page=1,
                source_text="A",
            ),
            CandidateExperienceExtraction(
                company="B",
                start_date="2024-03",
                end_date="2024-05",
                source_page=1,
                source_text="B",
            ),
            CandidateExperienceExtraction(
                company="Unclear",
                start_date="2020-01",
                end_date="2025-01",
                dates_ambiguous=True,
                source_page=1,
                source_text="Unclear",
            ),
        ]
    )

    assert calculate_total_experience_months(profile, as_of=date(2026, 7, 1)) == 5


def test_parse_quality_marks_low_signal_document_for_manual_review() -> None:
    parsed = normalize_provider_pages(
        [ParsedPage(page_number=1, markdown="Short profile")]
    )
    result = assess_parse_quality(
        parsed,
        CandidateProfileExtraction(),
        manual_review_threshold=65,
    )

    assert result.score < 65
    assert "weak_section_detection" in result.manual_review_reasons
    assert result.signals["total_pages"] == 1


@pytest.mark.asyncio
async def test_llamaparse_adapter_uses_async_bytes_and_page_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {}

    class FakeParsing:
        async def parse(self, **kwargs: Any) -> Any:
            calls.update(kwargs)
            return SimpleNamespace(
                job=SimpleNamespace(id="job-1", status="COMPLETED", tier="agentic"),
                metadata=SimpleNamespace(
                    pages=[SimpleNamespace(page_number=1, confidence=0.91)]
                ),
                markdown=SimpleNamespace(
                    pages=[
                        SimpleNamespace(
                            page_number=1, markdown="# Skills\nPython", success=True
                        )
                    ]
                ),
            )

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            calls["client"] = kwargs
            self.parsing = FakeParsing()

        async def close(self) -> None:
            calls["closed"] = True

    monkeypatch.setattr("app.modules.parsing.providers.AsyncLlamaCloud", FakeClient)
    adapter = LlamaParseAdapter(Settings(llama_cloud_api_key="configured"))

    result = await adapter.parse(
        file_name="candidate.pdf",
        mime_type="application/pdf",
        content=b"%PDF-test",
    )

    assert calls["upload_file"] == ("candidate.pdf", b"%PDF-test", "application/pdf")
    assert calls["expand"] == ["markdown", "metadata"]
    assert calls["verbose"] is False
    assert calls["closed"] is True
    assert result.pages[0].confidence == 0.91
    assert result.provider_job_id == "job-1"


@pytest.mark.asyncio
async def test_profile_extractor_requires_configuration_and_prompt_forbids_inference() -> (
    None
):
    extractor = OpenAICandidateProfileExtractor(Settings(openai_api_key=None))

    with pytest.raises(ProviderProcessingError) as error:
        await extractor.extract("## skills\nPython")

    assert error.value.code == "profile_extractor_not_configured"
    prompt = PROFILE_PROMPTS["candidate-profile-openai-v1"].lower()
    assert "never infer" in prompt
    assert "protected traits" in prompt
    assert "exact, verbatim source_text" in prompt


@pytest.mark.asyncio
async def test_profile_extractor_uses_pydantic_structured_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {}

    class FakeResponses:
        async def parse(self, **kwargs: Any) -> Any:
            calls.update(kwargs)
            return SimpleNamespace(status="completed", output_parsed=_profile())

    class FakeClient:
        def __init__(self) -> None:
            self.responses = FakeResponses()

        async def close(self) -> None:
            calls["closed"] = True

    monkeypatch.setattr(
        "app.modules.parsing.providers.create_openai_client",
        lambda _settings: FakeClient(),
    )
    extractor = OpenAICandidateProfileExtractor(
        Settings(
            _env_file=None,
            openai_api_key="configured",
            openai_api_mode="responses",
        )
    )

    result = await extractor.extract("## skills\n<!-- page:1 -->\nPython")
    await extractor.aclose()

    assert result.profile.summary == _profile().summary
    assert calls["text_format"] is CandidateProfileExtraction
    assert calls["reasoning"] == {"effort": "low"}
    assert calls["max_output_tokens"] == 6000
    assert calls["store"] is False
    assert calls["closed"] is True


class FakeStorage:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, str, bytes, str, bool]] = []
        self.deletes: list[tuple[str, str]] = []

    async def download(self, bucket: str, path: str) -> bytes:
        assert bucket == "candidate-cvs"
        assert path.startswith("organizations/2/")
        return b"%PDF-private-content"

    async def upload(
        self,
        bucket: str,
        path: str,
        content: bytes,
        *,
        content_type: str,
        upsert: bool,
    ) -> None:
        self.uploads.append((bucket, path, content, content_type, upsert))

    async def delete(self, bucket: str, path: str) -> None:
        self.deletes.append((bucket, path))


def _claimed() -> ClaimedDocumentJob:
    return ClaimedDocumentJob(
        id=20,
        organization_id=2,
        generation=1,
        worker_id="worker-1",
        document_id=10,
        candidate_id=5,
        file_name="candidate.pdf",
        mime_type="application/pdf",
        storage_bucket="candidate-cvs",
        storage_path="organizations/2/candidates/5/documents/v1/file.pdf",
    )


@pytest.mark.asyncio
async def test_worker_orchestration_persists_private_artifact_and_all_stages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stages: list[tuple[str, int]] = []
    persisted: dict[str, Any] = {}
    storage = FakeStorage()

    async def transition(
        _factory: Any, _job: Any, _settings: Any, stage: str, progress: int
    ) -> None:
        stages.append((stage, progress))

    async def heartbeat(_factory: Any, _job: Any, _settings: Any, stop: Any) -> None:
        await stop.wait()

    async def persist(*args: Any) -> None:
        persisted["args"] = args

    async def phase3_status(*_args: Any) -> str:
        return "missing"

    class Parser:
        async def parse(self, **_kwargs: Any) -> ProviderParseResult:
            return _parse_result()

    class Extractor:
        async def extract(self, _text: str) -> ProfileExtractionResult:
            return _extraction_result()

    monkeypatch.setattr("app.modules.parsing.service._transition_stage", transition)
    monkeypatch.setattr("app.modules.parsing.service._lease_heartbeat", heartbeat)
    monkeypatch.setattr("app.modules.parsing.service._persist_result", persist)
    monkeypatch.setattr(
        "app.modules.parsing.service._phase3_generation_status", phase3_status
    )

    await process_claimed_job(
        object(),  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        Parser(),  # type: ignore[arg-type]
        Extractor(),  # type: ignore[arg-type]
        Settings(),
        _claimed(),
    )

    assert stages == [
        ("downloading", 10),
        ("parsing", 30),
        ("normalizing", 60),
        ("extracting", 75),
    ]
    assert len(storage.uploads) == 1
    bucket, path, payload, content_type, upsert = storage.uploads[0]
    assert bucket == "processing-artifacts"
    assert (
        path
        == "organizations/2/candidates/5/documents/10/generations/1/normalized-parse.json"
    )
    assert content_type == "application/json"
    assert upsert is True
    assert b"provider-job" not in payload
    assert persisted["args"][-2] == path
    assert isinstance(persisted["args"][-1], CandidateIdentity)
    persisted_parse = persisted["args"][3]
    assert persisted_parse.metadata["parser_latency_ms"] >= 0
    assert persisted_parse.metadata["extraction_latency_ms"] >= 0
    assert persisted_parse.metadata["processing_latency_ms"] >= 0
    assert storage.deletes == []


@pytest.mark.asyncio
async def test_worker_resumes_indexing_without_repeating_phase3_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stages: list[tuple[str, int]] = []
    requests: list[Any] = []

    async def phase3_status(*_args: Any) -> str:
        return "ready"

    async def heartbeat(_factory: Any, _job: Any, _settings: Any, stop: Any) -> None:
        await stop.wait()

    async def transition(
        _factory: Any, _job: Any, _settings: Any, stage: str, progress: int
    ) -> None:
        stages.append((stage, progress))

    async def index(*args: Any, **kwargs: Any) -> None:
        requests.append(args[1])
        await kwargs["stage_callback"]("chunking", 80)
        await kwargs["stage_callback"]("indexing", 96)

    class Storage:
        async def download(self, *_args: Any) -> bytes:
            raise AssertionError("Phase 3 storage download must be skipped")

    class Parser:
        async def parse(self, **_kwargs: Any) -> ProviderParseResult:
            raise AssertionError("LlamaParse must be skipped")

    monkeypatch.setattr(
        "app.modules.parsing.service._phase3_generation_status", phase3_status
    )
    monkeypatch.setattr("app.modules.parsing.service._lease_heartbeat", heartbeat)
    monkeypatch.setattr("app.modules.parsing.service._transition_stage", transition)
    monkeypatch.setattr("app.modules.parsing.service.index_document", index)

    await process_claimed_job(
        object(),  # type: ignore[arg-type]
        Storage(),  # type: ignore[arg-type]
        Parser(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        Settings(),
        _claimed(),
        splitter=object(),  # type: ignore[arg-type]
        embedding_provider=object(),  # type: ignore[arg-type]
        vector_store=object(),  # type: ignore[arg-type]
    )

    assert len(requests) == 1
    assert requests[0].generation == 1
    assert stages == [("chunking", 80), ("indexing", 96)]


@pytest.mark.asyncio
async def test_worker_maps_provider_failure_to_safe_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failures: list[ProviderProcessingError] = []
    storage = FakeStorage()

    async def transition(*_args: Any) -> None:
        return None

    async def heartbeat(_factory: Any, _job: Any, _settings: Any, stop: Any) -> None:
        await stop.wait()

    async def record_failure(
        _factory: Any,
        _job: Any,
        _settings: Any,
        error: ProviderProcessingError,
    ) -> None:
        failures.append(error)

    async def phase3_status(*_args: Any) -> str:
        return "missing"

    class Parser:
        async def parse(self, **_kwargs: Any) -> ProviderParseResult:
            raise ProviderProcessingError(
                "llama_parse_temporarily_unavailable",
                "LlamaParse is temporarily unavailable",
                retryable=True,
            )

    monkeypatch.setattr("app.modules.parsing.service._transition_stage", transition)
    monkeypatch.setattr("app.modules.parsing.service._lease_heartbeat", heartbeat)
    monkeypatch.setattr("app.modules.parsing.service._record_failure", record_failure)
    monkeypatch.setattr(
        "app.modules.parsing.service._phase3_generation_status", phase3_status
    )

    await process_claimed_job(
        object(),  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        Parser(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        Settings(),
        _claimed(),
    )

    assert [(item.code, item.retryable) for item in failures] == [
        ("llama_parse_temporarily_unavailable", True)
    ]
    assert storage.uploads == []


@pytest.mark.asyncio
async def test_unexpected_worker_error_does_not_log_personal_content(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    private_value = "private-candidate@example.com"

    async def transition(*_args: Any) -> None:
        return None

    async def heartbeat(_factory: Any, _job: Any, _settings: Any, stop: Any) -> None:
        await stop.wait()

    async def record_failure(*_args: Any) -> None:
        return None

    async def phase3_status(*_args: Any) -> str:
        return "missing"

    class Parser:
        async def parse(self, **_kwargs: Any) -> ProviderParseResult:
            raise RuntimeError(private_value)

    monkeypatch.setattr("app.modules.parsing.service._transition_stage", transition)
    monkeypatch.setattr("app.modules.parsing.service._lease_heartbeat", heartbeat)
    monkeypatch.setattr("app.modules.parsing.service._record_failure", record_failure)
    monkeypatch.setattr(
        "app.modules.parsing.service._phase3_generation_status", phase3_status
    )

    with caplog.at_level(logging.ERROR, logger="cv_screening.parsing.service"):
        await process_claimed_job(
            object(),  # type: ignore[arg-type]
            FakeStorage(),  # type: ignore[arg-type]
            Parser(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            Settings(),
            _claimed(),
        )

    assert "unexpected_document_processing_failure" in caplog.text
    assert any(
        getattr(record, "error_type", None) == "RuntimeError"
        for record in caplog.records
    )
    assert private_value not in caplog.text


@pytest.mark.asyncio
async def test_result_queries_include_organization_and_generation_filters() -> None:
    class CaptureSession:
        def __init__(self) -> None:
            self.statements: list[Any] = []

        async def scalar(self, statement: Any) -> None:
            self.statements.append(statement)

    session = CaptureSession()
    with pytest.raises(ParseResultNotFoundError):
        await get_parsed_document(session, 7, 11, 3)  # type: ignore[arg-type]
    with pytest.raises(ParseResultNotFoundError):
        await get_candidate_profile(
            session,  # type: ignore[arg-type]
            7,
            13,
            document_id=11,
            generation=3,
        )

    sql = " ".join(
        " ".join(str(statement.compile(dialect=postgresql.dialect())).split())
        for statement in session.statements
    )
    assert "parsed_documents.organization_id" in sql
    assert "candidate_profiles.organization_id" in sql
    assert "candidate_profiles.source_document_id" in sql
    assert "candidate_profiles.generation" in sql


class PersistSession:
    def __init__(self, results: list[Any]) -> None:
        self.results = results
        self.added: list[Any] = []
        self.committed = False
        self.next_id = 100

    async def scalar(self, _statement: Any) -> Any:
        return self.results.pop(0)

    def add(self, item: Any) -> None:
        self.added.append(item)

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
        self.committed = True


class SessionContext:
    def __init__(self, session: PersistSession) -> None:
        self.session = session

    async def __aenter__(self) -> PersistSession:
        return self.session

    async def __aexit__(self, *_args: object) -> None:
        return None


class PersistFactory:
    def __init__(self, session: PersistSession) -> None:
        self.session = session

    def __call__(self) -> SessionContext:
        return SessionContext(self.session)


@pytest.mark.asyncio
async def test_persistence_is_generation_scoped_audited_and_advances_to_chunking() -> (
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
        storage_path="organizations/2/candidates/5/file.pdf",
        document_version=1,
        processing_status="extracting",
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
        progress=75,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        created_at=now,
        updated_at=now,
    )
    job.document = document
    normalized = normalize_provider_pages(_pages())
    extraction = _extraction_result()
    quality = assess_parse_quality(
        normalized, extraction.profile, manual_review_threshold=65
    )
    assert quality.manual_review_reasons == []
    session = PersistSession([job, None, job])

    await _persist_result(
        PersistFactory(session),  # type: ignore[arg-type]
        _claimed(),
        Settings(),
        _parse_result(),
        normalized,
        extraction,
        quality,
        "organizations/2/candidates/5/documents/10/generations/1/normalized-parse.json",
    )

    parsed = next(item for item in session.added if isinstance(item, ParsedDocument))
    profile = next(item for item in session.added if isinstance(item, CandidateProfile))
    assert parsed.generation == 1
    assert parsed.organization_id == 2
    assert parsed.provider_job_id == "provider-job"
    assert profile.total_experience_months == 18
    assert profile.experiences[0].source_page == 2
    assert profile.skills[0].canonical_name == "FastAPI"
    assert any(isinstance(item, AuditLog) for item in session.added)
    assert document.processing_status == "chunking"
    assert job.status == "processing"
    assert job.progress == 80
    assert session.committed is True


@pytest.mark.asyncio
async def test_low_quality_persistence_finishes_in_manual_review() -> None:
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
        storage_path="organizations/2/candidates/5/file.pdf",
        document_version=1,
        processing_status="extracting",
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
        progress=75,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        created_at=now,
        updated_at=now,
    )
    job.document = document
    parse_result = ProviderParseResult(
        pages=[ParsedPage(page_number=1, markdown="Short profile")],
        parser_provider="llamaparse",
        parser_version="agentic:latest",
    )
    normalized = normalize_provider_pages(parse_result.pages)
    extraction = ProfileExtractionResult(
        profile=CandidateProfileExtraction(),
        metadata=ExtractionMetadata(
            provider="openai",
            model="gpt-5.6-terra",
            prompt_version="candidate-profile-openai-v1",
        ),
    )
    quality = assess_parse_quality(
        normalized, extraction.profile, manual_review_threshold=65
    )
    session = PersistSession([job, None, job])

    await _persist_result(
        PersistFactory(session),  # type: ignore[arg-type]
        _claimed(),
        Settings(),
        parse_result,
        normalized,
        extraction,
        quality,
        "organizations/2/candidates/5/documents/10/generations/1/normalized-parse.json",
    )

    profile = next(item for item in session.added if isinstance(item, CandidateProfile))
    assert profile.manual_review_reasons_json
    assert document.processing_status == "manual_review"
    assert job.status == "manual_review"
    assert job.progress == 100


@pytest.mark.asyncio
async def test_nonretryable_failure_is_terminal_and_keeps_audit_actor() -> None:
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
        storage_path="organizations/2/candidates/5/file.pdf",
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
        locked_by="worker-1",
        created_by=77,
        created_at=now,
        updated_at=now,
    )
    job.document = document
    session = PersistSession([job])

    await _record_failure(
        PersistFactory(session),  # type: ignore[arg-type]
        _claimed(),
        Settings(),
        ProviderProcessingError(
            "llama_parse_request_failed",
            "LlamaParse rejected the document",
            retryable=False,
        ),
    )

    audit = next(item for item in session.added if isinstance(item, AuditLog))
    assert audit.actor_user_id == 77
    assert audit.action == "candidate_document.processing_failed"
    assert job.status == "failed"
    assert document.processing_status == "failed"


@pytest.mark.asyncio
async def test_persistence_rejects_already_persisted_generation() -> None:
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
        storage_path="organizations/2/candidates/5/file.pdf",
        document_version=1,
        processing_status="extracting",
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
        progress=75,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        created_at=now,
        updated_at=now,
    )
    job.document = document
    existing = ParsedDocument(
        id=30,
        organization_id=2,
        document_id=10,
        generation=1,
        normalized_text="existing",
        pages_json=[],
        sections_json=[],
        parse_metadata_json={},
        quality_signals_json={},
        parse_quality_score=90,
        schema_version="candidate-parse-v1",
        quality_version="parse-quality-v1",
        parser_provider="llamaparse",
        parser_version="agentic:latest",
        created_at=now,
    )
    normalized = normalize_provider_pages(_pages())
    extraction = _extraction_result()
    quality = assess_parse_quality(
        normalized, extraction.profile, manual_review_threshold=65
    )
    session = PersistSession([job, existing])

    with pytest.raises(StaleProcessingJobError, match="already been persisted"):
        await _persist_result(
            PersistFactory(session),  # type: ignore[arg-type]
            _claimed(),
            Settings(),
            _parse_result(),
            normalized,
            extraction,
            quality,
            "artifact.json",
        )

    assert session.added == []
    assert session.committed is False


@pytest.mark.asyncio
async def test_persistence_rejects_stale_document_generation() -> None:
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
        storage_path="organizations/2/candidates/5/file.pdf",
        document_version=1,
        processing_status="extracting",
        processing_generation=2,
        created_at=now,
        updated_at=now,
    )
    job = DocumentProcessingJob(
        id=20,
        organization_id=2,
        document_id=10,
        generation=1,
        status="processing",
        progress=75,
        attempt_count=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-1",
        created_at=now,
        updated_at=now,
    )
    job.document = document
    normalized = normalize_provider_pages(_pages())
    extraction = _extraction_result()
    quality = assess_parse_quality(
        normalized, extraction.profile, manual_review_threshold=65
    )
    session = PersistSession([job])

    with pytest.raises(StaleProcessingJobError, match="no longer current"):
        await _persist_result(
            PersistFactory(session),  # type: ignore[arg-type]
            _claimed(),
            Settings(),
            _parse_result(),
            normalized,
            extraction,
            quality,
            "artifact.json",
        )

    assert session.added == []
    assert session.committed is False
