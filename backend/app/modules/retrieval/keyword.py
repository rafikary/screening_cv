import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.models.indexing import DocumentChunk
from app.modules.retrieval.query_generation import CriterionQuery

_TOKEN_PATTERN = re.compile(r"[^\W_]+(?:[.+#/-]+[^\W_]*)*", re.UNICODE)
_STOPWORDS = {
    "a",
    "an",
    "and",
    "at",
    "bukti",
    "dalam",
    "dan",
    "dari",
    "di",
    "evidence",
    "for",
    "in",
    "of",
    "pada",
    "professional",
    "requirement",
    "supporting",
    "the",
    "untuk",
    "usage",
    "with",
    "yang",
}


@dataclass(frozen=True, slots=True)
class KeywordHit:
    chunk_id: int
    score: float


def tokenize(text: str) -> list[str]:
    output: list[str] = []
    for raw_token in _TOKEN_PATTERN.findall(text.casefold()):
        token = raw_token.rstrip("./-")
        if token and token not in _STOPWORDS and len(token) > 1:
            output.append(token)
    return output


def _contains_phrase(tokens: list[str], phrase: str) -> bool:
    phrase_tokens = tokenize(phrase)
    if not phrase_tokens or len(phrase_tokens) > len(tokens):
        return False
    width = len(phrase_tokens)
    return any(tokens[start : start + width] == phrase_tokens for start in range(len(tokens) - width + 1))


def keyword_search(
    chunks: Sequence[DocumentChunk],
    query: CriterionQuery,
    *,
    limit: int,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[KeywordHit]:
    if not chunks or limit <= 0:
        return []
    lexical_source = " ".join(query.exact_phrases) or query.text
    query_terms = list(dict.fromkeys(tokenize(lexical_source)))
    if not query_terms:
        return []

    tokenized_chunks = [tokenize(chunk.content) for chunk in chunks]
    average_length = sum(len(tokens) for tokens in tokenized_chunks) / len(tokenized_chunks)
    average_length = average_length or 1.0
    document_frequency = {
        term: sum(term in set(tokens) for tokens in tokenized_chunks)
        for term in query_terms
    }
    raw_scores: list[tuple[DocumentChunk, float, bool]] = []
    document_count = len(chunks)
    for chunk, tokens in zip(chunks, tokenized_chunks, strict=True):
        frequencies = Counter(tokens)
        length_factor = 1 - b + b * len(tokens) / average_length
        score = 0.0
        for term in query_terms:
            frequency = frequencies[term]
            if not frequency:
                continue
            df = document_frequency[term]
            inverse_frequency = math.log(1 + (document_count - df + 0.5) / (df + 0.5))
            score += inverse_frequency * (
                frequency * (k1 + 1) / (frequency + k1 * length_factor)
            )
        exact = any(_contains_phrase(tokens, phrase) for phrase in query.exact_phrases)
        if score > 0 or exact:
            raw_scores.append((chunk, score, exact))

    if not raw_scores:
        return []
    maximum = max(score for _, score, _ in raw_scores) or 1.0
    ranked = sorted(
        (
            (
                chunk,
                min(1.0, 0.65 * (score / maximum) + 0.35 * float(exact)),
                exact,
            )
            for chunk, score, exact in raw_scores
        ),
        key=lambda item: (-item[1], -int(item[2]), item[0].chunk_index, item[0].id),
    )
    return [KeywordHit(chunk_id=chunk.id, score=score) for chunk, score, _ in ranked[:limit]]
