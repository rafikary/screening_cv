from typing import Literal

from pydantic import BaseModel, Field, field_validator


class EvidenceRetrievalRequest(BaseModel):
    document_id: int = Field(gt=0)
    requirement_ids: list[int] | None = Field(default=None, min_length=1, max_length=100)
    top_k: int | None = Field(default=None, ge=1, le=25)

    @field_validator("requirement_ids")
    @classmethod
    def requirement_ids_must_be_unique(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if any(item <= 0 for item in value):
            raise ValueError("requirement IDs must be positive")
        if len(set(value)) != len(value):
            raise ValueError("requirement IDs must be unique")
        return value


class RetrievedEvidence(BaseModel):
    document_chunk_id: int
    page: int
    end_page: int
    section: str
    chunk_type: str
    text: str
    matched_by: list[Literal["dense", "keyword"]]
    dense_score: float | None = Field(default=None, ge=0, le=1)
    keyword_score: float | None = Field(default=None, ge=0, le=1)
    retrieval_score: float = Field(ge=0, le=1)
    reranker_score: float = Field(ge=0, le=1)
    evidence_strength: int = Field(ge=1, le=3)


class CriterionEvidence(BaseModel):
    requirement_id: int
    requirement_type: str
    requirement_name: str
    query: str
    status: Literal["found", "not_found"]
    evidence: list[RetrievedEvidence]


class EvidenceRetrievalResponse(BaseModel):
    vacancy_id: int
    candidate_id: int
    document_id: int
    document_version: int
    document_generation: int
    document_index_id: int
    index_version: int
    indexing_version: str
    chunking_version: str
    requirement_version_id: int
    requirement_version: int
    retrieval_version: str
    query_version: str
    reranker_version: str
    embedding_provider: str
    embedding_model: str
    criteria: list[CriterionEvidence]
