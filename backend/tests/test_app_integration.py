import httpx
import pytest

from app.core.dependencies import get_storage_adapter
from app.main import app


def test_phase_zero_health_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/health" in paths
    assert "/api/v1/health/database" in paths
    assert "/api/v1/health/storage" in paths


def test_existing_frontend_routes_remain_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/jobs" in paths
    assert "/api/candidates" in paths
    assert "/api/screen" in paths


@pytest.mark.asyncio
async def test_legacy_health_reports_openai_configuration_contract() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.get("/api/health")

    assert response.status_code == 200
    assert set(response.json()) == {"status", "jobs", "candidates", "openaiConfigured"}


def test_phase_one_vacancy_routes_are_registered() -> None:
    paths = app.openapi()["paths"]
    assert "/api/v1/vacancies" in paths
    assert "/api/v1/vacancies/{vacancy_id}" in paths
    assert "/api/v1/vacancies/{vacancy_id}/documents" in paths
    assert "/api/v1/vacancies/{vacancy_id}/extract-requirements" in paths
    assert "/api/v1/vacancies/{vacancy_id}/requirements" in paths
    assert "/api/v1/vacancies/{vacancy_id}/publish" in paths
    assert "/api/v1/vacancies/{vacancy_id}/archive" in paths
    delete_operation = paths["/api/v1/vacancies/{vacancy_id}"]["delete"]
    assert "200" in delete_operation["responses"]
    assert any(
        parameter.get("name") == "X-Organization-Id"
        for parameter in delete_operation.get("parameters", [])
    )


def test_phase_two_candidate_document_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/candidates" in paths
    assert "/api/v1/candidates/intake" in paths
    assert "/api/v1/candidates/{candidate_id}" in paths
    assert "/api/v1/candidates/{candidate_id}/documents" in paths
    assert "/api/v1/documents/{document_id}" in paths
    assert "/api/v1/documents/{document_id}/status" in paths
    assert "/api/v1/documents/{document_id}/reprocess" in paths


def test_phase_three_parse_and_profile_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/documents/{document_id}/parse" in paths
    assert "/api/v1/candidates/{candidate_id}/profile" in paths


def test_phase_five_retrieval_route_is_registered_and_organization_scoped() -> None:
    path = "/api/v1/vacancies/{vacancy_id}/candidates/{candidate_id}/evidence"
    operation = app.openapi()["paths"][path]["post"]

    assert any(
        parameter.get("name") == "X-Organization-Id"
        for parameter in operation.get("parameters", [])
    )
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/EvidenceRetrievalResponse"
    }


def test_phase_six_screening_routes_are_registered_and_scoped() -> None:
    paths = app.openapi()["paths"]
    expected = {
        ("/api/v1/vacancies/{vacancy_id}/screenings", "post", "202"),
        ("/api/v1/screening-runs/{run_id}", "get", "200"),
        ("/api/v1/screening-runs/{run_id}/retry", "post", "202"),
        ("/api/v1/screening-runs/{run_id}/evidence", "get", "200"),
        ("/api/v1/vacancies/{vacancy_id}/ranking", "get", "200"),
        ("/api/v1/candidates/{candidate_id}/screenings", "get", "200"),
        ("/api/v1/candidates/{candidate_id}/smart-match", "post", "202"),
    }
    for path, method, response_code in expected:
        operation = paths[path][method]
        assert response_code in operation["responses"]
        assert any(
            parameter.get("name") == "X-Organization-Id"
            for parameter in operation.get("parameters", [])
        )

    run_schema = app.openapi()["components"]["schemas"]["ScreeningRunResponse"]
    assert "orchestrator_version" in run_schema["properties"]
    assert "orchestration_details" in run_schema["properties"]
    assert "competitiveness_score" in run_schema["properties"]
    assert "eligibility_status" in run_schema["properties"]
    assert "must_have_met" in run_schema["properties"]
    assert "must_have_total" in run_schema["properties"]
    assert "critical_missing" in run_schema["properties"]
    assert "unclear_requirements" in run_schema["properties"]
    assert "strengths" in run_schema["properties"]
    assert "scoring_profile" in run_schema["properties"]
    assert "scoring_dimensions" in run_schema["properties"]
    assert "confidence_details" in run_schema["properties"]
    assert "critic_version" in run_schema["properties"]
    assert "evidence_critic" in run_schema["properties"]
    assert "recruiter_summary" in run_schema["properties"]
    criterion_schema = app.openapi()["components"]["schemas"][
        "ScreeningCriterionResponse"
    ]
    assert "score_dimension" in criterion_schema["properties"]
    assert "configured_weight" in criterion_schema["properties"]
    assert "specialist_name" in criterion_schema["properties"]
    assert "specialist_version" in criterion_schema["properties"]
    assert "specialist_analysis" in criterion_schema["properties"]


