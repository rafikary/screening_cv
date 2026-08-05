import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.modules.parsing.schemas import DetectedSection, NormalizedParse, ParsedPage

SECTION_ALIASES = {
    "personal_information": {
        "personal information",
        "personal details",
        "contact",
        "kontak",
        "data diri",
        "profil pribadi",
    },
    "summary": {
        "summary",
        "profile",
        "professional summary",
        "career summary",
        "professional profile",
        "objective",
        "ringkasan",
        "profil",
        "tentang saya",
    },
    "skills": {
        "skills",
        "technical skills",
        "core competencies",
        "skills and tools",
        "technical expertise",
        "technologies",
        "keahlian",
        "keterampilan",
        "kompetensi",
    },
    "experience": {
        "experience",
        "work experience",
        "professional experience",
        "employment history",
        "work history",
        "professional background",
        "pengalaman",
        "pengalaman kerja",
        "riwayat pekerjaan",
    },
    "projects": {
        "projects",
        "project experience",
        "personal projects",
        "proyek",
        "project",
    },
    "education": {
        "education",
        "academic background",
        "academic qualifications",
        "pendidikan",
        "riwayat pendidikan",
    },
    "certifications": {
        "certifications",
        "certificates",
        "credentials",
        "licenses",
        "licenses and certifications",
        "sertifikasi",
        "lisensi dan sertifikasi",
    },
    "languages": {"languages", "language", "bahasa"},
    "achievements": {
        "achievements",
        "awards",
        "accomplishments",
        "professional highlights",
        "penghargaan",
        "prestasi",
    },
    "publications": {"publications", "publication", "publikasi"},
}

ALIAS_TO_SECTION = {
    alias: section for section, aliases in SECTION_ALIASES.items() for alias in aliases
}
PROTECTED_LINE = re.compile(
    r"^\s*(?:date of birth|birth date|tanggal lahir|age|usia|gender|jenis kelamin|religion|agama|"
    r"ethnicity|suku|marital status|status pernikahan|nationality|kewarganegaraan)\s*[:\-]",
    re.IGNORECASE,
)
CONTACT_LINE = re.compile(
    r"^\s*(?:e-?mail|phone|mobile|telephone|whatsapp|telepon|no\.?\s*hp|address|alamat|"
    r"location|lokasi|domisili)\s*[:\-]",
    re.IGNORECASE,
)
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
DATE_FRAGMENT = re.compile(r"\b(?:19|20)\d{2}(?:-(?:0[1-9]|1[0-2]))?\b")
LOCATION_LINE = re.compile(
    r"^\s*(?:address|alamat|location|lokasi|domisili)\s*[:\-]\s*(?P<value>.+?)\s*$",
    re.IGNORECASE,
)
MARKDOWN_PREFIX = re.compile(r"^\s*(?:#{1,6}\s*|[-*+]\s+|>\s*)")


@dataclass(frozen=True, slots=True)
class CandidateIdentity:
    display_name: str | None
    email: str | None
    phone: str | None
    location: str | None


def normalize_markdown(value: str) -> str:
    value = (
        unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    )
    lines = [re.sub(r"[\t ]+", " ", line).rstrip() for line in value.split("\n")]
    compact: list[str] = []
    blank = False
    for line in lines:
        if line:
            compact.append(line)
            blank = False
        elif not blank:
            compact.append("")
            blank = True
    return "\n".join(compact).strip()


def _redact_phone_numbers(value: str) -> str:
    protected_dates: list[str] = []
    placeholder = "__protected_date__"

    def protect_date(match: re.Match[str]) -> str:
        protected_dates.append(match.group(0))
        return placeholder

    redacted = PHONE.sub("[redacted-phone]", DATE_FRAGMENT.sub(protect_date, value))
    for original in protected_dates:
        redacted = redacted.replace(placeholder, original, 1)
    return redacted


def normalize_provider_pages(pages: Iterable[ParsedPage]) -> NormalizedParse:
    by_number: dict[int, ParsedPage] = {}
    for page in pages:
        normalized = page.model_copy(
            update={"markdown": normalize_markdown(page.markdown)}
        )
        previous = by_number.get(page.page_number)
        if previous is None or (normalized.success and not previous.success):
            by_number[page.page_number] = normalized
    ordered = [by_number[number] for number in sorted(by_number)]
    text_parts = [
        f"<!-- page:{page.page_number} -->\n{page.markdown}"
        for page in ordered
        if page.success and page.markdown
    ]
    sections = detect_sections(ordered)
    return NormalizedParse(
        normalized_text="\n\n".join(text_parts),
        pages=ordered,
        sections=sections,
    )


