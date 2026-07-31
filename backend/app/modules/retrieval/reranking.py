from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.core.settings import Settings
from app.models.indexing import DocumentChunk
from app.modules.retrieval.keyword import KeywordHit

type RetrievalStrategy = Literal["dense", "keyword"]


@dataclass(frozen=True, slots=True)
class DenseHit:
    chunk_id: int
    score: float


@dataclass(frozen=True, slots=True)
class MergedHit:
    chunk: DocumentChunk
    dense_score: float | None
    keyword_score: float | None
    retrieval_score: float
    matched_by: tuple[RetrievalStrategy, ...]


@dataclass(frozen=True, slots=True)
class RankedHit:
    chunk: DocumentChunk
    dense_score: float | None
    keyword_score: float | None
    retrieval_score: float
    reranker_score: float
    evidence_strength: int
    matched_by: tuple[RetrievalStrategy, ...]


def merge_results(
    chunks: Mapping[int, DocumentChunk],
    dense_hits: Sequence[DenseHit],
    keyword_hits: Sequence[KeywordHit],
    *,
    rrf_k: float,
) -> list[MergedHit]:
    dense_by_id = {hit.chunk_id: (rank, hit.score) for rank, hit in enumerate(dense_hits, start=1)}
    keyword_by_id = {hit.chunk_id: (rank, hit.score) for rank, hit in enumerate(keyword_hits, start=1)}
    candidate_ids = set(dense_by_id) | set(keyword_by_id)
    maximum_rrf = 2 / (rrf_k + 1)
    output: list[MergedHit] = []
    for chunk_id in candidate_ids:
        chunk = chunks.get(chunk_id)
        if chunk is None:
            continue
        dense = dense_by_id.get(chunk_id)
        keyword = keyword_by_id.get(chunk_id)
        raw_rrf = (1 / (rrf_k + dense[0]) if dense else 0.0) + (
            1 / (rrf_k + keyword[0]) if keyword else 0.0
        )
        strategies: list[RetrievalStrategy] = []
        if dense is not None:
            strategies.append("dense")
        if keyword is not None:
            strategies.append("keyword")
        output.append(
            MergedHit(
                chunk=chunk,
                dense_score=dense[1] if dense else None,
                keyword_score=keyword[1] if keyword else None,
                retrieval_score=min(1.0, raw_rrf / maximum_rrf),
                matched_by=tuple(strategies),
            )
        )
    return sorted(
        output,
        key=lambda item: (
            -item.retrieval_score,
            -(item.dense_score or 0.0),
            -(item.keyword_score or 0.0),
            item.chunk.chunk_index,
            item.chunk.id,
        ),
    )


def rerank_results(
    hits: Sequence[MergedHit],
    *,
    preferred_sections: frozenset[str],
    settings: Settings,
    top_k: int,
) -> list[RankedHit]:
    ranked: list[RankedHit] = []
    for hit in hits:
        section_score = float(hit.chunk.section.casefold() in preferred_sections)
        score = min(
            1.0,
            0.45 * (hit.dense_score or 0.0)
            + 0.35 * (hit.keyword_score or 0.0)
            + 0.10 * hit.retrieval_score
            + 0.10 * section_score,
        )
        if score < settings.retrieval_min_score:
            continue
        if score >= settings.retrieval_strong_score:
            strength = 3
        elif score >= settings.retrieval_moderate_score:
            strength = 2
        else:
            strength = 1
        ranked.append(
            RankedHit(
                chunk=hit.chunk,
                dense_score=hit.dense_score,
                keyword_score=hit.keyword_score,
                retrieval_score=hit.retrieval_score,
                reranker_score=score,
                evidence_strength=strength,
                matched_by=hit.matched_by,
            )
        )
    ranked.sort(
        key=lambda item: (
            -item.reranker_score,
            -item.retrieval_score,
            item.chunk.chunk_index,
            item.chunk.id,
        )
    )
    return ranked[:top_k]
