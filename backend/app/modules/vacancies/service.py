import hashlib
from datetime import UTC, datetime
from pathlib import PurePath
from typing import cast
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter
from app.models.audit import AuditLog
from app.models.vacancy import (
    Vacancy,
    VacancyDocument,
    VacancyRequirement,
    VacancyRequirementVersion,
)
from app.modules.vacancies.extraction import (
    VacancyRequirementExtractor,
    source_text_hash,
)
from app.modules.vacancies.schemas import (
    ExtractionRequest,
    ExtractionResponse,
    PublishRequest,
    RequirementCollection,
    RequirementInput,
    RequirementResponse,
    RequirementSourceType,
    RequirementUpdateRequest,
    RequirementVersionResponse,
    RequirementVersionStatus,
    VacancyCreate,
    VacancyDocumentResponse,
    VacancyListResponse,
    VacancyPatch,
    VacancyResponse,
    VacancyStatus,
)


class VacancyNotFoundError(LookupError):
    pass


class RequirementVersionNotFoundError(LookupError):
    pass


class InvalidVacancyDocument(ValueError):
    pass


ALLOWED_DOCUMENTS = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    },
}


def _iso(value: object) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _requirement_response(requirement: VacancyRequirement) -> RequirementResponse:
    return RequirementResponse(
        id=requirement.id,
        type=requirement.requirement_type,
        name=requirement.name,
        canonical_name=requirement.canonical_name,
        description=requirement.description,
        required=requirement.is_required,
        weight=requirement.weight,
        minimum_value=requirement.minimum_value,
        unit=requirement.unit,
        evidence=requirement.evidence,
        metadata=requirement.metadata_json or {},
    )


def _version_response(version: VacancyRequirementVersion | None) -> RequirementVersionResponse | None:
    if version is None:
        return None
    return RequirementVersionResponse(
        id=version.id,
        version_number=version.version_number,
        status=cast(RequirementVersionStatus, version.status),
        source_type=cast(RequirementSourceType, version.source_type),
        source_document_id=version.source_document_id,
        schema_version=version.schema_version,
        extraction_provider=version.extraction_provider,
        extraction_model=version.extraction_model,
        extraction_prompt_version=version.extraction_prompt_version,
        requirements=[_requirement_response(item) for item in version.requirements],
        created_at=_iso(version.created_at),
        approved_at=_iso(version.approved_at) if version.approved_at else None,
    )


def _active_version(vacancy: Vacancy) -> VacancyRequirementVersion | None:
    if not vacancy.requirement_versions:
        return None
    if vacancy.active_requirement_version is not None:
        for version in vacancy.requirement_versions:
            if version.version_number == vacancy.active_requirement_version:
                return version
    published = [version for version in vacancy.requirement_versions if version.status == "published"]
    return max(published or vacancy.requirement_versions, key=lambda item: item.version_number)


def _vacancy_response(vacancy: Vacancy) -> VacancyResponse:
    version = _active_version(vacancy)
    return VacancyResponse(
        id=vacancy.id,
        organization_id=vacancy.organization_id,
        title=vacancy.title,
        department=vacancy.department,
        description=vacancy.description,
        status=cast(VacancyStatus, vacancy.status),
        source_document_id=vacancy.source_document_id,
        requirement_schema_version=vacancy.requirement_schema_version,
        active_requirement_version=vacancy.active_requirement_version,
        created_by=vacancy.created_by,
        created_at=_iso(vacancy.created_at),
        updated_at=_iso(vacancy.updated_at),
        requirement_version=_version_response(version),
    )


def _document_response(document: VacancyDocument) -> VacancyDocumentResponse:
    return VacancyDocumentResponse(
        id=document.id,
        vacancy_id=document.vacancy_id,
        file_name=document.file_name,
        mime_type=document.mime_type,
        file_size=document.file_size,
        file_hash=document.file_hash,
        storage_bucket=document.storage_bucket,
        document_version=document.document_version,
        created_at=_iso(document.created_at),
    )


