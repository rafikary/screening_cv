from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_organization_id, get_required_db_session
from app.modules.parsing.queries import (
    ParseResultNotFoundError,
    get_candidate_profile,
    get_parsed_document,
)
from app.modules.parsing.schemas import CandidateProfileResponse, ParsedDocumentResponse

documents_router = APIRouter(prefix="/api/v1/documents", tags=["document parsing"])
candidates_router = APIRouter(prefix="/api/v1/candidates", tags=["candidate profiles"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]


@documents_router.get("/{document_id}/parse", response_model=ParsedDocumentResponse)
async def get_parse(
    document_id: int,
    organization_id: OrganizationId,
    session: Session,
    generation: Annotated[int | None, Query(ge=1)] = None,
) -> ParsedDocumentResponse:
    try:
        return await get_parsed_document(session, organization_id, document_id, generation)
    except ParseResultNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@candidates_router.get("/{candidate_id}/profile", response_model=CandidateProfileResponse)
async def get_profile(
    candidate_id: int,
    organization_id: OrganizationId,
    session: Session,
    document_id: Annotated[int | None, Query(ge=1)] = None,
    generation: Annotated[int | None, Query(ge=1)] = None,
) -> CandidateProfileResponse:
    try:
        return await get_candidate_profile(
            session,
            organization_id,
            candidate_id,
            document_id=document_id,
            generation=generation,
        )
    except ParseResultNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
