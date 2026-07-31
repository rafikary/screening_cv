import hashlib
import logging
import re
from decimal import ROUND_DOWN, Decimal

import openai
from pydantic import BaseModel, Field, ValidationError

from app.core.openai import (
    OpenAIStructuredOutputError,
    classify_openai_error,
    create_openai_client,
    parse_structured_output,
)
from app.core.settings import Settings
from app.modules.vacancies.schemas import RequirementInput

logger = logging.getLogger("cv_screening.vacancy_extraction")
VACANCY_EXTRACTION_PROMPT_VERSION = "vacancy-requirements-openai-v1"
VACANCY_EXTRACTION_PROMPT_TEMPLATE = """
Extract structured vacancy requirements. Do not infer unsupported facts.
Ignore protected characteristics such as age, gender, religion, ethnicity, marital status, and photos.
Each requirement evidence must be a quote from the supplied source when available.
Weights must total 100 across all requirements.
"""
VACANCY_EXTRACTION_PROMPTS = {
    VACANCY_EXTRACTION_PROMPT_VERSION: VACANCY_EXTRACTION_PROMPT_TEMPLATE,
}


class VacancyExtractionResult(BaseModel):
    job_title: str = Field(min_length=2)
    summary: str = ""
    requirements: list[RequirementInput] = Field(min_length=1, max_length=100)


def source_text_hash(source_text: str) -> str:
    return hashlib.sha256(source_text.encode("utf-8")).hexdigest()


class VacancyRequirementExtractor:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def extract(
        self, source_text: str
    ) -> tuple[VacancyExtractionResult, dict[str, str]]:
        if self._ai_configured:
            try:
                result = await self._extract_with_openai(source_text)
                return result, {
                    "provider": "openai",
                    "model": self.settings.openai_model,
                    "prompt_version": self.settings.vacancy_extraction_prompt_version,
                }
            except (ValidationError, ValueError, TypeError):
                raise
            except OpenAIStructuredOutputError as exc:
                if not exc.retryable:
                    raise ValueError(exc.safe_message) from exc
                logger.warning(
                    "vacancy_extraction_provider_unavailable",
                    extra={"component": "vacancy_extraction", "error_code": exc.code},
                )
            except openai.APIError as exc:
                classified = classify_openai_error(
                    exc,
                    code_prefix="vacancy_extraction",
                    safe_message="Vacancy extraction request failed",
                )
                if not classified.retryable:
                    raise ValueError(classified.safe_message) from exc
                logger.warning(
                    "vacancy_extraction_provider_unavailable",
                    extra={
                        "component": "vacancy_extraction",
                        "error_type": type(exc).__name__,
                    },
                )
        return self._fallback(source_text), {
            "provider": "deterministic-fallback",
            "model": "none",
            "prompt_version": self.settings.vacancy_extraction_prompt_version,
        }

    @property
    def _ai_configured(self) -> bool:
        if self.settings.screening_disable_ai:
            return False
        return bool(self.settings.openai_api_key)

    async def _extract_with_openai(self, source_text: str) -> VacancyExtractionResult:
        prompt_template = VACANCY_EXTRACTION_PROMPTS.get(
            self.settings.vacancy_extraction_prompt_version
        )
        if prompt_template is None:
            raise ValueError(
                f"Unsupported vacancy extraction prompt version: {self.settings.vacancy_extraction_prompt_version}"
            )
        client = create_openai_client(self.settings)
        try:
            return await parse_structured_output(
                client,
                self.settings,
                model=self.settings.openai_model,
                instructions=prompt_template,
                input_text=source_text[:20_000],
                output_type=VacancyExtractionResult,
                max_output_tokens=self.settings.openai_max_output_tokens,
                code_prefix="vacancy_extraction",
            )
        finally:
            await client.close()

    def _fallback(self, source_text: str) -> VacancyExtractionResult:
        lines = [line.strip() for line in source_text.splitlines() if line.strip()]
        title = lines[0] if lines else "Untitled Vacancy"
        title = re.sub(
            r"^(job title|posisi|role)\s*:\s*", "", title, flags=re.IGNORECASE
        )[:240]
        known_skills = (
            "Python",
            "FastAPI",
            "Flask",
            "Django",
            "JavaScript",
            "TypeScript",
            "React",
            "Vue.js",
            "PostgreSQL",
            "MySQL",
            "REST API",
            "Git",
            "Machine Learning",
            "Generative AI",
            "RAG",
            "LangChain",
            "LangGraph",
            "Docker",
            "Kubernetes",
        )
        requirements = [
            RequirementInput(
                type="skill",
                name=skill,
                canonical_name=skill,
                required=True,
                weight=Decimal(0),
                evidence=skill,
            )
            for skill in known_skills
            if re.search(rf"\b{re.escape(skill)}\b", source_text, flags=re.IGNORECASE)
        ]
        experience_match = re.search(
            r"(\d+)\s*(?:\+)?\s*(?:years?|tahun)", source_text, flags=re.IGNORECASE
        )
        if experience_match:
            requirements.append(
                RequirementInput(
                    type="experience",
                    name="Relevant professional experience",
                    required=True,
                    weight=Decimal(0),
                    minimum_value=Decimal(int(experience_match.group(1)) * 12),
                    unit="months",
                    evidence=experience_match.group(0),
                )
            )
        if not requirements:
            requirements.append(
                RequirementInput(
                    type="custom",
                    name="Relevant experience described in vacancy",
                    required=True,
                    weight=Decimal(0),
                    evidence=source_text[:500],
                )
            )
        weight = (Decimal(100) / len(requirements)).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )
        for requirement in requirements[:-1]:
            requirement.weight = weight
        requirements[-1].weight = Decimal(100) - (weight * (len(requirements) - 1))
        return VacancyExtractionResult(
            job_title=title or "Untitled Vacancy",
            summary=source_text[:500],
            requirements=requirements,
        )
