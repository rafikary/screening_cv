import re
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.modules.parsing.schemas import (
    CandidateProfileExtraction,
    NormalizedParse,
    ParseQualityResult,
)


class EvidenceValidationError(ValueError):
    pass


def _searchable(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def validate_profile_evidence(profile: CandidateProfileExtraction, parsed: NormalizedParse) -> None:
    pages = {
        page.page_number: _searchable(page.markdown)
        for page in parsed.pages
        if page.success
    }
    invalid: list[str] = []
    evidence = [
        *(('skill', item.source_page, item.source_text) for item in profile.skills),
        *(('experience', item.source_page, item.source_text) for item in profile.experiences),
    ]
    for kind, page_number, source_text in evidence:
        page_text = pages.get(page_number)
        if page_text is None or _searchable(source_text) not in page_text:
            invalid.append(f"{kind}:page:{page_number}")
    if invalid:
        raise EvidenceValidationError("Profile evidence does not match parsed pages: " + ", ".join(invalid[:10]))


def _month_index(value: str) -> int:
    year, month = value.split("-")
    return int(year) * 12 + int(month) - 1


def calculate_total_experience_months(
    profile: CandidateProfileExtraction,
    *,
    as_of: date | None = None,
) -> int | None:
    current = as_of or datetime.now(UTC).date()
    current_month = current.year * 12 + current.month - 1
    covered: set[int] = set()
    for experience in profile.experiences:
        if experience.dates_ambiguous or experience.start_date is None:
            continue
        start = _month_index(experience.start_date)
        end = current_month if experience.is_current else (
            _month_index(experience.end_date) if experience.end_date else None
        )
        if end is None or end < start or end > current_month:
            continue
        covered.update(range(start, end + 1))
    return len(covered) if covered else None


def assess_parse_quality(
    parsed: NormalizedParse,
    profile: CandidateProfileExtraction,
    *,
    manual_review_threshold: int,
) -> ParseQualityResult:
    total_pages = len(parsed.pages)
    successful_pages = sum(1 for page in parsed.pages if page.success and bool(page.markdown.strip()))
    page_coverage = successful_pages / total_pages if total_pages else 0.0
    text = parsed.normalized_text
    usable_text = min(len(text) / 1000, 1.0)
    broken_chars = sum(1 for char in text if char == "\ufffd" or (ord(char) < 32 and char not in "\n\t"))
    broken_ratio = broken_chars / max(len(text), 1)
    character_quality = max(0.0, 1.0 - min(broken_ratio * 100, 1.0))
    section_names = {section.name for section in parsed.sections}
    detected_core = len(section_names.intersection({"experience", "skills", "education", "projects"}))
    section_confidence = min(detected_core / 3, 1.0)
    evidence_count = len(profile.skills) + len(profile.experiences)
    evidence_quality = 1.0 if evidence_count else 0.5
    dated = [item for item in profile.experiences if item.start_date and (item.end_date or item.is_current)]
    clear_dates = sum(1 for item in dated if not item.dates_ambiguous)
    date_clarity = clear_dates / len(profile.experiences) if profile.experiences else 0.5

    score = (
        page_coverage * 25
        + usable_text * 15
        + character_quality * 10
        + section_confidence * 20
        + evidence_quality * 20
        + date_clarity * 10
    )
    extraction_score = evidence_quality * 60 + date_clarity * 25 + (1.0 if profile.summary else 0.5) * 15
    score_decimal = Decimal(str(score)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    extraction_decimal = Decimal(str(extraction_score)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    reasons: list[str] = []
    if score_decimal < manual_review_threshold:
        if page_coverage < 0.8:
            reasons.append("incomplete_page_output")
        if usable_text < 0.6:
            reasons.append("low_text_coverage")
        if character_quality < 0.9:
            reasons.append("broken_characters")
        if section_confidence < 0.67:
            reasons.append("weak_section_detection")
        if evidence_count == 0:
            reasons.append("missing_profile_evidence")
        if profile.experiences and date_clarity < 0.6:
            reasons.append("ambiguous_experience_dates")
        if not reasons:
            reasons.append("low_parse_quality")

    return ParseQualityResult(
        score=score_decimal,
        extraction_score=extraction_decimal,
        signals={
            "total_pages": total_pages,
            "successful_pages": successful_pages,
            "page_coverage": round(page_coverage, 4),
            "usable_text": round(usable_text, 4),
            "broken_character_ratio": round(broken_ratio, 6),
            "section_detection_confidence": round(section_confidence, 4),
            "evidence_count": evidence_count,
            "date_clarity": round(date_clarity, 4),
        },
        manual_review_reasons=reasons,
    )
