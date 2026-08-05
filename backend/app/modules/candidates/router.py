from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    get_actor_user_id,
    get_app_settings,
    get_organization_id,
    get_required_db_session,
    get_storage_adapter,
    get_vector_store_adapter,
)
from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter
from app.modules.candidates.schemas import (
    CandidateCreate,
    CandidateIntakeResponse,
    CandidateListResponse,
    CandidatePatch,
    CandidateResponse,
)
from app.modules.candidates.service import (
    CandidateNotFoundError,
    archive_candidate,
    create_candidate,
    delete_candidate,
    get_candidate,
    list_candidates,
    update_candidate,
)
from app.modules.documents.service import (
    CandidateDocumentStorageError,
    upload_candidate_document,
)
from app.modules.indexing.vector_store import ChromaVectorStore
from app.utils.files import InvalidUpload, UploadTooLarge, read_validated_upload

router = APIRouter(prefix="/api/v1/candidates", tags=["candidates"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
ActorUserId = Annotated[int | None, Depends(get_actor_user_id)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
Storage = Annotated[SupabaseStorageAdapter, Depends(get_storage_adapter)]
VectorStore = Annotated[ChromaVectorStore, Depends(get_vector_store_adapter)]
CandidateCv = Annotated[UploadFile, File(...)]


@router.post("", response_model=CandidateResponse, status_code=status.HTTP_201_CREATED)
async def create(
    payload: CandidateCreate,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> CandidateResponse:
    return await create_candidate(session, organization_id, actor_user_id, payload)


@router.post(
    "/intake",
    response_model=CandidateIntakeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def intake(
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: AppSettings,
    storage: Storage,
    file: CandidateCv,
) -> CandidateIntakeResponse:
    candidate_id: int | None = None
    try:
        validated = await read_validated_upload(
            file,
            max_bytes=settings.candidate_max_upload_bytes,
            chunk_bytes=settings.upload_read_chunk_bytes,
        )
        candidate = await create_candidate(
            session,
            organization_id,
            actor_user_id,
            CandidateCreate(),
        )
        candidate_id = candidate.id
        try:
            upload = await upload_candidate_document(
                session,
                storage,
                settings,
                organization_id,
                candidate_id,
                actor_user_id,
                validated,
            )
        except Exception:
            await archive_candidate(
                session,
                organization_id,
                candidate_id,
                actor_user_id,
            )
            raise
        refreshed = await get_candidate(session, organization_id, candidate_id)
        document = next(
            item for item in refreshed.documents if item.id == upload.document.id
        )
        return CandidateIntakeResponse(candidate=refreshed, document=document)
    except UploadTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except InvalidUpload as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except CandidateDocumentStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        await file.close()


@router.get("", response_model=CandidateListResponse)
async def list_all(
    organization_id: OrganizationId,
    session: Session,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, min_length=1, max_length=120),
) -> CandidateListResponse:
    return await list_candidates(
        session,
        organization_id,
        limit=limit,
        offset=offset,
        search=search,
    )


@router.get("/{candidate_id}", response_model=CandidateResponse)
async def get_one(
    candidate_id: int,
    organization_id: OrganizationId,
    session: Session,
) -> CandidateResponse:
    try:
        return await get_candidate(session, organization_id, candidate_id)
    except CandidateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{candidate_id}", response_model=CandidateResponse)
async def patch(
    candidate_id: int,
    payload: CandidatePatch,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> CandidateResponse:
    try:
        return await update_candidate(
            session,
            organization_id,
            candidate_id,
            actor_user_id,
            payload,
        )
    except CandidateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{candidate_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive(
    candidate_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    storage: Storage,
    vector_store: VectorStore,
) -> Response:
    try:
        await delete_candidate(
            session,
            storage,
            vector_store,
            organization_id,
            candidate_id,
            actor_user_id,
        )
    except CandidateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CandidateDocumentStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
