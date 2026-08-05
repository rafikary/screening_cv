import json
import logging
from collections.abc import Callable
from typing import TypeVar, cast
from urllib.parse import urlparse

import openai
from agno.agent import Agent
from agno.exceptions import (
    ModelAuthenticationError,
    ModelProviderError,
    ModelRateLimitError,
    RetryableModelProviderError,
)
from agno.models.base import Model
from agno.models.openai import OpenAIChat, OpenAIResponses
from agno.run.agent import RunOutput
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.core.openai import (
    OpenAIStructuredOutputError,
    classify_openai_error,
    create_openai_client,
    parse_structured_output,
)
from app.core.settings import Settings
from app.modules.screening.agents.prompts import (
    ACHIEVEMENT_SPECIALIST_INSTRUCTIONS,
    ACHIEVEMENT_SPECIALIST_VERSION,
    CAREER_CONSISTENCY_SPECIALIST_INSTRUCTIONS,
    CAREER_CONSISTENCY_SPECIALIST_VERSION,
    DOMAIN_SPECIALIST_INSTRUCTIONS,
    DOMAIN_SPECIALIST_VERSION,
    EDUCATION_SPECIALIST_INSTRUCTIONS,
    EDUCATION_SPECIALIST_VERSION,
    EVIDENCE_CRITIC_INSTRUCTIONS,
    EVIDENCE_CRITIC_VERSION,
    EXPERIENCE_SPECIALIST_INSTRUCTIONS,
    EXPERIENCE_SPECIALIST_VERSION,
    FINAL_DECISION_INSTRUCTIONS,
    MAIN_EVALUATOR_APPLICATION_TOOL_INSTRUCTIONS,
    MAIN_EVALUATOR_INSTRUCTIONS,
    ORCHESTRATOR_VERSION,
    SKILL_SPECIALIST_INSTRUCTIONS,
    SKILL_SPECIALIST_VERSION,
    SPECIALIST_REVISION_INSTRUCTIONS,
)
from app.modules.screening.agents.schemas import (
    AchievementSpecialistOutput,
    CareerConsistencySpecialistOutput,
    DomainSpecialistOutput,
    EducationSpecialistOutput,
    ExperienceSpecialistOutput,
    SkillSpecialistOutput,
)
from app.modules.screening.providers import (
    EvaluationEvidence,
    EvaluationEvidenceReference,
    EvaluationRequest,
    EvaluatorProcessingError,
    EvidenceCriticIssue,
    EvidenceCriticOutput,
    EvidenceCriticRequest,
    EvidenceGroundedOutput,
    FinalDecisionOutput,
    FinalDecisionRequest,
    LLMEvaluationOutput,
    ScoredEvaluationOutput,
    ScreeningEvaluator,
    validate_grounding,
)

logger = logging.getLogger("cv_screening.screening.agents")
StructuredOutput = TypeVar("StructuredOutput", bound=BaseModel)
SpecialistOutputT = TypeVar("SpecialistOutputT", bound=EvidenceGroundedOutput)
SpecialistOutput = (
    SkillSpecialistOutput
    | ExperienceSpecialistOutput
    | EducationSpecialistOutput
    | AchievementSpecialistOutput
    | DomainSpecialistOutput
    | CareerConsistencySpecialistOutput
)


