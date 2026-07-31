from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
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
from app.modules.candidates.service import CandidateNotFoundError
from app.modules.documents.schemas import (
    CandidateDocumentResponse,
    CandidateDocumentStatusResponse,
    CandidateDocumentUploadResponse,
    ReprocessResponse,
)
from app.modules.documents.service import (
    CandidateDocumentConflictError,
    CandidateDocumentNotFoundError,
    CandidateDocumentStorageError,
    delete_candidate_document,
    get_candidate_document,
    get_candidate_document_status,
    reprocess_candidate_document,
    upload_candidate_document,
)
from app.modules.indexing.vector_store import ChromaVectorStore
from app.utils.files import InvalidUpload, UploadTooLarge, read_validated_upload

candidate_documents_router = APIRouter(
    prefix="/api/v1/candidates/{candidate_id}/documents",
    tags=["candidate documents"],
)
documents_router = APIRouter(prefix="/api/v1/documents", tags=["candidate documents"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
ActorUserId = Annotated[int | None, Depends(get_actor_user_id)]


@candidate_documents_router.post(
    "",
    response_model=CandidateDocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": CandidateDocumentUploadResponse}},
)
async def upload(
    candidate_id: int,
    response: Response,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: Settings = Depends(get_app_settings),
    storage: SupabaseStorageAdapter = Depends(get_storage_adapter),
    file: UploadFile = File(...),
) -> CandidateDocumentUploadResponse:
    try:
        validated = await read_validated_upload(
            file,
            max_bytes=settings.candidate_max_upload_bytes,
            chunk_bytes=settings.upload_read_chunk_bytes,
        )
        result = await upload_candidate_document(
            session,
            storage,
            settings,
            organization_id,
            candidate_id,
            actor_user_id,
            validated,
        )
        if result.deduplicated:
            response.status_code = status.HTTP_200_OK
        return result
    except UploadTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except InvalidUpload as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except CandidateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CandidateDocumentStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        await file.close()


@documents_router.get("/{document_id}", response_model=CandidateDocumentResponse)
async def get_one(
    document_id: int,
    organization_id: OrganizationId,
    session: Session,
) -> CandidateDocumentResponse:
    try:
        return await get_candidate_document(session, organization_id, document_id)
    except CandidateDocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@documents_router.get("/{document_id}/status", response_model=CandidateDocumentStatusResponse)
async def get_status(
    document_id: int,
    organization_id: OrganizationId,
    session: Session,
    settings: Settings = Depends(get_app_settings),
) -> CandidateDocumentStatusResponse:
    try:
        return await get_candidate_document_status(
            session,
            settings,
            organization_id,
            document_id,
        )
    except CandidateDocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@documents_router.post("/{document_id}/reprocess", response_model=ReprocessResponse)
async def reprocess(
    document_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: Settings = Depends(get_app_settings),
) -> ReprocessResponse:
    try:
        return await reprocess_candidate_document(
            session,
            settings,
            organization_id,
            document_id,
            actor_user_id,
        )
    except CandidateDocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CandidateDocumentConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@documents_router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(
    document_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    storage: SupabaseStorageAdapter = Depends(get_storage_adapter),
    vector_store: ChromaVectorStore = Depends(get_vector_store_adapter),
) -> Response:
    try:
        await delete_candidate_document(
            session,
            storage,
            vector_store,
            organization_id,
            document_id,
            actor_user_id,
        )
    except CandidateDocumentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CandidateDocumentStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
