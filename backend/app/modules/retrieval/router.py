from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    get_app_settings,
    get_organization_id,
    get_required_db_session,
    get_vector_store_adapter,
)
from app.core.settings import Settings
from app.modules.embeddings.providers import EmbeddingProcessingError
from app.modules.indexing.vector_store import (
    ChromaVectorStore,
    VectorStoreProcessingError,
)
from app.modules.retrieval.schemas import (
    EvidenceRetrievalRequest,
    EvidenceRetrievalResponse,
)
from app.modules.retrieval.service import (
    RetrievalNotFoundError,
    RetrievalProcessingError,
    RetrievalSelectionError,
    RetrievalStateError,
    retrieve_candidate_evidence,
)

router = APIRouter(tags=["retrieval"])
Session = Annotated[AsyncSession, Depends(get_required_db_session)]
OrganizationId = Annotated[int, Depends(get_organization_id)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
VectorStoreAdapter = Annotated[ChromaVectorStore, Depends(get_vector_store_adapter)]


def _error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


@router.post(
    "/api/v1/vacancies/{vacancy_id}/candidates/{candidate_id}/evidence",
    response_model=EvidenceRetrievalResponse,
)
async def retrieve_evidence(
    vacancy_id: int,
    candidate_id: int,
    payload: EvidenceRetrievalRequest,
    organization_id: OrganizationId,
    session: Session,
    settings: AppSettings,
    vector_store: VectorStoreAdapter,
) -> EvidenceRetrievalResponse:
    try:
        return await retrieve_candidate_evidence(
            session,
            settings,
            vector_store,
            organization_id,
            vacancy_id,
            candidate_id,
            payload,
        )
    except RetrievalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RetrievalStateError as exc:
        raise HTTPException(
            status_code=409,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc
    except RetrievalSelectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (EmbeddingProcessingError, VectorStoreProcessingError, RetrievalProcessingError) as exc:
        raise HTTPException(
            status_code=503,
            detail=_error_detail(exc.code, exc.safe_message),
        ) from exc