class AgnoScreeningOrchestrator(ScreeningEvaluator):
    provider_name = "agno"
    orchestrator_version = ORCHESTRATOR_VERSION

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncOpenAI | None = None

    @property
    def configured(self) -> bool:
        return (
            bool(self.settings.openai_api_key)
            and not self.settings.screening_disable_ai
        )

    def _get_client(self) -> AsyncOpenAI:
        if not self.configured:
            raise EvaluatorProcessingError(
                "screening_agent_not_configured",
                "The Agno screening agents are not configured",
                retryable=False,
            )
        if self._client is None:
            self._client = create_openai_client(
                self.settings,
                timeout_seconds=self.settings.screening_evaluator_timeout_seconds,
                max_retries=0,
            )
        return self._client

    @property
    def _use_native_structured_outputs(self) -> bool:
        hostname = (urlparse(self.settings.openai_base_url).hostname or "").casefold()
        return hostname == "api.openai.com"

    @property
    def _use_native_tool_calls(self) -> bool:
        mode = self.settings.screening_tool_call_mode
        if mode != "auto":
            return mode == "native"
        hostname = (urlparse(self.settings.openai_base_url).hostname or "").casefold()
        return hostname == "api.openai.com"

    def _model(self) -> Model:
        effort = self.settings.openai_reasoning_effort
        if (
            not self._use_native_structured_outputs
            and self.settings.screening_evaluator_model.casefold().startswith("deepseek-")
        ):
            effort = "none"
        responses_effort = (
            effort
            if effort in {"low", "medium", "high"}
            else "minimal"
            if effort == "none"
            else "high"
        )
        mode = self.settings.openai_api_mode
        if mode == "auto":
            hostname = (
                urlparse(self.settings.openai_base_url).hostname or ""
            ).casefold()
            mode = "responses" if hostname == "api.openai.com" else "chat_completions"
        if mode == "responses":
            return OpenAIResponses(
                id=self.settings.screening_evaluator_model,
                async_client=self._get_client(),
                retries=self.settings.screening_evaluator_max_retries,
                delay_between_retries=1,
                exponential_backoff=True,
                store=False,
                reasoning_effort=responses_effort,
                max_output_tokens=self.settings.screening_evaluator_max_output_tokens,
                strict_output=self._use_native_structured_outputs,
            )
        return OpenAIChat(
            id=self.settings.screening_evaluator_model,
            async_client=self._get_client(),
            retries=self.settings.screening_evaluator_max_retries,
            delay_between_retries=1,
            exponential_backoff=True,
            store=False,
            reasoning_effort=effort,
            max_completion_tokens=self.settings.screening_evaluator_max_output_tokens,
            strict_output=self._use_native_structured_outputs,
        )

    def _gateway_reasoning_options(self) -> dict[str, object] | None:
        if self.settings.screening_evaluator_model.casefold().startswith("deepseek-"):
            return {"reasoning_effort": "none"}
        return None

    def _agent(
        self,
        *,
        name: str,
        agent_id: str,
        role: str,
        instructions: list[str],
        output_schema: type[StructuredOutput],
        tools: list[Callable[..., object]] | None = None,
    ) -> Agent:
        native_structured_outputs = self._use_native_structured_outputs
        return Agent(
            name=name,
            id=agent_id,
            role=role,
            model=self._model(),
            instructions=instructions,
            tools=tools,
            tool_call_limit=2 if tools else None,
            output_schema=output_schema,
            structured_outputs=native_structured_outputs,
            use_json_mode=not native_structured_outputs,
            parse_response=True,
            markdown=False,
            telemetry=False,
            store_media=False,
            store_history_messages=False,
        )

    @staticmethod
    def _request_payload(request: EvaluationRequest) -> str:
        return json.dumps(
            {
                "requirement": {
                    "id": request.requirement_id,
                    "type": request.requirement_type,
                    "name": request.requirement_name,
                    "description": request.requirement_description,
                    "minimum_value": request.minimum_value,
                    "unit": request.unit,
                    "is_required": request.is_required,
                },
                "critic_feedback": list(request.critic_feedback),
                "evidence": [
                    {
                        "chunk_id": item.chunk_id,
                        "page": item.page,
                        "section": item.section,
                        "text": item.text,
                        "evidence_type": item.evidence_type,
                        "strength": item.strength,
                    }
                    for item in request.evidence
                ],
            },
            ensure_ascii=True,
        )

    @staticmethod
    def _critic_payload(request: EvidenceCriticRequest) -> str:
        return json.dumps(
            {
                "criteria": [
                    {
                        "requirement": {
                            "id": item.request.requirement_id,
                            "type": item.request.requirement_type,
                            "name": item.request.requirement_name,
                            "description": item.request.requirement_description,
                            "minimum_value": item.request.minimum_value,
                            "unit": item.request.unit,
                            "is_required": item.request.is_required,
                        },
                        "assessment": {
                            **item.result.model_dump(mode="json"),
                            "score": item.result.score,
                            "specialist_name": item.result.specialist_name,
                            "specialist_version": item.result.specialist_version,
                            "specialist_details": item.result.specialist_details,
                        },
                        "available_evidence": [
                            {
                                "chunk_id": evidence.chunk_id,
                                "page": evidence.page,
                                "section": evidence.section,
                                "text": evidence.text,
                                "evidence_type": evidence.evidence_type,
                                "strength": evidence.strength,
                            }
                            for evidence in item.request.evidence
                        ],
                    }
                    for item in request.criteria
                ]
            },
            ensure_ascii=True,
        )

    @staticmethod
    def _validate_critic_output(
        output: EvidenceCriticOutput,
        request: EvidenceCriticRequest,
    ) -> None:
        criteria = {
            item.request.requirement_id: item
            for item in request.criteria
            if item.request.requirement_id is not None
        }
        seen: set[tuple[int, str]] = set()
        for issue in output.issues:
            item = criteria.get(issue.requirement_id)
            if item is None:
                raise EvaluatorProcessingError(
                    "screening_critic_invalid_requirement",
                    "The evidence critic referenced a requirement outside the batch",
                    retryable=True,
                )
            identity = (issue.requirement_id, issue.issue_type)
            if identity in seen:
                raise EvaluatorProcessingError(
                    "screening_critic_duplicate_issue",
                    "The evidence critic returned a duplicate issue",
                    retryable=True,
                )
            seen.add(identity)
            allowed_ids = {evidence.chunk_id for evidence in item.request.evidence}
            if not set(issue.evidence_chunk_ids).issubset(allowed_ids):
                raise EvaluatorProcessingError(
                    "screening_critic_invalid_citation",
                    "The evidence critic cited evidence outside the requirement context",
                    retryable=True,
                )
            if (
                issue.recommended_max_rating is not None
                and issue.recommended_max_rating > item.result.rating
            ):
                raise EvaluatorProcessingError(
                    "screening_critic_invalid_rating_cap",
                    "The evidence critic attempted to increase a specialist rating",
                    retryable=True,
                )

    @staticmethod
    def _canonicalize_critic_output(
        output: EvidenceCriticOutput,
        request: EvidenceCriticRequest,
    ) -> EvidenceCriticOutput:
        criteria = {
            item.request.requirement_id: item
            for item in request.criteria
            if item.request.requirement_id is not None
        }
        issues: list[EvidenceCriticIssue] = []
        for issue in output.issues:
            item = criteria.get(issue.requirement_id)
            if item is None:
                issues.append(issue)
                continue
            allowed_ids = {evidence.chunk_id for evidence in item.request.evidence}
            issues.append(
                issue.model_copy(
                    update={
                        "specialist_name": item.result.specialist_name,
                        "evidence_chunk_ids": [
                            chunk_id
                            for chunk_id in issue.evidence_chunk_ids
                            if chunk_id in allowed_ids
                        ],
                    }
                )
            )
        return output.model_copy(update={"issues": issues})

    @staticmethod
    def _typed_content(
        run: RunOutput,
        expected_type: type[StructuredOutput],
    ) -> StructuredOutput:
        content = run.content
        if isinstance(content, expected_type):
            return content
        if isinstance(content, str):
            return expected_type.model_validate_json(content)
        return expected_type.model_validate(content)

    async def _run_gateway_json_fallback(
        self,
        agent: Agent,
        input_text: str,
        expected_type: type[StructuredOutput],
    ) -> StructuredOutput:
        instructions = "\n".join(
            str(item) for item in (agent.instructions or []) if str(item).strip()
        )
        if agent.role:
            instructions = f"Role: {agent.role}\n{instructions}"
        return await parse_structured_output(
            self._get_client(),
            self.settings,
            model=self.settings.screening_evaluator_model,
            instructions=instructions,
            input_text=input_text,
            output_type=expected_type,
            max_output_tokens=self.settings.screening_evaluator_max_output_tokens,
            code_prefix="screening_agent",
            gateway_extra_body=self._gateway_reasoning_options(),
        )

    async def _run_typed(
        self,
        agent: Agent,
        input_text: str,
        expected_type: type[StructuredOutput],
    ) -> StructuredOutput:
        try:
            run = await agent.arun(input_text, stream=False)
            if not isinstance(run, RunOutput):
                raise TypeError("Agno returned a streaming response unexpectedly")
            return self._typed_content(run, expected_type)
        except EvaluatorProcessingError:
            raise
        except openai.APIError as exc:
            classified = classify_openai_error(
                exc,
                code_prefix="screening_agent",
                safe_message="The Agno screening agent request failed",
            )
            raise EvaluatorProcessingError(
                classified.code,
                classified.safe_message,
                retryable=classified.retryable,
            ) from exc

        except (RetryableModelProviderError, ModelRateLimitError) as exc:
            raise EvaluatorProcessingError(
                "screening_agent_temporarily_unavailable",
                "The Agno screening agent is temporarily unavailable",
                retryable=True,
            ) from exc
        except ModelAuthenticationError as exc:
            raise EvaluatorProcessingError(
                "screening_agent_authentication_failed",
                "The Agno screening agent credentials were rejected",
                retryable=False,
            ) from exc
        except ModelProviderError as exc:
            raise EvaluatorProcessingError(
                "screening_agent_request_failed",
                "The Agno screening agent request failed",
                retryable=False,
            ) from exc
        except (ValidationError, ValueError, TypeError) as exc:
            if not self._use_native_structured_outputs:
                try:
                    return await self._run_gateway_json_fallback(
                        agent,
                        input_text,
                        expected_type,
                    )
                except OpenAIStructuredOutputError as fallback_exc:
                    raise EvaluatorProcessingError(
                        fallback_exc.code,
                        fallback_exc.safe_message,
                        retryable=fallback_exc.retryable,
                    ) from fallback_exc
            logger.warning(
                "screening_agent_schema_invalid",
                extra={
                    "component": "screening_agent",
                    "error_type": type(exc).__name__,
                },
            )
            raise EvaluatorProcessingError(
                "screening_agent_schema_invalid",
                "The Agno screening agent returned an invalid response",
                retryable=True,
            ) from exc

    @staticmethod
    def _validate_specialist_grounding(
        output: SpecialistOutput,
        evidence: tuple[EvaluationEvidence, ...],
        requirement: str,
    ) -> None:
        validate_grounding(output, evidence, requirement=requirement)
        allowed_ids = {item.chunk_id for item in evidence}
        cited_ids = set(output.supporting_chunk_ids) | set(
            output.contradictory_chunk_ids
        )
        if isinstance(output, AchievementSpecialistOutput):
            cited_ids.update(
                chunk_id
                for achievement in output.achievements
                for chunk_id in achievement.evidence_chunk_ids
            )
        elif isinstance(output, ExperienceSpecialistOutput):
            cited_ids.update(
                chunk_id
                for analysis in output.analysis
                for chunk_id in analysis.evidence_chunk_ids
            )
        elif isinstance(output, DomainSpecialistOutput):
            cited_ids.update(
                chunk_id
                for concept in output.concepts
                for chunk_id in concept.evidence_chunk_ids
            )
        elif isinstance(output, CareerConsistencySpecialistOutput):
            cited_ids.update(
                chunk_id
                for observation in output.observations
                for chunk_id in observation.evidence_chunk_ids
            )
        if not cited_ids.issubset(allowed_ids):
            raise EvaluatorProcessingError(
                "screening_evaluator_invalid_citation",
                "The screening specialist cited evidence outside the supplied context",
                retryable=True,
            )

    @staticmethod
    def _privacy_safe_specialist_details(
        output: EvidenceGroundedOutput,
    ) -> dict[str, object]:
        details = cast(dict[str, object], output.model_dump(mode="json"))
        details["evidence_chunk_ids"] = output.supporting_chunk_ids
        details["contradictory_chunk_ids"] = output.contradictory_chunk_ids
        details.pop("evidence", None)
        details.pop("contradictory_evidence", None)
        if isinstance(output, ScoredEvaluationOutput):
            details["score"] = output.score
        return details

    @staticmethod
    def _canonicalize_output(
        output: SpecialistOutputT,
        requirement: str,
        evidence: tuple[EvaluationEvidence, ...],
    ) -> SpecialistOutputT:
        sources = {item.chunk_id: item for item in evidence}

        def canonical_reference(
            reference: EvaluationEvidenceReference,
        ) -> EvaluationEvidenceReference:
            source = sources.get(reference.chunk_id)
            if source is None:
                return reference
            return reference.model_copy(
                update={
                    # The retrieval layer owns citation text and metadata. Compatible
                    # providers may paraphrase the supplied excerpt even when they
                    # select the correct chunk, so fall back to the canonical chunk.
                    "text": (
                        reference.text if reference.text in source.text else source.text
                    ),
                    "source_section": source.section,
                    "page": source.page,
                    "evidence_type": source.evidence_type,
                    "strength": source.strength,
                }
            )

        updates: dict[str, object] = {
            "requirement": requirement,
            "evidence": [canonical_reference(item) for item in output.evidence],
            "contradictory_evidence": [
                canonical_reference(item) for item in output.contradictory_evidence
            ],
        }
        if isinstance(output, ScoredEvaluationOutput) and output.match_status not in {
            "contradictory",
            "manual_review",
        }:
            updates["match_status"] = (
                "not_found"
                if output.rating == 0
                else "partial"
                if output.rating <= 2
                else "matched"
            )
        return output.model_copy(update=updates)

    async def evaluate(self, request: EvaluationRequest) -> LLMEvaluationOutput:
        if not request.evidence:
            return LLMEvaluationOutput(
                requirement=request.requirement_name,
                match_status="not_found",
                rating=0,
                confidence=100,
                reason="No supporting CV evidence was retrieved.",
                missing_information=["No supporting CV evidence was retrieved."],
            ).attach_specialist_provenance(
                name="no_evidence",
                version=ORCHESTRATOR_VERSION,
                details={"evidence_count": 0},
            )
        if request.requirement_type not in {
            "skill",
            "experience",
            "education",
            "achievement",
            "domain_knowledge",
            "career_consistency",
        }:
            return LLMEvaluationOutput(
                requirement=request.requirement_name,
                match_status="manual_review",
                rating=0,
                confidence=0,
                reason=(
                    f"No specialist is available yet for requirement type "
                    f"{request.requirement_type}."
                ),
                missing_information=[
                    f"No specialist supports requirement type {request.requirement_type}."
                ],
            ).attach_specialist_provenance(
                name="unsupported_specialist",
                version=ORCHESTRATOR_VERSION,
                details={"requirement_type": request.requirement_type},
            )

        payload = self._request_payload(request)
        captured: dict[str, BaseModel] = {}

        if request.requirement_type == "skill":
            specialist = self._agent(
                name="Skill Evaluator",
                agent_id=SKILL_SPECIALIST_VERSION,
                role="Evaluate demonstrated skill depth and relevance",
                instructions=[
                    *SKILL_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=SkillSpecialistOutput,
            )

            async def evaluate_skill_requirement() -> str:
                """Evaluate the supplied skill requirement using bounded CV evidence."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    SkillSpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_skill_requirement
            specialist_name = "skill_evaluator"
            specialist_version = SKILL_SPECIALIST_VERSION
        elif request.requirement_type == "experience":
            specialist = self._agent(
                name="Experience Evaluator",
                agent_id=EXPERIENCE_SPECIALIST_VERSION,
                role="Evaluate relevant work experience and ownership",
                instructions=[
                    *EXPERIENCE_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=ExperienceSpecialistOutput,
            )

            async def evaluate_experience_requirement() -> str:
                """Evaluate the supplied experience requirement using bounded CV evidence."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    ExperienceSpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_experience_requirement
            specialist_name = "experience_evaluator"
            specialist_version = EXPERIENCE_SPECIALIST_VERSION
        elif request.requirement_type == "education":
            specialist = self._agent(
                name="Education Evaluator",
                agent_id=EDUCATION_SPECIALIST_VERSION,
                role="Evaluate formal and equivalent alternative qualifications",
                instructions=[
                    *EDUCATION_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=EducationSpecialistOutput,
            )

            async def evaluate_education_requirement() -> str:
                """Evaluate education and equivalent qualifications from bounded evidence."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    EducationSpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_education_requirement
            specialist_name = "education_evaluator"
            specialist_version = EDUCATION_SPECIALIST_VERSION
        elif request.requirement_type == "achievement":
            specialist = self._agent(
                name="Achievement Evaluator",
                agent_id=ACHIEVEMENT_SPECIALIST_VERSION,
                role="Evaluate vacancy-relevant demonstrated impact",
                instructions=[
                    *ACHIEVEMENT_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=AchievementSpecialistOutput,
            )

            async def evaluate_achievement_requirement() -> str:
                """Evaluate demonstrated impact using bounded CV evidence."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    AchievementSpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_achievement_requirement
            specialist_name = "achievement_evaluator"
            specialist_version = ACHIEVEMENT_SPECIALIST_VERSION
        elif request.requirement_type == "domain_knowledge":
            specialist = self._agent(
                name="Domain Evaluator",
                agent_id=DOMAIN_SPECIALIST_VERSION,
                role="Evaluate direct and conceptually equivalent business-domain experience",
                instructions=[
                    *DOMAIN_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=DomainSpecialistOutput,
            )

            async def evaluate_domain_requirement() -> str:
                """Evaluate domain relevance using bounded CV evidence."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    DomainSpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_domain_requirement
            specialist_name = "domain_evaluator"
            specialist_version = DOMAIN_SPECIALIST_VERSION
        else:
            specialist = self._agent(
                name="Career Consistency Evaluator",
                agent_id=CAREER_CONSISTENCY_SPECIALIST_VERSION,
                role="Provide a neutral, non-scoring career chronology advisory",
                instructions=[
                    *CAREER_CONSISTENCY_SPECIALIST_INSTRUCTIONS,
                    *SPECIALIST_REVISION_INSTRUCTIONS,
                ],
                output_schema=CareerConsistencySpecialistOutput,
            )

            async def evaluate_career_consistency() -> str:
                """Analyze bounded work-history evidence without scoring suitability."""
                output = await self._run_typed(
                    specialist,
                    payload,
                    CareerConsistencySpecialistOutput,
                )
                output = self._canonicalize_output(
                    output,
                    request.requirement_name,
                    request.evidence,
                )
                self._validate_specialist_grounding(
                    output, request.evidence, request.requirement_name
                )
                captured["output"] = output
                return output.model_dump_json()

            tool = evaluate_career_consistency
            specialist_name = "career_consistency_evaluator"
            specialist_version = CAREER_CONSISTENCY_SPECIALIST_VERSION

        native_tool_calls = self._use_native_tool_calls
        if native_tool_calls:
            synthesis_payload = {
                "requirement_type": request.requirement_type,
                "requirement_name": request.requirement_name,
                "instruction": "Call the specialist tool and synthesize its result.",
            }
        else:
            specialist_result = await tool()
            synthesis_payload = {
                "requirement_type": request.requirement_type,
                "requirement_name": request.requirement_name,
                "instruction": (
                    "Synthesize the specialist result without calling another tool."
                ),
                "specialist_result": json.loads(specialist_result),
            }

        main_agent = self._agent(
            name="CV Screening Orchestrator",
            agent_id=ORCHESTRATOR_VERSION,
            role="Delegate evidence analysis and synthesize one criterion assessment",
            instructions=(
                MAIN_EVALUATOR_INSTRUCTIONS
                if native_tool_calls
                else MAIN_EVALUATOR_APPLICATION_TOOL_INSTRUCTIONS
            ),
            output_schema=LLMEvaluationOutput,
            tools=[tool] if native_tool_calls else None,
        )
        result = await self._run_typed(
            main_agent,
            json.dumps(synthesis_payload),
            LLMEvaluationOutput,
        )
        result = self._canonicalize_output(
            result,
            request.requirement_name,
            request.evidence,
        )
        specialist_output = captured.get("output")
        if specialist_output is None:
            raise EvaluatorProcessingError(
                "screening_agent_specialist_not_called",
                "The main screening agent did not call the required specialist",
                retryable=True,
            )
        validate_grounding(
            result,
            request.evidence,
            requirement=request.requirement_name,
        )
        if isinstance(specialist_output, ScoredEvaluationOutput):
            missing_information = list(
                dict.fromkeys(
                    [
                        *result.missing_information,
                        *specialist_output.missing_information,
                    ]
                )
            )
            result = result.model_copy(
                update={
                    "rating": specialist_output.rating,
                    "match_status": specialist_output.match_status,
                    "evidence": specialist_output.evidence,
                    "contradictory_evidence": (
                        specialist_output.contradictory_evidence
                    ),
                    "confidence": min(
                        result.confidence,
                        specialist_output.confidence,
                    ),
                    "missing_information": missing_information,
                }
            )
            validate_grounding(
                result,
                request.evidence,
                requirement=request.requirement_name,
            )
        specialist_details = self._privacy_safe_specialist_details(
            cast(EvidenceGroundedOutput, specialist_output)
        )
        specialist_details["invocation_mode"] = (
            "native_tool" if native_tool_calls else "application_tool"
        )
        if request.critic_feedback:
            specialist_details["critic_revision"] = {
                "performed": True,
                "feedback_count": len(request.critic_feedback),
            }
        return result.attach_specialist_provenance(
            name=specialist_name,
            version=specialist_version,
            details=specialist_details,
        )

    async def critique(
        self,
        request: EvidenceCriticRequest,
    ) -> EvidenceCriticOutput | None:
        if not request.criteria:
            return EvidenceCriticOutput(
                validation_status="passed",
                issues=[],
                summary="No scored criteria were available for critic review.",
            )
        critic = self._agent(
            name="Evidence Critic",
            agent_id=EVIDENCE_CRITIC_VERSION,
            role="Audit specialist assessments without creating new scores",
            instructions=EVIDENCE_CRITIC_INSTRUCTIONS,
            output_schema=EvidenceCriticOutput,
        )
        output = await self._run_typed(
            critic,
            self._critic_payload(request),
            EvidenceCriticOutput,
        )
        output = self._canonicalize_critic_output(output, request)
        self._validate_critic_output(output, request)
        return output

    async def finalize(
        self,
        request: FinalDecisionRequest,
    ) -> FinalDecisionOutput | None:
        if not self.configured:
            return None
        agent = self._agent(
            name="CV Screening Orchestrator",
            agent_id=ORCHESTRATOR_VERSION,
            role="Produce the final guarded AI recommendation for HR review",
            instructions=FINAL_DECISION_INSTRUCTIONS,
            output_schema=FinalDecisionOutput,
        )
        return await self._run_typed(
            agent,
            request.model_dump_json(),
            FinalDecisionOutput,
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
