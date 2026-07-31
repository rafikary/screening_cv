from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class ProcessingJobResponse(BaseModel):
    id: int
    document_id: int
    generation: int
    status: str
    progress: int
    attempt_count: int
    max_attempts: int
    available_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    failure_code: str | None
    created_at: datetime
    updated_at: datetime


class CandidateDocumentResponse(BaseModel):
    id: int
    organization_id: int
    candidate_id: int
    file_name: str
    mime_type: str
    file_size: int
    document_version: int
    processing_status: str
    processing_generation: int
    failure_code: str | None
    parser_provider: str | None
    parser_version: str | None
    ocr_used: bool | None
    parse_quality_score: Decimal | None
    upload_completed_at: datetime | None
    created_by: int | None
    created_at: datetime
    updated_at: datetime
    latest_job: ProcessingJobResponse | None


class CandidateDocumentUploadResponse(BaseModel):
    deduplicated: bool
    document: CandidateDocumentResponse


class CandidateDocumentStatusResponse(BaseModel):
    document_id: int
    candidate_id: int
    status: str
    generation: int
    progress: int
    attempt_count: int
    max_attempts: int
    failure_code: str | None
    updated_at: datetime


class ReprocessResponse(BaseModel):
    deduplicated: bool
    job: ProcessingJobResponse
