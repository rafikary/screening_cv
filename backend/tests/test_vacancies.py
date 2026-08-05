from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import asyncpg

from app.core.settings import Settings
from app.models.vacancy import VacancyRequirementVersion
from app.modules.vacancies.extraction import (
    VacancyExtractionResult,
    VacancyRequirementExtractor,
)
from app.modules.vacancies.schemas import RequirementCollection, RequirementInput
from app.modules.vacancies.service import list_vacancies


def _requirement(name: str, weight: str) -> RequirementInput:
    return RequirementInput(type="skill", name=name, weight=Decimal(weight))


def test_requirement_collection_rejects_total_above_100() -> None:
    with pytest.raises(ValidationError, match="must not exceed 100"):
        RequirementCollection(
            requirements=[_requirement("Python", "60"), _requirement("FastAPI", "60")]
        )


def test_published_requirements_must_total_exactly_100() -> None:
    requirements = RequirementCollection(
        requirements=[_requirement("Python", "50"), _requirement("FastAPI", "40")]
    )
    with pytest.raises(ValueError, match="exactly 100"):
        requirements.validate_publish_weights()


def test_requirement_weights_match_database_precision() -> None:
    requirements = RequirementCollection(
        requirements=[
            _requirement("Python", "33.33"),
            _requirement("FastAPI", "33.33"),
            _requirement("PostgreSQL", "33.34"),
        ]
    )
    requirements.validate_publish_weights()

    with pytest.raises(ValidationError):
        RequirementInput(type="skill", name="Python", weight=Decimal("33.333"))


def test_requirement_schema_accepts_achievement_type() -> None:
    requirement = RequirementInput(
        type="achievement",
        name="Demonstrated measurable impact",
        weight=Decimal(10),
    )

    assert requirement.requirement_type == "achievement"


def test_skill_requirements_are_always_optional() -> None:
    skill = RequirementInput(
        type="skill",
        name="Python",
        required=True,
        weight=Decimal(50),
    )
    experience = RequirementInput(
        type="experience",
        name="Relevant experience",
        required=True,
        weight=Decimal(50),
    )

    assert skill.required is False
    assert experience.required is True


@pytest.mark.parametrize(
    "name",
    [
        "Strong culture fit",
        "Cultural alignment with our team",
        "Cocok dengan budaya perusahaan",
    ],
)
def test_requirement_schema_rejects_culture_fit(name: str) -> None:
    with pytest.raises(ValidationError, match="Culture fit cannot be used"):
        RequirementInput(type="custom", name=name, weight=Decimal(100))


def test_fallback_omits_culture_fit_and_preserves_observable_behavior() -> None:
    extractor = VacancyRequirementExtractor(Settings(_env_file=None))

    result = extractor._fallback(
        "Project Manager\nStrong culture fit\nWork with cross-functional stakeholders"
    )

    assert len(result.requirements) == 1
    assert "cross-functional stakeholders" in (result.requirements[0].evidence or "")
    assert "culture fit" not in (result.requirements[0].evidence or "").lower()


def test_fallback_rejects_vacancy_with_only_culture_fit() -> None:
    extractor = VacancyRequirementExtractor(Settings(_env_file=None))

    with pytest.raises(ValueError, match="observable requirement"):
        extractor._fallback("Culture fit")


def test_publish_timestamp_is_bound_as_postgresql_timezone_aware() -> None:
    statement = (
        update(VacancyRequirementVersion)
        .where(VacancyRequirementVersion.id == 1)
        .values(approved_at=datetime.now(UTC))
    )

    sql = str(statement.compile(dialect=asyncpg.dialect()))

    assert "approved_at=$1::TIMESTAMP WITH TIME ZONE" in sql
    assert VacancyRequirementVersion.__table__.c.approved_at.type.timezone is True


@pytest.mark.asyncio
async def test_list_vacancies_excludes_archived_vacancies() -> None:
    class EmptyScalars:
        def __iter__(self):
            return iter(())

    class SessionStub:
        statement = None

        async def scalars(self, statement):
            self.statement = statement
            return EmptyScalars()

    session = SessionStub()
    result = await list_vacancies(session, organization_id=7, limit=50, offset=0)
    sql = str(session.statement.compile(dialect=asyncpg.dialect()))

    assert result.items == []
    assert "vacancies.status != $2::VARCHAR" in sql


@pytest.mark.asyncio
async def test_fallback_extraction_returns_valid_auditable_contract() -> None:
    extractor = VacancyRequirementExtractor(Settings(screening_disable_ai=True))
    result, provider = await extractor.extract(
        "Backend Developer\nPython and FastAPI\nMinimum 2 years experience"
    )

    assert result.job_title == "Backend Developer"
    assert result.requirements
    assert sum(item.weight for item in result.requirements) == Decimal(100)
    assert all(item.weight.as_tuple().exponent >= -2 for item in result.requirements)
    assert all(
        item.required is False
        for item in result.requirements
        if item.requirement_type == "skill"
    )
    assert provider == {
        "provider": "deterministic-fallback",
        "model": "none",
        "prompt_version": "vacancy-requirements-openai-v5",
    }
    assert any(item.requirement_type == "experience" for item in result.requirements)


@pytest.mark.asyncio
async def test_fallback_extraction_detects_education_and_achievement_requirements() -> (
    None
):
    extractor = VacancyRequirementExtractor(Settings(screening_disable_ai=True))
    result, _provider = await extractor.extract(
        "Backend Engineer\nBachelor in Computer Science or equivalent experience\n"
        "Proven track record reducing API latency and improving performance"
    )

    requirement_types = {item.requirement_type for item in result.requirements}
    assert "education" in requirement_types
    assert "achievement" in requirement_types
    assert sum(item.weight for item in result.requirements) == Decimal(100)


@pytest.mark.asyncio
async def test_fallback_extraction_detects_domain_without_erp_keyword() -> None:
    extractor = VacancyRequirementExtractor(Settings(screening_disable_ai=True))
    result, _provider = await extractor.extract(
        "Business Systems Engineer\nBuild purchase order, inventory tracking, "
        "approval workflow, and vendor management modules"
    )

    domain = next(
        item
        for item in result.requirements
        if item.requirement_type == "domain_knowledge"
    )
    assert domain.required is False
    assert "purchase order" in (domain.evidence or "").lower()
    assert sum(item.weight for item in result.requirements) == Decimal(100)


@pytest.mark.asyncio
async def test_invalid_provider_schema_is_not_silently_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = VacancyRequirementExtractor(Settings(openai_api_key="configured"))

    async def invalid_provider(_source_text: str) -> VacancyExtractionResult:
        raise ValueError("provider returned invalid structured output")

    monkeypatch.setattr(extractor, "_extract_with_openai", invalid_provider)
    with pytest.raises(ValueError, match="invalid structured output"):
        await extractor.extract("Backend Developer")
