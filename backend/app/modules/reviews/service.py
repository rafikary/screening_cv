from typing import cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.settings import Settings
from app.models.feedback import ScreeningFeedback
from app.models.review import ScreeningDecision
from app.models.screening import ScreeningCriterionResult, ScreeningRun
from app.models.user import User
from app.modules.candidates.service import record_audit
from app.modules.reviews.schemas import (
    DecisionCreateRequest,
    DecisionResponse,
    HumanDecision,
    ReviewBoardItem,
    ReviewBoardResponse,
    ReviewCriterionSummary,
)
from app.modules.screening.schemas import MatchStatus, Recommendation
from app.modules.screening.service import (
    ScreeningNotFoundError,
    ScreeningStateError,
    get_vacancy_ranking,
    recruiter_summary_response,
)


class ReviewNotFoundError(LookupError):
    pass


class ReviewStateError(RuntimeError):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


async def require_active_actor(
    session: AsyncSession,
    organization_id: int,
    actor_user_id: int,
) -> User:
    actor = await session.scalar(
        select(User).where(
            User.id == actor_user_id,
            User.organization_id == organization_id,
            User.is_active.is_(True),
        )
    )
    if actor is None:
        raise ReviewNotFoundError("Actor user not found")
    return actor


async def load_owned_run(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    *,
    lock: bool = False,
    include_results: bool = False,
) -> ScreeningRun:
    statement = select(ScreeningRun).where(
        ScreeningRun.id == run_id,
        ScreeningRun.organization_id == organization_id,
    )
    if include_results:
        statement = statement.options(
            selectinload(ScreeningRun.criterion_results).selectinload(
                ScreeningCriterionResult.evidence
            )
        )
    if lock:
        statement = statement.with_for_update(of=ScreeningRun)
    run = await session.scalar(statement)
    if run is None:
        raise ReviewNotFoundError("Screening run not found")
    return run


def ensure_run_is_reviewable(run: ScreeningRun) -> None:
    if run.status not in {"completed", "manual_review"}:
        raise ReviewStateError(
            "screening_run_not_reviewable",
            "Only completed or manual-review screening runs can be reviewed",
        )
    if run.source_deleted_at is not None:
        raise ReviewStateError(
            "screening_source_deleted",
            "The source document for this screening run has been deleted",
        )
    if run.recommendation is None:
        raise ReviewStateError(
            "screening_result_incomplete",
            "The screening run has no recommendation to review",
        )


def decision_response(
    decision: ScreeningDecision,
    recommendation: Recommendation,
) -> DecisionResponse:
    return DecisionResponse(
        id=decision.id,
        run_id=decision.screening_run_id,
        ai_recommendation=recommendation,
        hr_decision=cast(HumanDecision, decision.decision),
        rationale=decision.rationale,
        actor_user_id=decision.actor_user_id,
        previous_decision_id=decision.previous_decision_id,
        redacted_at=decision.redacted_at,
        created_at=decision.created_at,
    )


async def create_decision(
    session: AsyncSession,
    organization_id: int,
    run_id: int,
    actor_user_id: int,
    payload: DecisionCreateRequest,
) -> DecisionResponse:
    await require_active_actor(session, organization_id, actor_user_id)
    run = await load_owned_run(
        session,
        organization_id,
        run_id,
        lock=True,
    )
    ensure_run_is_reviewable(run)
    previous = await session.scalar(
        select(ScreeningDecision)
        .where(
            ScreeningDecision.organization_id == organization_id,
            ScreeningDecision.screening_run_id == run_id,
        )
        .order_by(
            ScreeningDecision.created_at.desc(),
            ScreeningDecision.id.desc(),
        )
        .limit(1)
    )
    decision = ScreeningDecision(
        organization_id=organization_id,
        screening_run_id=run_id,
        actor_user_id=actor_user_id,
        previous_decision_id=previous.id if previous else None,
        decision=payload.decision,
        rationale=payload.rationale.strip(),
    )
    session.add(decision)
    await session.flush()
    await record_audit(
        session,
        organization_id,
        actor_user_id,
        "screening_decision.created",
        "screening_decision",
        decision.id,
        {
            "screening_run_id": run_id,
            "decision": payload.decision,
            "previous_decision_id": decision.previous_decision_id,
            "ai_recommendation": run.recommendation,
        },
    )
    await session.commit()
    return decision_response(
        decision,
        cast(Recommendation, run.recommendation),
    )


