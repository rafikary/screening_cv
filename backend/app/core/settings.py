from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "CV Screening API"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=5, ge=0, le=100)
    database_pool_timeout: int = Field(default=10, ge=1, le=120)
    database_pool_recycle: int = Field(default=1800, ge=0)
    database_connect_timeout_seconds: float = Field(default=10.0, gt=0, le=120)

    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_storage_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    supabase_signed_url_ttl_seconds: int = Field(default=300, ge=60, le=3600)
    supabase_candidate_bucket: str = "candidate-cvs"
    supabase_vacancy_bucket: str = "vacancy-documents"
    supabase_artifact_bucket: str = "processing-artifacts"
    vacancy_max_upload_bytes: int = Field(
        default=10 * 1024 * 1024, ge=1, le=100 * 1024 * 1024
    )
    candidate_max_upload_bytes: int = Field(
        default=15 * 1024 * 1024, ge=1, le=100 * 1024 * 1024
    )
    upload_read_chunk_bytes: int = Field(
        default=1024 * 1024, ge=64 * 1024, le=4 * 1024 * 1024
    )
    candidate_upload_stale_seconds: int = Field(default=300, ge=30, le=3600)
    document_job_max_attempts: int = Field(default=3, ge=1, le=20)
    document_job_lease_seconds: int = Field(default=300, ge=30, le=3600)
    document_job_retry_base_seconds: int = Field(default=30, ge=1, le=3600)

    llama_cloud_api_key: str | None = None
    llama_cloud_base_url: str = "https://api.cloud.llamaindex.ai"
    llama_cloud_project_id: str | None = None
    llama_parse_tier: str = "agentic"
    llama_parse_version: str = "latest"
    llama_parse_timeout_seconds: float = Field(default=900.0, ge=30, le=7200)
    llama_cloud_request_timeout_seconds: float = Field(default=60.0, ge=5, le=300)
    llama_cloud_max_retries: int = Field(default=2, ge=0, le=10)
    parsing_schema_version: str = "candidate-parse-v1"
    parsing_quality_version: str = "parse-quality-v1"
    parsing_manual_review_threshold: int = Field(default=65, ge=0, le=100)
    parsing_worker_idle_seconds: float = Field(default=2.0, ge=0.1, le=60)
    parsing_extraction_max_chars: int = Field(default=120_000, ge=10_000, le=500_000)
    candidate_profile_schema_version: str = "candidate-profile-v1"
    candidate_profile_prompt_version: str = "candidate-profile-openai-v3"
    candidate_profile_model: str = "deepseek-v4-flash"
    candidate_profile_max_output_tokens: int = Field(default=6000, ge=512, le=32_000)

    chunking_version: str = "cv-section-v1"
    chunking_oversized_section_chars: int = Field(default=6000, ge=1000, le=100_000)
    chunking_chunk_size: int = Field(default=2400, ge=256, le=16_000)
    indexing_version: str = "candidate-index-v1"

    openrouter_api_key: str | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_http_referer: str | None = None
    openrouter_app_title: str = "CV Screening"
    embedding_provider: str = "openrouter"
    embedding_model: str = "nvidia/nemotron-3-embed-1b:free"
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_timeout_seconds: float = Field(default=60.0, ge=5, le=300)
    embedding_max_retries: int = Field(default=3, ge=0, le=10)
    embedding_retry_base_seconds: float = Field(default=1.0, ge=0.1, le=60)
    embedding_normalize: bool = True
    embedding_input_type_enabled: bool = False

    chroma_api_key: str | None = None
    chroma_tenant: str | None = None
    chroma_database: str | None = None
    chroma_candidate_collection: str = "candidate_cv_chunks_v1"

    retrieval_version: str = "candidate-retrieval-v1"
    retrieval_query_version: str = "criterion-query-v3"
    retrieval_reranker_version: str = "weighted-evidence-v1"
    retrieval_default_top_k: int = Field(default=5, ge=1, le=10)
    retrieval_max_top_k: int = Field(default=10, ge=1, le=25)
    retrieval_dense_candidates: int = Field(default=20, ge=1, le=100)
    retrieval_keyword_candidates: int = Field(default=20, ge=1, le=100)
    retrieval_rrf_k: float = Field(default=60.0, gt=0, le=1000)
    retrieval_min_score: float = Field(default=0.20, ge=0, le=1)
    retrieval_moderate_score: float = Field(default=0.45, ge=0, le=1)
    retrieval_strong_score: float = Field(default=0.72, ge=0, le=1)

    screening_scoring_version: str = "screening-score-v10"
    screening_rule_version: str = "screening-rules-v5"
    screening_semantic_version: str = "screening-semantic-v1"
    screening_confidence_version: str = "screening-confidence-v3"
    screening_prompt_version: str = "agno-screening-agents-v5"
    screening_evaluator_provider: Literal["agno"] = "agno"
    screening_tool_call_mode: Literal["auto", "native", "application"] = "auto"
    screening_orchestrator_version: str = "agno-screening-orchestrator-v5"
    screening_critic_version: str = "evidence-critic-v1"
    screening_evaluator_model: str = "deepseek-v4-flash"
    screening_evaluator_timeout_seconds: float = Field(default=60.0, ge=1, le=300)
    screening_evaluator_max_retries: int = Field(default=2, ge=0, le=10)
    screening_evaluator_max_output_tokens: int = Field(default=4000, ge=256, le=8192)
    screening_llm_concurrency: int = Field(default=3, ge=1, le=20)
    screening_rule_weight: float = Field(default=0.45, ge=0, le=1)
    screening_semantic_weight: float = Field(default=0.25, ge=0, le=1)
    screening_llm_weight: float = Field(default=0.30, ge=0, le=1)
    screening_match_threshold: float = Field(default=75.0, ge=0, le=100)
    screening_partial_threshold: float = Field(default=40.0, ge=0, le=100)
    screening_recommendation_strong: float = Field(default=85.0, ge=0, le=100)
    screening_recommendation_good: float = Field(default=70.0, ge=0, le=100)
    screening_recommendation_possible: float = Field(default=55.0, ge=0, le=100)
    screening_confidence_high: float = Field(default=80.0, ge=0, le=100)
    screening_confidence_medium: float = Field(default=60.0, ge=0, le=100)
    screening_confidence_low: float = Field(default=40.0, ge=0, le=100)
    screening_default_evidence_top_k: int = Field(default=5, ge=1, le=10)
    screening_career_evidence_max_chunks: int = Field(default=20, ge=1, le=50)
    screening_career_evidence_max_chars: int = Field(default=20_000, ge=1000, le=50_000)
    screening_max_candidates_per_request: int = Field(default=100, ge=1, le=500)
    screening_job_max_attempts: int = Field(default=3, ge=1, le=20)
    screening_job_lease_seconds: int = Field(default=300, ge=30, le=3600)
    screening_job_retry_base_seconds: int = Field(default=30, ge=1, le=3600)
    screening_worker_idle_seconds: float = Field(default=2.0, ge=0.1, le=60)
    evaluation_export_hmac_key: str | None = None

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_mode: Literal["auto", "responses", "chat_completions"] = "auto"
    openai_model: str = "deepseek-v4-flash"
    openai_timeout_seconds: float = Field(default=60.0, ge=1, le=300)
    openai_max_retries: int = Field(default=2, ge=0, le=10)
    openai_max_output_tokens: int = Field(default=6000, ge=512, le=32_000)
    openai_reasoning_effort: Literal[
        "none", "low", "medium", "high", "xhigh", "max"
    ] = "low"
    screening_disable_ai: bool = False
    vacancy_extraction_prompt_version: str = "vacancy-requirements-openai-v5"

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator(
        "database_url",
        "supabase_url",
        "supabase_service_role_key",
        "openai_api_key",
        "llama_cloud_api_key",
        "llama_cloud_project_id",
        "openrouter_api_key",
        "openrouter_http_referer",
        "evaluation_export_hmac_key",
        "chroma_api_key",
        "chroma_tenant",
        "chroma_database",
        mode="before",
    )
    @classmethod
    def empty_values_are_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "candidate_profile_prompt_version",
        "screening_prompt_version",
        "vacancy_extraction_prompt_version",
        mode="before",
    )
    @classmethod
    def migrate_legacy_prompt_versions(cls, value: object) -> object:
        migrations = {
            "candidate-profile-v1": "candidate-profile-openai-v3",
            "candidate-profile-openai-v2": "candidate-profile-openai-v3",
            "evidence-evaluator-v1": "agno-screening-agents-v5",
            "evidence-evaluator-openai-v1": "agno-screening-agents-v5",
            "vacancy-requirements-v1": "vacancy-requirements-openai-v5",
        }
        return migrations.get(value, value) if isinstance(value, str) else value

    @field_validator(
        "candidate_profile_model", "screening_evaluator_model", mode="before"
    )
    @classmethod
    def migrate_legacy_generative_models(cls, value: object) -> object:
        if isinstance(value, str) and value.lower().startswith(
            ("gemini-", "models/gemini-")
        ):
            return "deepseek-v4-flash"
        return value

    @field_validator("screening_evaluator_provider", mode="before")
    @classmethod
    def migrate_legacy_evaluator_provider(cls, value: object) -> object:
        if isinstance(value, str) and value.lower() in {
            "google",
            "gemini",
            "openai",
        }:
            return "agno"
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @model_validator(mode="after")
    def validate_retrieval_configuration(self) -> "Settings":
        if self.retrieval_default_top_k > self.retrieval_max_top_k:
            raise ValueError("retrieval default top_k must not exceed the maximum")
        if not (
            self.retrieval_min_score
            <= self.retrieval_moderate_score
            <= self.retrieval_strong_score
        ):
            raise ValueError("retrieval score thresholds must be ordered")
        component_weight = (
            self.screening_rule_weight
            + self.screening_semantic_weight
            + self.screening_llm_weight
        )
        if abs(component_weight - 1.0) > 1e-9:
            raise ValueError("screening component weights must total 1")
        if self.screening_partial_threshold > self.screening_match_threshold:
            raise ValueError("screening match thresholds must be ordered")
        if not (
            self.screening_recommendation_possible
            <= self.screening_recommendation_good
            <= self.screening_recommendation_strong
        ):
            raise ValueError("screening recommendation thresholds must be ordered")
        if not (
            self.screening_confidence_low
            <= self.screening_confidence_medium
            <= self.screening_confidence_high
        ):
            raise ValueError("screening confidence thresholds must be ordered")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
