from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.supabase import SupabaseStorageAdapter
from app.models.audit import AuditLog
from app.models.candidate import Candidate, CandidateDocument
from app.models.screening import ScreeningRun
from app.modules.candidates.schemas import (
    CandidateCreate,
    CandidateDocumentSummary,
    CandidateListItem,
    CandidateListResponse,
    CandidatePatch,
    CandidateResponse,
)
from app.modules.indexing.vector_store import VectorStore


class CandidateNotFoundError(LookupError):
    pass


def _live_documents(candidate: Candidate) -> list[CandidateDocument]:
    return [document for document in candidate.documents if document.deleted_at is None]


def _document_summary(document: CandidateDocument) -> CandidateDocumentSummary:
    return CandidateDocumentSummary(
        id=document.id,
        file_name=document.file_name,
        mime_type=document.mime_type,
        file_size=document.file_size,
        document_version=document.document_version,
        processing_status=document.processing_status,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _candidate_list_item(candidate: Candidate) -> CandidateListItem:
    documents = _live_documents(candidate)
    latest = max(documents, key=lambda item: item.document_version, default=None)
    return CandidateListItem(
        id=candidate.id,
        display_name=candidate.display_name,
        location=candidate.location,
        status=candidate.status,
        document_count=len(documents),
        latest_document_status=latest.processing_status if latest else None,
        created_at=candidate.created_at,
        updated_at=candidate.updated_at,
    )


def candidate_response(candidate: Candidate) -> CandidateResponse:
    documents = sorted(
        _live_documents(candidate), key=lambda item: item.document_version, reverse=True
    )
    list_item = _candidate_list_item(candidate)
    return CandidateResponse(
        **list_item.model_dump(),
        organization_id=candidate.organization_id,
        email=candidate.email,
        phone=candidate.phone,
        created_by=candidate.created_by,
        documents=[_document_summary(document) for document in documents],
    )


async def record_audit(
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


async def get_candidate_model(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
    *,
    include_deleted: bool = False,
    lock: bool = False,
    include_jobs: bool = False,
) -> Candidate:
    statement = select(Candidate).where(
        Candidate.id == candidate_id,
        Candidate.organization_id == organization_id,
    )
    if not include_deleted:
        statement = statement.where(Candidate.deleted_at.is_(None))
    loader = selectinload(Candidate.documents)
    if include_jobs:
        loader = loader.selectinload(CandidateDocument.processing_jobs)
    statement = statement.options(loader)
    if lock:
        statement = statement.with_for_update(of=Candidate)
    candidate = await session.scalar(statement)
    if candidate is None:
        raise CandidateNotFoundError("Candidate not found")
    return candidate


async def create_candidate(
    session: AsyncSession,
    organization_id: int,
    actor_user_id: int | None,
    payload: CandidateCreate,
) -> CandidateResponse:
    candidate = Candidate(
        organization_id=organization_id,
        display_name=payload.display_name,
        email=payload.email,
        phone=payload.phone,
        location=payload.location,
        status="active",
        created_by=actor_user_id,
    )
    session.add(candidate)
    await session.flush()
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate.created",
        "candidate",
        candidate.id,
    )
    await session.commit()
    return candidate_response(
        await get_candidate_model(session, organization_id, candidate.id)
    )


async def list_candidates(
    session: AsyncSession,
    organization_id: int,
    *,
    limit: int,
    offset: int,
    search: str | None,
) -> CandidateListResponse:
    filters = [
        Candidate.organization_id == organization_id,
        Candidate.deleted_at.is_(None),
    ]
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                Candidate.display_name.ilike(pattern),
                Candidate.email.ilike(pattern),
                Candidate.location.ilike(pattern),
            )
        )
    total = int(
        await session.scalar(select(func.count(Candidate.id)).where(*filters)) or 0
    )
    candidates = list(
        await session.scalars(
            select(Candidate)
            .where(*filters)
            .options(selectinload(Candidate.documents))
            .order_by(Candidate.updated_at.desc(), Candidate.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return CandidateListResponse(
        items=[_candidate_list_item(candidate) for candidate in candidates],
        total=total,
        limit=limit,
        offset=offset,
    )


async def get_candidate(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
) -> CandidateResponse:
    return candidate_response(
        await get_candidate_model(session, organization_id, candidate_id)
    )


async def update_candidate(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
    actor_user_id: int | None,
    payload: CandidatePatch,
) -> CandidateResponse:
    candidate = await get_candidate_model(
        session, organization_id, candidate_id, lock=True
    )
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(candidate, key, value)
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate.updated",
        "candidate",
        candidate.id,
        {"fields": sorted(changes)},
    )
    await session.commit()
    return candidate_response(
        await get_candidate_model(session, organization_id, candidate.id)
    )


async def archive_candidate(
    session: AsyncSession,
    organization_id: int,
    candidate_id: int,
    actor_user_id: int | None,
) -> None:
    candidate = await get_candidate_model(
        session,
        organization_id,
        candidate_id,
        include_deleted=True,
        lock=True,
        include_jobs=True,
    )
    if candidate.deleted_at is not None:
        return

    archived_at = datetime.now(UTC)
    candidate.status = "archived"
    candidate.deleted_at = archived_at
    for document in _live_documents(candidate):
        for job in document.processing_jobs:
            if job.status in {"queued", "processing"}:
                job.status = "cancelled"
                job.completed_at = archived_at
                job.locked_by = None
                job.locked_at = None
                job.lease_expires_at = None
        if document.processing_status in {
            "queued",
            "processing",
            "downloading",
            "parsing",
            "normalizing",
            "extracting",
        }:
            document.processing_status = "failed"
            document.failure_code = "candidate_archived"
            document.failure_message = (
                "Processing was cancelled because the candidate was archived"
            )
    await session.execute(
        update(ScreeningRun)
        .where(
            ScreeningRun.organization_id == organization_id,
            ScreeningRun.candidate_id == candidate.id,
            ScreeningRun.status.in_(("queued", "processing")),
        )
        .values(
            status="cancelled",
            completed_at=archived_at,
            locked_by=None,
            locked_at=None,
            lease_expires_at=None,
            failure_code="candidate_archived",
            failure_message="Screening was cancelled because the candidate was archived",
        )
    )
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate.archived",
        "candidate",
        candidate.id,
    )
    await session.commit()


async def delete_candidate(
    session: AsyncSession,
    storage: SupabaseStorageAdapter,
    vector_store: VectorStore,
    organization_id: int,
    candidate_id: int,
    actor_user_id: int | None,
) -> None:
    candidate = await get_candidate_model(
        session,
        organization_id,
        candidate_id,
        include_deleted=True,
    )
    document_ids = [document.id for document in _live_documents(candidate)]

    # Archive first so workers cannot create new artifacts while deletion runs.
    await archive_candidate(session, organization_id, candidate_id, actor_user_id)

    from app.modules.documents.service import delete_candidate_document

    for document_id in document_ids:
        await delete_candidate_document(
            session,
            storage,
            vector_store,
            organization_id,
            document_id,
            actor_user_id,
        )
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "candidate.deleted",
        "candidate",
        candidate_id,
        {"document_count": len(document_ids)},
    )
    await session.commit()
