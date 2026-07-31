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
from app.modules.reviews.schemas import (
    DecisionCreateRequest,
    DecisionResponse,
    ReviewBoardResponse,
)
from app.modules.reviews.service import (
    ReviewNotFoundError,
    ReviewStateError,
    create_decision,
    get_review_board,
)

router = APIRouter(tags=["reviews"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
RequiredActorUserId = Annotated[int, Depends(get_required_actor_user_id)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


@router.get(
    "/api/v1/vacancies/{vacancy_id}/review-board",
    response_model=ReviewBoardResponse,
)
async def review_board(
    vacancy_id: int,
    organization_id: OrganizationId,
    session: Session,
    settings: AppSettings,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ReviewBoardResponse:
    try:
        return await get_review_board(
            session,
            settings,
            organization_id,
            vacancy_id,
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


@router.post(
    "/api/v1/screening-runs/{run_id}/decision",
    response_model=DecisionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def decide_screening_run(
    run_id: int,
    payload: DecisionCreateRequest,
    organization_id: OrganizationId,
    actor_user_id: RequiredActorUserId,
    session: Session,
) -> DecisionResponse:
    try:
        return await create_decision(
            session,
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
