from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Query,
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
)
from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter, SupabaseStorageError
from app.modules.vacancies.schemas import (
    ExtractionRequest,
    ExtractionResponse,
    PublishRequest,
    RequirementUpdateRequest,
    VacancyCreate,
    VacancyDocumentResponse,
    VacancyListResponse,
    VacancyPatch,
    VacancyResponse,
)
from app.modules.vacancies.service import (
    InvalidVacancyDocument,
    RequirementVersionNotFoundError,
    VacancyNotFoundError,
    archive_vacancy,
    create_vacancy,
    extract_requirements,
    get_vacancy,
    list_vacancies,
    publish_vacancy,
    update_requirements,
    update_vacancy,
    upload_vacancy_document,
)

router = APIRouter(prefix="/api/v1/vacancies", tags=["vacancies"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
ActorUserId = Annotated[int | None, Depends(get_actor_user_id)]


@router.post("", response_model=VacancyResponse, status_code=status.HTTP_201_CREATED)
async def create(
    payload: VacancyCreate,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> VacancyResponse:
    return await create_vacancy(session, organization_id, actor_user_id, payload)


@router.get("", response_model=VacancyListResponse)
async def list_all(
    organization_id: OrganizationId,
    session: Session,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> VacancyListResponse:
    return await list_vacancies(session, organization_id, limit, offset)


@router.get("/{vacancy_id}", response_model=VacancyResponse)
async def get_one(vacancy_id: int, organization_id: OrganizationId, session: Session) -> VacancyResponse:
    try:
        return await get_vacancy(session, organization_id, vacancy_id)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{vacancy_id}", response_model=VacancyResponse)
async def patch(
    vacancy_id: int,
    payload: VacancyPatch,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> VacancyResponse:
    try:
        return await update_vacancy(session, organization_id, vacancy_id, actor_user_id, payload)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{vacancy_id}", response_model=VacancyResponse)
async def delete(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> VacancyResponse:
    """Soft-delete a vacancy while preserving its screening audit trail."""
    try:
        return await archive_vacancy(session, organization_id, vacancy_id, actor_user_id)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{vacancy_id}/documents", response_model=VacancyDocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: Settings = Depends(get_app_settings),
    storage: SupabaseStorageAdapter = Depends(get_storage_adapter),
    file: UploadFile = File(...),
) -> VacancyDocumentResponse:
    content = await file.read()
    try:
        return await upload_vacancy_document(
            session,
            storage,
            settings,
            organization_id,
            vacancy_id,
            actor_user_id,
            file.filename or "vacancy-document",
            file.content_type,
            content,
        )
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidVacancyDocument as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except SupabaseStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/{vacancy_id}/extract-requirements", response_model=ExtractionResponse, status_code=status.HTTP_201_CREATED)
async def extract(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: Settings = Depends(get_app_settings),
    payload: ExtractionRequest | None = Body(default=None),
) -> ExtractionResponse:
    try:
        return await extract_requirements(session, settings, organization_id, vacancy_id, actor_user_id, payload)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/{vacancy_id}/requirements", response_model=ExtractionResponse, status_code=status.HTTP_201_CREATED)
async def replace_requirements(
    vacancy_id: int,
    payload: RequirementUpdateRequest,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> ExtractionResponse:
    try:
        return await update_requirements(session, organization_id, vacancy_id, actor_user_id, payload)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{vacancy_id}/publish", response_model=VacancyResponse)
async def publish(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    payload: PublishRequest | None = Body(default=None),
) -> VacancyResponse:
    try:
        return await publish_vacancy(session, organization_id, vacancy_id, actor_user_id, payload)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RequirementVersionNotFoundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{vacancy_id}/archive", response_model=VacancyResponse)
async def archive(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
) -> VacancyResponse:
    try:
        return await archive_vacancy(session, organization_id, vacancy_id, actor_user_id)
    except VacancyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
