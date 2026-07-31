import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from chonkie import RecursiveChunker

from app.models.parsing import CandidateProfile, ParsedDocument
from app.modules.chunking.schemas import ChunkDraft
from app.modules.parsing.normalization import (
    CONTACT_LINE,
    EMAIL,
    PHONE,
    PROTECTED_LINE,
    normalize_markdown,
)
from app.modules.parsing.schemas import DetectedSection

PAGE_MARKER = re.compile(r"<!--\s*page:(\d+)\s*-->")
EXCLUDED_SECTIONS = {"personal_information", "skills", "experience"}


@dataclass(frozen=True, slots=True)
class SplitChunk:
    text: str
    start_index: int
    end_index: int


class SectionSplitter(Protocol):
    def split(self, text: str) -> list[SplitChunk]: ...


class ChonkieSectionSplitter:
    def __init__(self, chunk_size: int) -> None:
        self._chunker = RecursiveChunker(tokenizer="character", chunk_size=chunk_size)

    def split(self, text: str) -> list[SplitChunk]:
        return [
            SplitChunk(text=chunk.text, start_index=chunk.start_index, end_index=chunk.end_index)
            for chunk in self._chunker.chunk(text)
            if chunk.text.strip()
        ]


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _safe_content(content: str) -> str:
    lines: list[str] = []
    for line in content.splitlines():
        if PROTECTED_LINE.search(line) or CONTACT_LINE.search(line):
            continue
        safe_line = EMAIL.sub("[redacted-email]", line)
        safe_line = PHONE.sub("[redacted-phone]", safe_line)
        lines.append(safe_line)
    return normalize_markdown("\n".join(lines))


def _without_page_markers(content: str) -> str:
    return normalize_markdown(PAGE_MARKER.sub("", content))


def _page_at_offset(content: str, offset: int, default: int) -> int:
    page = default
    for match in PAGE_MARKER.finditer(content, 0, max(0, offset) + 1):
        page = int(match.group(1))
    return page


def _draft(
    *,
    chunk_type: str,
    section: str,
    content: str,
    page_number: int,
    end_page_number: int | None,
    chunk_index: int,
    metadata: dict[str, str | int | float | bool] | None = None,
) -> ChunkDraft:
    normalized = _without_page_markers(_safe_content(content))
    return ChunkDraft(
        chunk_type=chunk_type,
        section=section,
        content=normalized,
        content_hash=_content_hash(normalized),
        page_number=page_number,
        end_page_number=end_page_number,
        chunk_index=chunk_index,
        metadata=metadata or {},
    )


def _experience_content(experience) -> str:
    period = " - ".join(
        value
        for value in (
            experience.start_date,
            "present" if experience.is_current else experience.end_date,
        )
        if value
    )
    fields = [
        "Evidence type: work experience",
        f"Position: {experience.position}" if experience.position else None,
        f"Company: {experience.company}" if experience.company else None,
        f"Period: {period}" if period else None,
        f"Description: {experience.description}" if experience.description else None,
        f"Source evidence: {experience.source_text}",
    ]
    return "\n".join(value for value in fields if value)


def _skill_group_content(skills: Iterable) -> str:
    lines = ["Evidence type: skills"]
    for skill in skills:
        details = [skill.canonical_name, f"evidence level {skill.evidence_level}"]
        if skill.experience_months is not None:
            details.append(f"{skill.experience_months} months")
        lines.append(f"- {', '.join(details)}: {skill.source_text}")
    return "\n".join(lines)


def _section_drafts(
    section: DetectedSection,
    splitter: SectionSplitter,
    oversized_section_chars: int,
    start_index: int,
) -> list[ChunkDraft]:
    safe = _safe_content(section.content)
    if not safe:
        return []
    if len(safe) <= oversized_section_chars:
        return [
            _draft(
                chunk_type=section.name,
                section=section.name,
                content=safe,
                page_number=section.start_page,
                end_page_number=section.end_page,
                chunk_index=start_index,
                metadata={"source_kind": "parsed_section", "split_strategy": "section"},
            )
        ]

    drafts: list[ChunkDraft] = []
    for offset, chunk in enumerate(splitter.split(safe)):
        page = _page_at_offset(safe, chunk.start_index, section.start_page)
        end_page = _page_at_offset(safe, max(chunk.start_index, chunk.end_index - 1), page)
        drafts.append(
            _draft(
                chunk_type=section.name,
                section=section.name,
                content=chunk.text,
                page_number=page,
                end_page_number=end_page,
                chunk_index=start_index + offset,
                metadata={"source_kind": "parsed_section", "split_strategy": "chonkie_recursive"},
            )
        )
    return drafts


def build_candidate_chunks(
    parsed_document: ParsedDocument,
    profile: CandidateProfile,
    *,
    splitter: SectionSplitter,
    oversized_section_chars: int,
) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []

    for experience in profile.experiences:
        drafts.append(
            _draft(
                chunk_type="work_experience",
                section="experience",
                content=_experience_content(experience),
                page_number=experience.source_page,
                end_page_number=experience.source_page,
                chunk_index=len(drafts),
                metadata={"source_kind": "structured_experience", "source_id": experience.id},
            )
        )

    skill_groups: dict[tuple[int, str], list] = defaultdict(list)
    for skill in profile.skills:
        skill_groups[(skill.source_page, skill.source_section or "skills")].append(skill)
    for (page_number, source_section), skills in sorted(skill_groups.items()):
        drafts.append(
            _draft(
                chunk_type="skills",
                section="skills",
                content=_skill_group_content(skills),
                page_number=page_number,
                end_page_number=page_number,
                chunk_index=len(drafts),
                metadata={"source_kind": "structured_skills", "source_section": source_section},
            )
        )

    sections = [DetectedSection.model_validate(item) for item in parsed_document.sections_json]
    for section in sections:
        if section.name in EXCLUDED_SECTIONS:
            continue
        section_chunks = _section_drafts(
            section,
            splitter,
            oversized_section_chars,
            len(drafts),
        )
        drafts.extend(section_chunks)

    return [draft.model_copy(update={"chunk_index": index}) for index, draft in enumerate(drafts)]