def _validated_requirements(items: list[RequirementInput], *, publish: bool = False) -> list[RequirementInput]:
    collection = RequirementCollection(requirements=items)
    if publish:
        collection.validate_publish_weights()
    return collection.requirements


async def _audit(
    session: AsyncSession,
    organization_id: int,
    actor_user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int,
    metadata: dict[str, object] | None = None,
) -> None:
    session.add(
        AuditLog(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            metadata_json=metadata or {},
        )
    )


async def _get_vacancy(session: AsyncSession, organization_id: int, vacancy_id: int) -> Vacancy:
    statement = (
        select(Vacancy)
        .where(Vacancy.id == vacancy_id, Vacancy.organization_id == organization_id)
        .options(selectinload(Vacancy.requirement_versions).selectinload(VacancyRequirementVersion.requirements))
    )
    vacancy = await session.scalar(statement)
    if vacancy is None:
        raise VacancyNotFoundError("Vacancy not found")
    return vacancy


async def _validate_source_document(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    document_id: int | None,
) -> None:
    if document_id is None:
        return
    document = await session.scalar(
        select(VacancyDocument).where(
            VacancyDocument.id == document_id,
            VacancyDocument.organization_id == organization_id,
            VacancyDocument.vacancy_id == vacancy_id,
        )
    )
    if document is None:
        raise ValueError("Source document does not belong to this vacancy")


async def list_vacancies(
    session: AsyncSession,
    organization_id: int,
    limit: int,
    offset: int,
) -> VacancyListResponse:
    statement = (
        select(Vacancy)
        .where(
            Vacancy.organization_id == organization_id,
            Vacancy.status != "archived",
        )
        .order_by(Vacancy.updated_at.desc(), Vacancy.id.desc())
        .offset(offset)
        .limit(limit)
        .options(selectinload(Vacancy.requirement_versions).selectinload(VacancyRequirementVersion.requirements))
    )
    vacancies = list(await session.scalars(statement))
    return VacancyListResponse(items=[_vacancy_response(item) for item in vacancies], limit=limit, offset=offset)


async def get_vacancy(session: AsyncSession, organization_id: int, vacancy_id: int) -> VacancyResponse:
    return _vacancy_response(await _get_vacancy(session, organization_id, vacancy_id))


async def create_vacancy(
    session: AsyncSession,
    organization_id: int,
    actor_user_id: int | None,
    payload: VacancyCreate,
) -> VacancyResponse:
    vacancy = Vacancy(
        organization_id=organization_id,
        title=payload.title,
        department=payload.department,
        description=payload.description,
        created_by=actor_user_id,
    )
    session.add(vacancy)
    await session.flush()
    await _audit(session, organization_id, actor_user_id, "vacancy.created", "vacancy", vacancy.id)
    await session.commit()
    return await get_vacancy(session, organization_id, vacancy.id)


async def update_vacancy(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    payload: VacancyPatch,
) -> VacancyResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(vacancy, key, value)
    await _audit(session, organization_id, actor_user_id, "vacancy.updated", "vacancy", vacancy.id, {"fields": list(changes)})
    await session.commit()
    return await get_vacancy(session, organization_id, vacancy.id)


