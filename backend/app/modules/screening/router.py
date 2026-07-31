from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    get_actor_user_id,
    get_app_settings,
    get_organization_id,
    get_required_db_session,
)
from app.core.settings import Settings
from app.modules.screening.schemas import (
    CandidateScreeningHistoryResponse,
    CandidateSmartMatchResponse,
    ScreeningBatchResponse,
    ScreeningCreateRequest,
    ScreeningEvidenceListResponse,
    ScreeningRankingResponse,
    ScreeningRunResponse,
)
from app.modules.screening.service import (
    ScreeningNotFoundError,
    ScreeningStateError,
    enqueue_screenings,
    get_candidate_screening_history,
    get_screening_evidence,
    get_screening_run,
    get_vacancy_ranking,
    retry_screening_run,
    smart_match_candidate,
)

router = APIRouter(tags=["screening"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
ActorUserId = Annotated[int | None, Depends(get_actor_user_id)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


@router.post(
    "/api/v1/vacancies/{vacancy_id}/screenings",
    response_model=ScreeningBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_screenings(
    vacancy_id: int,
    payload: ScreeningCreateRequest,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: AppSettings,
) -> ScreeningBatchResponse:
    try:
        return await enqueue_screenings(
            session,
            settings,
            organization_id,
            vacancy_id,
            actor_user_id,
            payload,
        )
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScreeningStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc


@router.get(
    "/api/v1/screening-runs/{run_id}",
    response_model=ScreeningRunResponse,
)
async def get_run(
    run_id: int,
    organization_id: OrganizationId,
    session: Session,
) -> ScreeningRunResponse:
    try:
        return await get_screening_run(session, organization_id, run_id)
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/v1/screening-runs/{run_id}/retry",
    response_model=ScreeningRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_run(
    run_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: AppSettings,
) -> ScreeningRunResponse:
    try:
        return await retry_screening_run(
            session,
            settings,
            organization_id,
            run_id,
            actor_user_id,
        )
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScreeningStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc


@router.get(
    "/api/v1/screening-runs/{run_id}/evidence",
    response_model=ScreeningEvidenceListResponse,
)
async def get_evidence(
    run_id: int,
    organization_id: OrganizationId,
    session: Session,
) -> ScreeningEvidenceListResponse:
    try:
        return await get_screening_evidence(session, organization_id, run_id)
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/api/v1/candidates/{candidate_id}/screenings",
    response_model=CandidateScreeningHistoryResponse,
)
async def get_candidate_history(
    candidate_id: int,
    organization_id: OrganizationId,
    session: Session,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> CandidateScreeningHistoryResponse:
    try:
        return await get_candidate_screening_history(
            session,
            organization_id,
            candidate_id,
            limit=limit,
            offset=offset,
        )
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/v1/candidates/{candidate_id}/smart-match",
    response_model=CandidateSmartMatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def smart_match(
    candidate_id: int,
    organization_id: OrganizationId,
    actor_user_id: ActorUserId,
    session: Session,
    settings: AppSettings,
) -> CandidateSmartMatchResponse:
    try:
        return await smart_match_candidate(
            session,
            settings,
            organization_id,
            candidate_id,
            actor_user_id,
        )
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScreeningStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc


@router.get(
    "/api/v1/vacancies/{vacancy_id}/ranking",
    response_model=ScreeningRankingResponse,
)
async def get_ranking(
    vacancy_id: int,
    organization_id: OrganizationId,
    session: Session,
    settings: AppSettings,
) -> ScreeningRankingResponse:
    try:
        return await get_vacancy_ranking(
            session,
            settings,
            organization_id,
            vacancy_id,
        )
    except ScreeningNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ScreeningStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc
