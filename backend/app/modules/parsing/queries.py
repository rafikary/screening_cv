from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.candidate import Candidate, CandidateDocument
from app.models.parsing import CandidateProfile, ParsedDocument
from app.modules.parsing.schemas import (
    CandidateExperienceResponse,
    CandidateProfileResponse,
    CandidateSkillResponse,
    DetectedSectionResponse,
    ParsedDocumentResponse,
    ParsedPageResponse,
)


class ParseResultNotFoundError(LookupError):
    pass


def parsed_document_response(parsed: ParsedDocument) -> ParsedDocumentResponse:
    return ParsedDocumentResponse(
        id=parsed.id,
        organization_id=parsed.organization_id,
        document_id=parsed.document_id,
        generation=parsed.generation,
        normalized_text=parsed.normalized_text,
        pages=[ParsedPageResponse.model_validate(page) for page in parsed.pages_json],
        sections=[DetectedSectionResponse.model_validate(section) for section in parsed.sections_json],
        parse_metadata=parsed.parse_metadata_json,
        quality_signals=parsed.quality_signals_json,
        parse_quality_score=parsed.parse_quality_score,
        schema_version=parsed.schema_version,
        quality_version=parsed.quality_version,
        parser_provider=parsed.parser_provider,
        parser_version=parsed.parser_version,
        ocr_used=parsed.ocr_used,
        created_at=parsed.created_at,
    )


def candidate_profile_response(profile: CandidateProfile) -> CandidateProfileResponse:
    reasons = list(profile.manual_review_reasons_json)
    return CandidateProfileResponse(
        id=profile.id,
        organization_id=profile.organization_id,
        candidate_id=profile.candidate_id,
        source_document_id=profile.source_document_id,
        generation=profile.generation,
        status="manual_review" if reasons else "ready",
        summary=profile.summary,
        total_experience_months=profile.total_experience_months,
        education_level=profile.education_level,
        profile_schema_version=profile.profile_schema_version,
        extraction_provider=profile.extraction_provider,
        extraction_model=profile.extraction_model,
        extraction_prompt_version=profile.extraction_prompt_version,
        extraction_quality_score=profile.extraction_quality_score,
        parse_quality_score=profile.parsed_document.parse_quality_score,
        manual_review_reasons=reasons,
        experiences=[
            CandidateExperienceResponse(
                id=item.id,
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
            for item in profile.experiences
        ],
        skills=[
            CandidateSkillResponse(
                id=item.id,
                name=item.name,
                canonical_name=item.canonical_name,
                evidence_level=item.evidence_level,
                experience_months=item.experience_months,
                source_section=item.source_section,
                source_page=item.source_page,
                source_text=item.source_text,
            )
            for item in profile.skills
        ],
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


async def get_parsed_document(
    session: AsyncSession,
    organization_id: int,
    document_id: int,
    generation: int | None,
) -> ParsedDocumentResponse:
    statement = (
        select(ParsedDocument)
        .join(CandidateDocument, ParsedDocument.document_id == CandidateDocument.id)
        .where(
            ParsedDocument.organization_id == organization_id,
            ParsedDocument.document_id == document_id,
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.deleted_at.is_(None),
        )
    )
    if generation is not None:
        statement = statement.where(ParsedDocument.generation == generation)
    parsed = await session.scalar(
        statement.order_by(ParsedDocument.generation.desc(), ParsedDocument.id.desc()).limit(1)
    )
    if parsed is None:
        raise ParseResultNotFoundError("Parsed document result not found")
    return parsed_document_response(parsed)


async def get_candidate_profile(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
    *,
    document_id: int | None,
    generation: int | None,
) -> CandidateProfileResponse:
    statement = (
        select(CandidateProfile)
        .join(Candidate, CandidateProfile.candidate_id == Candidate.id)
        .join(CandidateDocument, CandidateProfile.source_document_id == CandidateDocument.id)
        .where(
            CandidateProfile.organization_id == organization_id,
            CandidateProfile.candidate_id == candidate_id,
            Candidate.organization_id == organization_id,
            Candidate.deleted_at.is_(None),
            CandidateDocument.organization_id == organization_id,
            CandidateDocument.deleted_at.is_(None),
        )
        .options(
            selectinload(CandidateProfile.parsed_document),
            selectinload(CandidateProfile.experiences),
            selectinload(CandidateProfile.skills),
        )
    )
    if document_id is not None:
        statement = statement.where(CandidateProfile.source_document_id == document_id)
    if generation is not None:
        statement = statement.where(CandidateProfile.generation == generation)
    profile = await session.scalar(
        statement.order_by(CandidateProfile.created_at.desc(), CandidateProfile.id.desc()).limit(1)
    )
    if profile is None:
        raise ParseResultNotFoundError("Candidate profile result not found")
    return candidate_profile_response(profile)
