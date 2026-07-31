from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    get_app_settings,
    get_organization_id,
    get_required_actor_user_id,
    get_required_db_session,
)
from app.core.settings import Settings
from app.modules.feedback.schemas import (
    EvaluationExportResponse,
    FeedbackCreateRequest,
    FeedbackListResponse,
    FeedbackResponse,
)
from app.modules.feedback.service import (
    EvaluationExportConfigurationError,
    FeedbackValidationError,
    create_feedback,
    export_evaluation,
    list_feedback,
)
from app.modules.reviews.service import ReviewNotFoundError, ReviewStateError

router = APIRouter(tags=["feedback"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
RequiredActorUserId = Annotated[int, Depends(get_required_actor_user_id)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


@router.post(
    "/api/v1/screening-runs/{run_id}/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_feedback(
    run_id: int,
    payload: FeedbackCreateRequest,
    organization_id: OrganizationId,
    actor_user_id: RequiredActorUserId,
    session: Session,
    settings: AppSettings,
) -> FeedbackResponse:
    try:
        return await create_feedback(
            session,
            settings,
            organization_id,
            run_id,
            actor_user_id,
            payload,
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReviewStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc
    except FeedbackValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc


@router.get(
    "/api/v1/screening-runs/{run_id}/feedback",
    response_model=FeedbackListResponse,
)
async def feedback_history(
    run_id: int,
    organization_id: OrganizationId,
    session: Session,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> FeedbackListResponse:
    try:
        return await list_feedback(
            session,
            organization_id,
            run_id,
            limit=limit,
            offset=offset,
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/api/v1/vacancies/{vacancy_id}/evaluation-export",
    response_model=EvaluationExportResponse,
)
async def evaluation_export(
    vacancy_id: int,
    organization_id: OrganizationId,
    actor_user_id: RequiredActorUserId,
    session: Session,
    settings: AppSettings,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> EvaluationExportResponse:
    try:
        return await export_evaluation(
            session,
            settings,
            organization_id,
            vacancy_id,
            actor_user_id,
            limit=limit,
            offset=offset,
        )
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReviewStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc
    except EvaluationExportConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