async def upload_vacancy_document(
    session: AsyncSession,
    storage: SupabaseStorageAdapter,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    file_name: str,
    content_type: str | None,
    content: bytes,
) -> VacancyDocumentResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    safe_name = PurePath(file_name).name
    suffix = PurePath(safe_name).suffix.lower()
    allowed_types = ALLOWED_DOCUMENTS.get(suffix)
    if not safe_name or not allowed_types or (content_type and content_type not in allowed_types):
        raise InvalidVacancyDocument("Only PDF and DOCX vacancy documents are supported")
    if not content:
        raise InvalidVacancyDocument("Vacancy document is empty")
    if len(content) > settings.vacancy_max_upload_bytes:
        raise InvalidVacancyDocument("Vacancy document exceeds the configured size limit")

    file_hash = hashlib.sha256(content).hexdigest()
    existing = await session.scalar(
        select(VacancyDocument).where(
            VacancyDocument.organization_id == organization_id,
            VacancyDocument.vacancy_id == vacancy_id,
            VacancyDocument.file_hash == file_hash,
        )
    )
    if existing is not None:
        return _document_response(existing)

    current_version = await session.scalar(
        select(func.coalesce(func.max(VacancyDocument.document_version), 0)).where(
            VacancyDocument.organization_id == organization_id,
            VacancyDocument.vacancy_id == vacancy_id,
        )
    )
    document_version = int(current_version or 0) + 1
    bucket = settings.supabase_vacancy_bucket
    storage_path = f"organizations/{organization_id}/vacancies/{vacancy_id}/documents/{uuid4()}-{safe_name}"
    await storage.upload(bucket, storage_path, content, content_type=content_type or "application/octet-stream")

    document = VacancyDocument(
        organization_id=organization_id,
        vacancy_id=vacancy.id,
        file_name=safe_name,
        mime_type=content_type or "application/octet-stream",
        file_size=len(content),
        file_hash=file_hash,
        storage_bucket=bucket,
        storage_path=storage_path,
        document_version=document_version,
        created_by=actor_user_id,
    )
    session.add(document)
    try:
        await session.flush()
        vacancy.source_document_id = document.id
        await _audit(session, organization_id, actor_user_id, "vacancy.document_uploaded", "vacancy", vacancy.id, {"document_id": document.id})
        await session.commit()
    except Exception:
        await session.rollback()
        await storage.delete(bucket, storage_path)
        raise
    return _document_response(document)


async def extract_requirements(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    payload: ExtractionRequest | None,
) -> ExtractionResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    source_text = (payload.source_text if payload else None) or vacancy.description
    source_document_id = payload.source_document_id if payload else vacancy.source_document_id
    await _validate_source_document(session, organization_id, vacancy_id, source_document_id)
    if not source_text.strip():
        raise ValueError("Vacancy description or source_text is required for extraction")

    extractor = VacancyRequirementExtractor(settings)
    extracted, provider = await extractor.extract(source_text)
    requirements = _validated_requirements(extracted.requirements)
    next_version = int(
        await session.scalar(
            select(func.coalesce(func.max(VacancyRequirementVersion.version_number), 0)).where(
                VacancyRequirementVersion.organization_id == organization_id,
                VacancyRequirementVersion.vacancy_id == vacancy_id,
            )
        )
        or 0
    ) + 1
    version = VacancyRequirementVersion(
        organization_id=organization_id,
        vacancy_id=vacancy_id,
        version_number=next_version,
        status="draft",
        source_type="extraction",
        source_document_id=source_document_id,
        schema_version=vacancy.requirement_schema_version,
        extraction_provider=provider["provider"],
        extraction_model=provider["model"],
        extraction_prompt_version=provider["prompt_version"],
        source_text_hash=source_text_hash(source_text),
        created_by=actor_user_id,
    )
    version.requirements = [_requirement_model(organization_id, item) for item in requirements]
    session.add(version)
    await session.flush()
    await _audit(
        session,
        organization_id,
        actor_user_id,
        "vacancy.requirements_extracted",
        "vacancy",
        vacancy_id,
        {"version_number": next_version, "provider": provider["provider"]},
    )
    await session.commit()
    response = _version_response(version)
    assert response is not None
    return ExtractionResponse(vacancy_id=vacancy_id, version=response)


def _requirement_model(organization_id: int, item: RequirementInput) -> VacancyRequirement:
    return VacancyRequirement(
        organization_id=organization_id,
        requirement_type=item.requirement_type,
        name=item.name,
        canonical_name=item.canonical_name,
        description=item.description,
        is_required=item.required,
        weight=item.weight,
        minimum_value=item.minimum_value,
        unit=item.unit,
        evidence=item.evidence,
        metadata_json=item.metadata,
    )