def test_phase_seven_review_feedback_routes_are_registered_and_scoped() -> None:
    paths = app.openapi()["paths"]
    expected = {
        ("/api/v1/vacancies/{vacancy_id}/review-board", "get", "200", False),
        ("/api/v1/screening-runs/{run_id}/decision", "post", "201", True),
        ("/api/v1/screening-runs/{run_id}/feedback", "post", "201", True),
        ("/api/v1/screening-runs/{run_id}/feedback", "get", "200", False),
        (
            "/api/v1/vacancies/{vacancy_id}/evaluation-export",
            "get",
            "200",
            True,
        ),
    }
    for path, method, response_code, actor_required in expected:
        operation = paths[path][method]
        assert response_code in operation["responses"]
        parameters = operation.get("parameters", [])
        assert any(
            parameter.get("name") == "X-Organization-Id" for parameter in parameters
        )
        actor_parameter = next(
            (
                parameter
                for parameter in parameters
                if parameter.get("name") == "X-User-Id"
            ),
            None,
        )
        assert (actor_parameter is not None) is actor_required


@pytest.mark.asyncio
async def test_phase_seven_mutation_requires_actor_header_before_database() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/screening-runs/90/decision",
            headers={"X-Organization-Id": "2"},
            json={"decision": "interview", "rationale": "Proceed."},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "X-User-Id header is required"


def test_candidate_document_responses_do_not_expose_private_storage_fields() -> None:
    schemas = app.openapi()["components"]["schemas"]
    document_properties = schemas["CandidateDocumentResponse"]["properties"]
    assert "storage_path" not in document_properties
    assert "storage_bucket" not in document_properties
    assert "file_hash" not in document_properties
    candidate_list_properties = schemas["CandidateListItem"]["properties"]
    assert "email" not in candidate_list_properties
    assert "phone" not in candidate_list_properties
    parsed_properties = schemas["ParsedDocumentResponse"]["properties"]
    assert "raw_parse_storage_path" not in parsed_properties
    assert "raw_parse_storage_bucket" not in parsed_properties
    assert "provider_job_id" not in parsed_properties
    profile_properties = schemas["CandidateProfileResponse"]["properties"]
    assert "gender" not in profile_properties
    assert "birth_date" not in profile_properties
    assert "religion" not in profile_properties
    retrieval_properties = schemas["EvidenceRetrievalResponse"]["properties"]
    assert "collection_name" not in retrieval_properties
    evidence_properties = schemas["RetrievedEvidence"]["properties"]
    assert "vector_store_id" not in evidence_properties
    assert "content_hash" not in evidence_properties


def test_all_vacancy_routes_require_organization_scope() -> None:
    vacancy_paths = {
        path: operations
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/v1/vacancies")
    }

    assert vacancy_paths
    for operations in vacancy_paths.values():
        for operation in operations.values():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            parameters = operation.get("parameters", [])
            assert any(
                parameter.get("name") == "X-Organization-Id" for parameter in parameters
            )


def test_all_phase_two_routes_require_organization_scope() -> None:
    phase_two_paths = {
        path: operations
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(("/api/v1/candidates", "/api/v1/documents"))
    }
    assert phase_two_paths
    for operations in phase_two_paths.values():
        for operation in operations.values():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            assert any(
                parameter.get("name") == "X-Organization-Id"
                for parameter in operation.get("parameters", [])
            )


@pytest.mark.asyncio
async def test_vacancy_api_requires_organization_scope() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/api/v1/vacancies",
            json={"title": "Backend Developer", "description": "Build APIs."},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "X-Organization-Id header is required"


@pytest.mark.asyncio
async def test_storage_health_endpoint_does_not_expose_credentials() -> None:
    class FakeStorage:
        async def health(self) -> dict[str, object]:
            return {"status": "not_configured", "configured": False}

    async def fake_storage_adapter() -> FakeStorage:
        return FakeStorage()

    app.dependency_overrides[get_storage_adapter] = fake_storage_adapter
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            response = await client.get("/api/v1/health/storage")
    finally:
        app.dependency_overrides.pop(get_storage_adapter, None)

    assert response.status_code == 200
    assert response.json()["storage"]["status"] == "not_configured"
    assert "SUPABASE_SERVICE_ROLE_KEY" not in response.text
