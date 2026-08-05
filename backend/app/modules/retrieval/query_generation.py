import re
from dataclasses import dataclass
from decimal import Decimal

from app.models.vacancy import VacancyRequirement


@dataclass(frozen=True, slots=True)
class CriterionQuery:
    requirement_id: int
    requirement_type: str
    requirement_name: str
    text: str
    exact_phrases: tuple[str, ...]
    preferred_sections: frozenset[str]


_PREFERRED_SECTIONS: dict[str, frozenset[str]] = {
    "skill": frozenset({"skills", "experience", "projects"}),
    "experience": frozenset({"experience", "summary"}),
    "education": frozenset(
        {"education", "certifications", "certification", "projects", "experience"}
    ),
    "achievement": frozenset({"achievements", "experience", "projects", "summary"}),
    "certification": frozenset({"certifications", "certification"}),
    "language": frozenset({"languages", "language", "skills"}),
    "location": frozenset({"summary", "location"}),
    "responsibility": frozenset({"experience", "projects"}),
    "domain_knowledge": frozenset({"experience", "projects", "skills", "summary"}),
    "availability": frozenset({"summary", "availability"}),
    "custom": frozenset(),
}


def _compact(value: str | None) -> str | None:
    if not value:
        return None
    compacted = re.sub(r"\s+", " ", value).strip()
    return compacted or None


def _decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def generate_criterion_query(
    requirement: VacancyRequirement,
    *,
    query_version: str,
) -> CriterionQuery:
    del query_version  # The caller records the version alongside every result.
    name = (
        _compact(requirement.canonical_name)
        or _compact(requirement.name)
        or "requirement"
    )
    display_name = _compact(requirement.name) or name
    requirement_type = requirement.requirement_type

    if requirement_type == "skill":
        lead = f"Evidence of professional usage of {name}."
    elif requirement_type == "experience":
        minimum = requirement.minimum_value
        if minimum is not None:
            unit = _compact(requirement.unit) or "years"
            lead = f"Evidence of at least {_decimal_text(minimum)} {unit} of experience in {name}."
        else:
            lead = f"Evidence of professional experience in {name}."
    elif requirement_type == "education":
        lead = (
            f"Evidence of formal education or an equivalent qualification in {name}, "
            "including relevant projects, certifications, training, or professional experience."
        )
    elif requirement_type == "achievement":
        lead = (
            f"Evidence of demonstrated impact relevant to {name}, including measured "
            "outcomes, scale, leadership, or delivery results."
        )
    elif requirement_type == "certification":
        lead = f"Evidence of a valid certification in {name}."
    elif requirement_type == "language":
        lead = f"Evidence of language proficiency in {name}."
    elif requirement_type == "responsibility":
        lead = f"Evidence of performing the responsibility: {name}."
    elif requirement_type == "domain_knowledge":
        lead = (
            f"Evidence of direct or conceptually equivalent applied domain knowledge in {name}, "
            "including related business processes and workflows."
        )
    elif requirement_type == "location":
        lead = f"Evidence related to the location requirement: {name}."
    elif requirement_type == "availability":
        lead = f"Evidence related to the availability requirement: {name}."
    else:
        lead = f"Evidence supporting the requirement: {name}."

    details = [
        detail
        for detail in (
            _compact(requirement.description),
            _compact(requirement.evidence),
        )
        if detail
    ]
    query_text = " ".join([lead, *details])
    exact_phrases = tuple(
        dict.fromkeys(
            phrase.casefold()
            for phrase in (name, display_name)
            if phrase and len(phrase) <= 240
        )
    )
    return CriterionQuery(
        requirement_id=requirement.id,
        requirement_type=requirement_type,
        requirement_name=display_name,
        text=query_text,
        exact_phrases=exact_phrases,
        preferred_sections=_PREFERRED_SECTIONS.get(requirement_type, frozenset()),
    )