async def update_requirements(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    payload: RequirementUpdateRequest,
) -> ExtractionResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    requirements = _validated_requirements(payload.requirements)
    await _validate_source_document(session, organization_id, vacancy_id, payload.source_document_id)
    next_version = int(
        await session.scalar(
            select(func.coalesce(func.max(VacancyRequirementVersion.version_number), 0)).where(
                VacancyRequirementVersion.organization_id == organization_id,
                VacancyRequirementVersion.vacancy_id == vacancy_id,
            )
        )
        or 0
    ) + 1
    version = VacancyRequirementVersion(
        organization_id=organization_id,
        vacancy_id=vacancy_id,
        version_number=next_version,
        status="draft",
        source_type="manual",
        source_document_id=payload.source_document_id,
        schema_version=vacancy.requirement_schema_version,
        created_by=actor_user_id,
    )
    version.requirements = [_requirement_model(organization_id, item) for item in requirements]
    session.add(version)
    await session.flush()
    await _audit(session, organization_id, actor_user_id, "vacancy.requirements_updated", "vacancy", vacancy_id, {"version_number": next_version})
    await session.commit()
    response = _version_response(version)
    assert response is not None
    return ExtractionResponse(vacancy_id=vacancy_id, version=response)


async def publish_vacancy(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
    payload: PublishRequest | None,
) -> VacancyResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    if vacancy.status == "archived":
        raise ValueError("Archived vacancy cannot be published")
    version_number = payload.version_number if payload and payload.version_number else None
    statement = (
        select(VacancyRequirementVersion)
        .where(
            VacancyRequirementVersion.organization_id == organization_id,
            VacancyRequirementVersion.vacancy_id == vacancy_id,
            VacancyRequirementVersion.status == "draft",
        )
        .options(selectinload(VacancyRequirementVersion.requirements))
        .order_by(VacancyRequirementVersion.version_number.desc())
    )
    versions = list(await session.scalars(statement))
    version = next((item for item in versions if item.version_number == version_number), None) if version_number else (versions[0] if versions else None)
    if version is None:
        raise RequirementVersionNotFoundError("Draft requirement version not found")
    requirements = [
        RequirementInput(
            type=item.requirement_type,
            name=item.name,
            canonical_name=item.canonical_name,
            description=item.description,
            required=item.is_required,
            weight=item.weight,
            minimum_value=item.minimum_value,
            unit=item.unit,
            evidence=item.evidence,
            metadata=item.metadata_json or {},
        )
        for item in version.requirements
    ]
    _validated_requirements(requirements, publish=True)
    await session.execute(
        update(VacancyRequirementVersion)
        .where(
            VacancyRequirementVersion.vacancy_id == vacancy_id,
            VacancyRequirementVersion.organization_id == organization_id,
            VacancyRequirementVersion.status == "published",
        )
        .values(status="archived")
    )
    version.status = "published"
    version.approved_by = actor_user_id
    version.approved_at = datetime.now(UTC)
    vacancy.status = "published"
    vacancy.active_requirement_version = version.version_number
    await _audit(session, organization_id, actor_user_id, "vacancy.published", "vacancy", vacancy_id, {"version_number": version.version_number})
    await session.commit()
    return await get_vacancy(session, organization_id, vacancy_id)


async def archive_vacancy(
    session: AsyncSession,
    organization_id: int,
    vacancy_id: int,
    actor_user_id: int | None,
) -> VacancyResponse:
    vacancy = await _get_vacancy(session, organization_id, vacancy_id)
    vacancy.status = "archived"
    await _audit(session, organization_id, actor_user_id, "vacancy.archived", "vacancy", vacancy_id)
    await session.commit()
    return await get_vacancy(session, organization_id, vacancy_id)
