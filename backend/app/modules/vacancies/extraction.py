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
from app.modules.vacancies.schemas import (
    RequirementInput,
    contains_prohibited_culture_fit,
)

logger = logging.getLogger("cv_screening.vacancy_extraction")
VACANCY_EXTRACTION_PROMPT_VERSION = "vacancy-requirements-openai-v5"
VACANCY_EXTRACTION_PROMPT_V1 = """
Extract structured vacancy requirements. Do not infer unsupported facts.
Ignore protected characteristics such as age, gender, religion, ethnicity, marital status, and photos.
Each requirement evidence must be a quote from the supplied source when available.
Weights must total 100 across all requirements.
"""
VACANCY_EXTRACTION_PROMPT_V2 = """
Extract structured vacancy requirements. Do not infer unsupported facts.
Ignore protected characteristics such as age, gender, religion, ethnicity, marital status, and photos.
Allowed requirement types are skill, experience, education, achievement, certification, language, location, responsibility, domain_knowledge, availability, and custom.
Use achievement only when the vacancy explicitly asks for demonstrated impact, measurable outcomes, scale, leadership results, or delivery results.
Keep education weight modest unless the source explicitly makes it critical, regulated, or legally required.
Each requirement evidence must be a quote from the supplied source when available.
Weights must total 100 across all requirements.
"""
VACANCY_EXTRACTION_PROMPT_TEMPLATE = """
Extract structured vacancy requirements. Do not infer unsupported facts.
Ignore protected characteristics such as age, gender, religion, ethnicity, marital status, and photos.
Allowed requirement types are skill, experience, education, achievement, certification, language, location, responsibility, domain_knowledge, availability, and custom.
Use domain_knowledge for explicit business domains or conceptually related processes such as accounting, inventory, procurement, manufacturing, payroll, HRIS, CRM, supply chain, finance, multi-tenant SaaS, approval workflows, purchase orders, and vendor management. Do not require the literal word ERP.
Use achievement only when the vacancy explicitly asks for demonstrated impact, measurable outcomes, scale, leadership results, or delivery results.
Keep education weight modest unless the source explicitly makes it critical, regulated, or legally required.
Never create a career-consistency requirement; career chronology is a separate unweighted advisory.
Each requirement evidence must be a quote from the supplied source when available.
Weights must total 100 across all requirements.
"""
VACANCY_EXTRACTION_PROMPT_V5 = """
Extract structured vacancy requirements. Do not infer unsupported facts.
Ignore protected characteristics such as age, gender, religion, ethnicity, marital status, and photos.
Allowed requirement types are skill, experience, education, achievement, certification, language, location, responsibility, domain_knowledge, availability, and custom.
Never create culture-fit, cultural-alignment, personality-fit, or team-similarity requirements. A vague culture-fit statement is not an observable requirement and must be omitted.
When the source explicitly states observable behavior, extract each behavior separately as a responsibility, for example cross-functional work, delivery ownership, or communication with non-technical stakeholders. Do not infer those behaviors from a vague culture-fit statement.
Use domain_knowledge for explicit business domains or conceptually related processes such as accounting, inventory, procurement, manufacturing, payroll, HRIS, CRM, supply chain, finance, multi-tenant SaaS, approval workflows, purchase orders, and vendor management. Do not require the literal word ERP.
Use achievement only when the vacancy explicitly asks for demonstrated impact, measurable outcomes, scale, leadership results, or delivery results.
Keep education weight modest unless the source explicitly makes it critical, regulated, or legally required.
Never create a career-consistency requirement; career chronology is a separate unweighted advisory.
Every skill requirement is optional: set required to false. A proven skill adds to competitiveness, while an absent skill must not reduce eligibility or score.
Each requirement evidence must be a quote from the supplied source when available.
Weights must total 100 across all requirements.
"""
VACANCY_EXTRACTION_PROMPTS = {
    "vacancy-requirements-openai-v1": VACANCY_EXTRACTION_PROMPT_V1,
    "vacancy-requirements-openai-v2": VACANCY_EXTRACTION_PROMPT_V2,
    "vacancy-requirements-openai-v3": VACANCY_EXTRACTION_PROMPT_TEMPLATE,
    "vacancy-requirements-openai-v4": VACANCY_EXTRACTION_PROMPT_V5,
    VACANCY_EXTRACTION_PROMPT_VERSION: VACANCY_EXTRACTION_PROMPT_V5,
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
        observable_lines = [
            line for line in lines if not contains_prohibited_culture_fit(line)
        ]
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
                required=False,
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
        education_match = re.search(
            r"\b(?:bachelor(?:'s)?|master(?:'s)?|doctorate|ph\.?d\.?|s1|s2|s3|d3|sarjana|diploma)\b[^\n.]{0,160}",
            source_text,
            flags=re.IGNORECASE,
        )
        if education_match:
            evidence = education_match.group(0).strip()
            requirements.append(
                RequirementInput(
                    type="education",
                    name=evidence,
                    required=True,
                    weight=Decimal(0),
                    evidence=evidence,
                )
            )
        achievement_line = next(
            (
                line
                for line in lines
                if re.search(
                    r"\b(?:proven track record|measurable impact|increas\w*|reduc\w*|improv\w*|optimi[sz]\w*|led|delivered)\b",
                    line,
                    flags=re.IGNORECASE,
                )
                and re.search(
                    r"\b(?:revenue|latency|bugs?|defects?|process|conversion|users?|scale|team|delivery|on[- ]time|performance)\b",
                    line,
                    flags=re.IGNORECASE,
                )
            ),
            None,
        )
        if achievement_line:
            requirements.append(
                RequirementInput(
                    type="achievement",
                    name="Demonstrated vacancy-relevant impact",
                    description=achievement_line[:500],
                    required=False,
                    weight=Decimal(0),
                    evidence=achievement_line[:500],
                )
            )
        domain_patterns = (
            r"\berp\b",
            r"\baccounting\b",
            r"\binventory(?:\s+tracking|\s+management)?\b",
            r"\bprocurement\b",
            r"\bpurchase\s+orders?\b",
            r"\bmanufacturing\b",
            r"\bpayroll\b",
            r"\bhris\b",
            r"\bcrm\b",
            r"\bsupply\s+chain\b",
            r"\bfinance\b",
            r"\bmulti[- ]tenant\s+saas\b",
            r"\bapproval\s+workflows?\b",
            r"\bvendor\s+management\b",
        )
        domain_lines = [
            line
            for line in lines
            if any(
                re.search(pattern, line, flags=re.IGNORECASE)
                for pattern in domain_patterns
            )
        ]
        if domain_lines:
            evidence = "\n".join(domain_lines)[:500]
            requirements.append(
                RequirementInput(
                    type="domain_knowledge",
                    name="ERP and business workflow domain knowledge",
                    description=(
                        "Direct or conceptually equivalent experience with business "
                        "systems and operational workflows."
                    ),
                    required=False,
                    weight=Decimal(0),
                    evidence=evidence,
                )
            )
        if not requirements:
            if not observable_lines:
                raise ValueError(
                    "Vacancy must include at least one observable requirement; "
                    "culture fit cannot be screened from a CV"
                )
            evidence = "\n".join(observable_lines)[:500]
            requirements.append(
                RequirementInput(
                    type="custom",
                    name="Relevant experience described in vacancy",
                    required=True,
                    weight=Decimal(0),
                    evidence=evidence,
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
