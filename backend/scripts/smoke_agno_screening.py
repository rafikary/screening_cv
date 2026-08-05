import asyncio
import json
from pathlib import Path

from app.core.settings import get_settings
from app.modules.screening.agents import AgnoScreeningOrchestrator
from app.modules.screening.providers import (
    EvaluationEvidence,
    EvaluationRequest,
    EvidenceCriticCriterionInput,
    EvidenceCriticRequest,
    FinalCriterionInput,
    FinalDecisionRequest,
)


async def run() -> None:
    orchestrator = AgnoScreeningOrchestrator(get_settings())
    try:
        skill_request = EvaluationRequest(
            requirement_type="skill",
            requirement_name="Python",
            requirement_description="Production backend development",
            minimum_value=None,
            unit=None,
            requirement_id=1,
            is_required=True,
            evidence=(
                EvaluationEvidence(
                    chunk_id=1,
                    page=1,
                    section="experience",
                    text=(
                        "Built a Python API service and reduced batch processing "
                        "time by 40% during a 2025 production project."
                    ),
                ),
            ),
        )
        skill = await orchestrator.evaluate(skill_request)
        experience_request = EvaluationRequest(
            requirement_type="experience",
            requirement_name="Backend API ownership",
            requirement_description="Own production API implementation",
            minimum_value="2",
            unit="years",
            requirement_id=2,
            is_required=True,
            evidence=(
                EvaluationEvidence(
                    chunk_id=2,
                    page=1,
                    section="experience",
                    text=(
                        "Led design and delivery of production REST APIs from "
                        "January 2023 through December 2025."
                    ),
                ),
            ),
        )
        experience = await orchestrator.evaluate(experience_request)
        education_request = EvaluationRequest(
            requirement_type="education",
            requirement_name="Computer Science degree or equivalent qualification",
            requirement_description=(
                "Relevant formal education or equivalent professional qualification"
            ),
            minimum_value=None,
            unit=None,
            requirement_id=3,
            evidence=(
                EvaluationEvidence(
                    chunk_id=3,
                    page=2,
                    section="experience",
                    text=(
                        "Completed AWS Solutions Architect certification and four "
                        "years of backend engineering without a formal CS degree."
                    ),
                ),
            ),
        )
        education = await orchestrator.evaluate(education_request)
        achievement_request = EvaluationRequest(
            requirement_type="achievement",
            requirement_name="Production performance impact",
            requirement_description="Demonstrated measurable backend improvement",
            minimum_value=None,
            unit=None,
            requirement_id=4,
            evidence=(
                EvaluationEvidence(
                    chunk_id=4,
                    page=2,
                    section="experience",
                    text=(
                        "Reduced API latency by 45% through query and caching "
                        "optimization while owning production delivery."
                    ),
                ),
            ),
        )
        achievement = await orchestrator.evaluate(achievement_request)
        domain_request = EvaluationRequest(
            requirement_type="domain_knowledge",
            requirement_name="ERP business systems",
            requirement_description=(
                "Experience with enterprise operational workflows"
            ),
            minimum_value=None,
            unit=None,
            requirement_id=5,
            evidence=(
                EvaluationEvidence(
                    chunk_id=5,
                    page=3,
                    section="experience",
                    text=(
                        "Designed purchase-order approvals, inventory tracking, "
                        "and vendor management workflows for a multi-tenant SaaS "
                        "platform."
                    ),
                ),
            ),
        )
        domain = await orchestrator.evaluate(domain_request)
        career = await orchestrator.evaluate(
            EvaluationRequest(
                requirement_type="career_consistency",
                requirement_name="Neutral career chronology advisory",
                requirement_description=(
                    "Observe chronology without affecting score or recommendation"
                ),
                minimum_value=None,
                unit=None,
                evidence=(
                    EvaluationEvidence(
                        chunk_id=6,
                        page=3,
                        section="experience",
                        text=(
                            "Backend Engineer from January 2020 to December 2022. "
                            "No employment is listed from January through August 2023. "
                            "Senior Backend Engineer from September 2023 to present, "
                            "leading API delivery."
                        ),
                    ),
                ),
            )
        )
        gap_impacts = [
            item.get("impact")
            for item in career.specialist_details.get("observations", [])
            if item.get("category") == "gap"
        ]
        if any(impact != "none" for impact in gap_impacts):
            raise RuntimeError("Career advisory assigned impact to an employment gap")
        critic = await orchestrator.critique(
            EvidenceCriticRequest(
                criteria=(
                    EvidenceCriticCriterionInput(
                        request=skill_request,
                        result=skill,
                    ),
                    EvidenceCriticCriterionInput(
                        request=experience_request,
                        result=experience,
                    ),
                    EvidenceCriticCriterionInput(
                        request=education_request,
                        result=education,
                    ),
                    EvidenceCriticCriterionInput(
                        request=achievement_request,
                        result=achievement,
                    ),
                    EvidenceCriticCriterionInput(
                        request=domain_request,
                        result=domain,
                    ),
                )
            )
        )
        if critic is None:
            raise RuntimeError("Evidence critic did not return a result")
        decision = await orchestrator.finalize(
            FinalDecisionRequest(
                deterministic_score=82,
                deterministic_confidence=86,
                deterministic_recommendation="good_match",
                criteria=[
                    FinalCriterionInput(
                        requirement_name="Python",
                        requirement_type="skill",
                        is_required=True,
                        match_status=skill.match_status,
                        normalized_score=skill.score,
                        confidence_score=skill.confidence,
                        reason=skill.reason,
                    ),
                    FinalCriterionInput(
                        requirement_name="Backend API ownership",
                        requirement_type="experience",
                        is_required=True,
                        match_status=experience.match_status,
                        normalized_score=experience.score,
                        confidence_score=experience.confidence,
                        reason=experience.reason,
                    ),
                    FinalCriterionInput(
                        requirement_name="Computer Science degree or equivalent qualification",
                        requirement_type="education",
                        is_required=False,
                        match_status=education.match_status,
                        normalized_score=education.score,
                        confidence_score=education.confidence,
                        reason=education.reason,
                    ),
                    FinalCriterionInput(
                        requirement_name="Production performance impact",
                        requirement_type="achievement",
                        is_required=False,
                        match_status=achievement.match_status,
                        normalized_score=achievement.score,
                        confidence_score=achievement.confidence,
                        reason=achievement.reason,
                    ),
                    FinalCriterionInput(
                        requirement_name="ERP business systems",
                        requirement_type="domain_knowledge",
                        is_required=False,
                        match_status=domain.match_status,
                        normalized_score=domain.score,
                        confidence_score=domain.confidence,
                        reason=domain.reason,
                    ),
                ],
            )
        )
        summary = json.dumps(
            {
                "skill": {
                    "status": skill.match_status,
                    "specialist": skill.specialist_name,
                    "rating": skill.rating,
                    "score": skill.score,
                },
                "experience": {
                    "status": experience.match_status,
                    "specialist": experience.specialist_name,
                    "rating": experience.rating,
                    "score": experience.score,
                },
                "education": {
                    "status": education.match_status,
                    "specialist": education.specialist_name,
                    "rating": education.rating,
                    "score": education.score,
                    "qualification_path": education.specialist_details.get(
                        "qualification_path"
                    ),
                },
                "achievement": {
                    "status": achievement.match_status,
                    "specialist": achievement.specialist_name,
                    "rating": achievement.rating,
                    "score": achievement.score,
                    "highest_evidence_level": achievement.specialist_details.get(
                        "highest_evidence_level"
                    ),
                },
                "domain": {
                    "status": domain.match_status,
                    "specialist": domain.specialist_name,
                    "rating": domain.rating,
                    "score": domain.score,
                    "concepts": [
                        item.get("concept")
                        for item in domain.specialist_details.get("concepts", [])
                    ],
                },
                "career_consistency": {
                    "status": career.match_status,
                    "specialist": career.specialist_name,
                    "progression_signal": career.specialist_details.get(
                        "progression_signal"
                    ),
                    "gap_impacts": gap_impacts,
                    "affects_score": False,
                    "affects_recommendation": False,
                },
                "evidence_critic": {
                    "validation_status": critic.validation_status,
                    "issue_types": [item.issue_type for item in critic.issues],
                    "issue_count": len(critic.issues),
                },
                "final": {
                    "recommendation": decision.recommendation if decision else None,
                    "confidence": decision.confidence if decision else None,
                },
            }
        )
        Path("/tmp/agno-screening-smoke.json").write_text(summary, encoding="utf-8")
        print(summary, flush=True)
    finally:
        await orchestrator.aclose()


if __name__ == "__main__":
    asyncio.run(run())