async def get_review_board(
    session: AsyncSession,
    settings: Settings,
    organization_id: int,
    vacancy_id: int,
    *,
    limit: int,
    offset: int,
) -> ReviewBoardResponse:
    try:
        ranking = await get_vacancy_ranking(
            session,
            settings,
            organization_id,
            vacancy_id,
        )
    except ScreeningNotFoundError as exc:
        raise ReviewNotFoundError(str(exc)) from exc
    except ScreeningStateError as exc:
        raise ReviewStateError(exc.code, exc.safe_message) from exc

    total = len(ranking.items)
    page = ranking.items[offset : offset + limit]
    run_ids = [item.run_id for item in page]
    if not run_ids:
        return ReviewBoardResponse(
            vacancy_id=vacancy_id,
            requirement_version_id=ranking.requirement_version_id,
            requirement_version=ranking.requirement_version,
            scoring_version=ranking.scoring_version,
            items=[],
            total=total,
            limit=limit,
            offset=offset,
        )

    runs = list(
        await session.scalars(
            select(ScreeningRun)
            .where(
                ScreeningRun.organization_id == organization_id,
                ScreeningRun.id.in_(run_ids),
            )
            .options(
                selectinload(ScreeningRun.criterion_results).selectinload(
                    ScreeningCriterionResult.evidence
                )
            )
        )
    )
    run_by_id = {run.id: run for run in runs}

    decisions = list(
        await session.scalars(
            select(ScreeningDecision)
            .where(
                ScreeningDecision.organization_id == organization_id,
                ScreeningDecision.screening_run_id.in_(run_ids),
            )
            .order_by(
                ScreeningDecision.screening_run_id,
                ScreeningDecision.created_at.desc(),
                ScreeningDecision.id.desc(),
            )
        )
    )
    latest_decision: dict[int, ScreeningDecision] = {}
    for historical_decision in decisions:
        latest_decision.setdefault(
            historical_decision.screening_run_id,
            historical_decision,
        )

    feedback_counts = {
        run_id: int(count)
        for run_id, count in (
            await session.execute(
                select(
                    ScreeningFeedback.screening_run_id,
                    func.count(ScreeningFeedback.id),
                )
                .where(
                    ScreeningFeedback.organization_id == organization_id,
                    ScreeningFeedback.screening_run_id.in_(run_ids),
                )
                .group_by(ScreeningFeedback.screening_run_id)
            )
        )
    }

    items: list[ReviewBoardItem] = []
    for ranking_item in page:
        run = run_by_id.get(ranking_item.run_id)
        if run is None:
            continue
        latest = latest_decision.get(run.id)
        criteria = [
            ReviewCriterionSummary(
                criterion_result_id=criterion.id,
                requirement_id=criterion.vacancy_requirement_id,
                requirement_type=criterion.requirement_type,
                requirement_name=criterion.requirement_name,
                is_required=criterion.is_required,
                weight=criterion.weight,
                match_status=cast(MatchStatus, criterion.match_status),
                normalized_score=criterion.normalized_score,
                confidence_score=criterion.confidence_score,
                score_dimension=criterion.score_dimension,
                configured_weight=criterion.configured_weight,
                evidence_count=len(criterion.evidence),
            )
            for criterion in run.criterion_results
        ]
        items.append(
            ReviewBoardItem(
                rank=ranking_item.rank,
                run_id=run.id,
                candidate_id=ranking_item.candidate_id,
                candidate_name=ranking_item.candidate_name,
                document_id=ranking_item.document_id,
                final_score=ranking_item.final_score,
                competitiveness_score=ranking_item.competitiveness_score,
                eligibility_status=ranking_item.eligibility_status,
                must_have_met=run.must_have_met,
                must_have_total=run.must_have_total,
                critical_missing=list(run.critical_missing_json or []),
                unclear_requirements=list(run.unclear_requirements_json or []),
                strengths=list(run.strengths_json or []),
                recruiter_summary=recruiter_summary_response(run),
                confidence_score=ranking_item.confidence_score,
                confidence_level=ranking_item.confidence_level,
                ai_recommendation=ranking_item.recommendation,
                hr_decision=(cast(HumanDecision, latest.decision) if latest else None),
                decision_rationale=latest.rationale if latest else None,
                decision_actor_user_id=latest.actor_user_id if latest else None,
                decision_created_at=latest.created_at if latest else None,
                feedback_count=feedback_counts.get(run.id, 0),
                completed_at=ranking_item.completed_at,
                criteria=criteria,
            )
        )

    return ReviewBoardResponse(
        vacancy_id=vacancy_id,
        requirement_version_id=ranking.requirement_version_id,
        requirement_version=ranking.requirement_version,
        scoring_version=ranking.scoring_version,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )
