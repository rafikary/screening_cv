import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher

from app.modules.parsing.normalization import compound_section_heading_count
from app.modules.parsing.schemas import (
    CandidateExperienceExtraction,
    CandidateProfileExtraction,
    CandidateSkillExtraction,
    NormalizedParse,
    ParseQualityResult,
)


class EvidenceValidationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ProfileEvidenceResolution:
    profile: CandidateProfileExtraction
    canonicalized_count: int
    dropped_count: int


@dataclass(frozen=True, slots=True)
class _EvidenceReferenceResolution:
    source_page: int
    source_text: str
    identity_fallback: bool = False


def _searchable(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _contains_normalized_quote(page_text: str, source_text: str) -> bool:
    page = _searchable(page_text)
    quote = _searchable(source_text)
    if not page or not quote:
        return False
    prefix = r"(?<!\w)" if quote[0].isalnum() else ""
    suffix = r"(?!\w)" if quote[-1].isalnum() else ""
    return re.search(f"{prefix}{re.escape(quote)}{suffix}", page) is not None


def _semantic_searchable(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = normalized.replace("&", " and ")
    normalized = re.sub(r"[^\w]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _page_windows(markdown: str, *, max_lines: int = 8) -> list[str]:
    lines = markdown.splitlines()
    windows: list[str] = []
    for start in range(len(lines)):
        for end in range(start + 1, min(len(lines), start + max_lines) + 1):
            candidate = "\n".join(lines[start:end]).strip()
            if candidate and len(candidate) <= 2000:
                windows.append(candidate)
    return windows


def _semantic_match_score(quote: str, candidate: str) -> float:
    if not quote or not candidate:
        return 0.0
    quote_terms = quote.split()
    candidate_terms = candidate.split()
    if len(quote_terms) < 3 or len(candidate_terms) < 3:
        return 0.0
    if quote == candidate:
        return 1.0
    if quote in candidate:
        coverage = len(quote) / len(candidate)
        return 0.98 if coverage >= 0.6 else 0.0
    if candidate in quote:
        coverage = len(candidate) / len(quote)
        return 0.96 if coverage >= 0.8 else 0.0
    quote_set = set(quote_terms)
    candidate_set = set(candidate_terms)
    overlap = len(quote_set & candidate_set) / max(len(quote_set | candidate_set), 1)
    similarity = SequenceMatcher(None, quote, candidate).ratio()
    return similarity if overlap >= 0.8 and similarity >= 0.9 else 0.0


def _usable_anchor(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = _semantic_searchable(value)
    if len(normalized) < 3 or not any(character.isalnum() for character in normalized):
        return None
    return normalized


def _item_anchors(
    item: CandidateSkillExtraction | CandidateExperienceExtraction,
) -> tuple[str, ...]:
    values = (
        (item.name, item.canonical_name)
        if isinstance(item, CandidateSkillExtraction)
        else (item.company, item.position)
    )
    return tuple(
        dict.fromkeys(
            anchor for value in values if (anchor := _usable_anchor(value)) is not None
        )
    )


def _anchor_match_count(anchors: tuple[str, ...], candidate: str) -> int:
    bounded_candidate = f" {candidate} "
    return sum(1 for anchor in anchors if f" {anchor} " in bounded_candidate)


def _resolve_evidence_reference(
    source_page: int,
    source_text: str,
    pages: dict[int, str],
    *,
    anchors: tuple[str, ...],
    required_anchor_count: int,
) -> _EvidenceReferenceResolution | None:
    quote = _searchable(source_text)
    page_order = [source_page, *(page for page in pages if page != source_page)]
    for page_number in page_order:
        page_text = pages.get(page_number)
        if (
            page_text is not None
            and quote
            and _contains_normalized_quote(page_text, source_text)
        ):
            return _EvidenceReferenceResolution(page_number, source_text)

    semantic_quote = _semantic_searchable(source_text)
    matches: list[tuple[float, bool, int, str]] = []
    for page_number in page_order:
        page_text = pages.get(page_number)
        if page_text is None:
            continue
        for candidate in _page_windows(page_text):
            score = _semantic_match_score(
                semantic_quote,
                _semantic_searchable(candidate),
            )
            if score:
                matches.append(
                    (score, page_number == source_page, page_number, candidate)
                )
    if not matches:
        anchor_matches: list[tuple[int, bool, int, str]] = []
        for page_number in page_order:
            page_text = pages.get(page_number)
            if page_text is None:
                continue
            for candidate in _page_windows(page_text, max_lines=4):
                match_count = _anchor_match_count(
                    anchors,
                    _semantic_searchable(candidate),
                )
                if match_count >= required_anchor_count:
                    anchor_matches.append(
                        (
                            match_count,
                            page_number == source_page,
                            page_number,
                            candidate,
                        )
                    )
        if not anchor_matches:
            return None
        _, _, page_number, candidate = max(
            anchor_matches,
            key=lambda item: (item[0], item[1], -len(item[3])),
        )
        return _EvidenceReferenceResolution(
            page_number,
            candidate,
            identity_fallback=True,
        )
    _, _, page_number, candidate = max(
        matches,
        key=lambda item: (item[0], item[1], -len(item[3])),
    )
    return _EvidenceReferenceResolution(page_number, candidate)


def _reconcile_evidence_items[
    EvidenceItemT: (CandidateSkillExtraction, CandidateExperienceExtraction)
](
    items: list[EvidenceItemT],
    pages: dict[int, str],
) -> tuple[list[EvidenceItemT], int, int]:
    resolved_items: list[EvidenceItemT] = []
    canonicalized_count = 0
    dropped_count = 0
    for item in items:
        anchors = _item_anchors(item)
        reference = _resolve_evidence_reference(
            item.source_page,
            item.source_text,
            pages,
            anchors=anchors,
            required_anchor_count=(
                max(1, len(anchors))
                if isinstance(item, CandidateExperienceExtraction)
                else 1
            ),
        )
        if reference is None:
            dropped_count += 1
            continue
        updates: dict[str, object] = {
            "source_page": reference.source_page,
            "source_text": reference.source_text,
        }
        if reference.identity_fallback and isinstance(item, CandidateSkillExtraction):
            updates.update({"evidence_level": 1, "experience_months": None})
        if any(getattr(item, key) != value for key, value in updates.items()):
            canonicalized_count += 1
            item = item.model_copy(update=updates)
        resolved_items.append(item)
    return resolved_items, canonicalized_count, dropped_count


def reconcile_profile_evidence(
    profile: CandidateProfileExtraction,
    parsed: NormalizedParse,
) -> ProfileEvidenceResolution:
    pages = {
        page.page_number: page.markdown
        for page in parsed.pages
        if page.success and page.markdown.strip()
    }
    skills, canonicalized_skills, dropped_skills = _reconcile_evidence_items(
        profile.skills,
        pages,
    )
    experiences, canonicalized_experiences, dropped_experiences = (
        _reconcile_evidence_items(profile.experiences, pages)
    )

    reconciled = profile.model_copy(
        update={
            "skills": skills,
            "experiences": experiences,
        }
    )
    return ProfileEvidenceResolution(
        profile=reconciled,
        canonicalized_count=canonicalized_skills + canonicalized_experiences,
        dropped_count=dropped_skills + dropped_experiences,
    )


def validate_profile_evidence(
    profile: CandidateProfileExtraction, parsed: NormalizedParse
) -> None:
    pages = {page.page_number: page.markdown for page in parsed.pages if page.success}
    invalid: list[str] = []
    evidence = [
        *(("skill", item.source_page, item.source_text) for item in profile.skills),
        *(
            ("experience", item.source_page, item.source_text)
            for item in profile.experiences
        ),
    ]
    for kind, page_number, source_text in evidence:
        page_text = pages.get(page_number)
        if page_text is None or not _contains_normalized_quote(page_text, source_text):
            invalid.append(f"{kind}:page:{page_number}")
    if invalid:
        raise EvidenceValidationError(
            "Profile evidence does not match parsed pages: " + ", ".join(invalid[:10])
        )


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
        end = (
            current_month
            if experience.is_current
            else (_month_index(experience.end_date) if experience.end_date else None)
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
    successful_pages = sum(
        1 for page in parsed.pages if page.success and bool(page.markdown.strip())
    )
    page_coverage = successful_pages / total_pages if total_pages else 0.0
    text = parsed.normalized_text
    usable_text = min(len(text) / 1000, 1.0)
    broken_chars = sum(
        1
        for char in text
        if char == "\ufffd" or (ord(char) < 32 and char not in "\n\t")
    )
    broken_ratio = broken_chars / max(len(text), 1)
    character_quality = max(0.0, 1.0 - min(broken_ratio * 100, 1.0))
    section_names = {section.name for section in parsed.sections}
    compound_headings = compound_section_heading_count(parsed.pages)
    recognized_sections = [
        section.name for section in parsed.sections if section.name != "other"
    ]
    fragmented_sections = sum(
        1
        for index, name in enumerate(recognized_sections)
        if name in recognized_sections[:index] and recognized_sections[index - 1] != name
    )
    detected_core = len(
        section_names.intersection({"experience", "skills", "education", "projects"})
    )
    section_confidence = min(detected_core / 3, 1.0)
    evidence_count = len(profile.skills) + len(profile.experiences)
    evidence_quality = 1.0 if evidence_count else 0.5
    dated = [
        item
        for item in profile.experiences
        if item.start_date and (item.end_date or item.is_current)
    ]
    clear_dates = sum(1 for item in dated if not item.dates_ambiguous)
    date_clarity = (
        clear_dates / len(profile.experiences) if profile.experiences else 0.5
    )

    score = (
        page_coverage * 25
        + usable_text * 15
        + character_quality * 10
        + section_confidence * 20
        + evidence_quality * 20
        + date_clarity * 10
    )
    extraction_score = (
        evidence_quality * 60
        + date_clarity * 25
        + (1.0 if profile.summary else 0.5) * 15
    )
    score_decimal = Decimal(str(score)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    extraction_decimal = Decimal(str(extraction_score)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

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
    if compound_headings or fragmented_sections >= 2:
        reasons.append("ambiguous_section_layout")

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
            "compound_section_heading_count": compound_headings,
            "fragmented_section_count": fragmented_sections,
            "evidence_count": evidence_count,
            "date_clarity": round(date_clarity, 4),
        },
        manual_review_reasons=reasons,
    )