def extract_candidate_identity(parsed: NormalizedParse) -> CandidateIdentity:
    source = "\n".join(
        page.markdown for page in parsed.pages if page.success and page.markdown
    )
    email_match = EMAIL.search(source)
    phone_match = next(
        (
            match
            for raw_line in source.splitlines()[:30]
            if not re.search(r"\b\d{4}-(?:0[1-9]|1[0-2])\b", raw_line)
            if (match := PHONE.search(raw_line))
            if "+" in match.group(0) or len(re.sub(r"\D", "", match.group(0))) >= 9
        ),
        None,
    )
    location = next(
        (
            match.group("value").strip(" |,;-")
            for line in source.splitlines()
            if (match := LOCATION_LINE.match(MARKDOWN_PREFIX.sub("", line)))
        ),
        None,
    )

    display_name: str | None = None
    first_page = next(
        (page for page in parsed.pages if page.success and page.markdown),
        None,
    )
    if first_page is not None:
        for raw_line in first_page.markdown.splitlines()[:20]:
            line = MARKDOWN_PREFIX.sub("", raw_line).strip(" |,;")
            normalized = re.sub(r"\s+", " ", line).casefold().rstrip(":")
            words = line.split()
            if (
                not line
                or normalized in ALIAS_TO_SECTION
                or normalized in {"curriculum vitae", "resume", "cv"}
                or CONTACT_LINE.match(line)
                or PROTECTED_LINE.match(line)
                or EMAIL.search(line)
                or PHONE.search(line)
                or re.search(
                    r"https?://|www\.|linkedin\.com|github\.com", line, re.IGNORECASE
                )
                or ":" in line
                or not 1 <= len(words) <= 6
                or len(line) > 120
                or sum(character.isalpha() for character in line)
                < max(2, len(line) // 2)
            ):
                continue
            display_name = line.title() if line.isupper() else line
            break

    return CandidateIdentity(
        display_name=display_name,
        email=email_match.group(0).lower() if email_match else None,
        phone=re.sub(r"\s+", " ", phone_match.group(0)).strip()
        if phone_match
        else None,
        location=location[:240] if location else None,
    )


def _canonical_heading(line: str) -> tuple[str, str] | None:
    cleaned = re.sub(r"^\s*(?:#{1,6}\s*|[-*+]\s+)?", "", line).strip()
    cleaned = re.sub(r"^(?:\*\*|__)(.*?)(?:\*\*|__)$", r"\1", cleaned)
    cleaned = cleaned.rstrip(":").strip()
    normalized = re.sub(r"\s+", " ", cleaned.casefold())
    canonical = ALIAS_TO_SECTION.get(normalized)
    if canonical is None:
        return None
    is_markdown_heading = line.lstrip().startswith("#")
    is_short_heading = len(cleaned) <= 80 and len(cleaned.split()) <= 5
    return (canonical, cleaned) if is_markdown_heading or is_short_heading else None


def compound_section_heading_count(pages: list[ParsedPage]) -> int:
    count = 0
    for page in pages:
        if not page.success:
            continue
        for raw_line in page.markdown.splitlines():
            cleaned = MARKDOWN_PREFIX.sub("", raw_line).strip(" *#:_-")
            if len(cleaned) > 100:
                continue
            heading_like = (
                "|" in raw_line
                or raw_line.lstrip().startswith("#")
                or cleaned.isupper()
                or (raw_line.strip().startswith("**") and raw_line.strip().endswith("**"))
            )
            if not heading_like:
                continue
            normalized = re.sub(r"\s+", " ", cleaned.casefold())
            matched = {
                section
                for alias, section in ALIAS_TO_SECTION.items()
                if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized)
            }
            if len(matched) > 1:
                count += 1
    return count


def detect_sections(pages: list[ParsedPage]) -> list[DetectedSection]:
    sections: list[DetectedSection] = []
    current_name = "other"
    current_heading: str | None = None
    current_start = pages[0].page_number if pages else 1
    current_end = current_start
    content: list[str] = []

    def flush() -> None:
        section_content = normalize_markdown("\n".join(content))
        if section_content:
            sections.append(
                DetectedSection(
                    name=current_name,
                    heading=current_heading,
                    start_page=current_start,
                    end_page=current_end,
                    content=section_content,
                )
            )

    for page in pages:
        if not page.success:
            continue
        for line in page.markdown.splitlines():
            heading = _canonical_heading(line)
            if heading is not None:
                flush()
                content.clear()
                current_name, current_heading = heading
                current_start = page.page_number
                current_end = page.page_number
                continue
            content.append(
                f"<!-- page:{page.page_number} -->"
                if current_end != page.page_number
                else line
            )
            if current_end != page.page_number:
                content.append(line)
            current_end = page.page_number
    flush()
    return sections


def sanitized_extraction_text(sections: list[DetectedSection], max_chars: int) -> str:
    output: list[str] = []
    for section in sections:
        if section.name == "personal_information":
            continue
        safe_lines: list[str] = []
        for line in section.content.splitlines():
            if PROTECTED_LINE.search(line) or CONTACT_LINE.search(line):
                continue
            line = EMAIL.sub("[redacted-email]", line)
            line = _redact_phone_numbers(line)
            safe_lines.append(line)
        safe_content = normalize_markdown("\n".join(safe_lines))
        if safe_content:
            output.append(
                f"## {section.name}\n<!-- page:{section.start_page} -->\n{safe_content}"
            )
    return "\n\n".join(output)[:max_chars]
