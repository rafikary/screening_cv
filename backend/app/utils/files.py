import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from fastapi import UploadFile

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_DECLARED_MIME_TYPES = {
    ".pdf": {PDF_MIME, "application/octet-stream", "application/x-pdf"},
    ".docx": {DOCX_MIME, "application/octet-stream", "application/zip"},
}


class InvalidUpload(ValueError):
    pass


class UploadTooLarge(InvalidUpload):
    pass


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    file_name: str
    mime_type: str
    file_size: int
    file_hash: str
    content: bytes


def safe_file_name(value: str, *, max_length: int = 180) -> str:
    normalized_path = value.replace("\\", "/")
    base_name = PurePosixPath(normalized_path).name.strip()
    base_name = re.sub(r"[\x00-\x1f\x7f]", "", base_name)
    base_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", base_name)
    base_name = re.sub(r"\s+", " ", base_name).strip(" .")
    if not base_name or base_name in {".", ".."}:
        raise InvalidUpload("A valid file name is required")

    suffix = PurePosixPath(base_name).suffix.lower()
    stem = PurePosixPath(base_name).stem[: max_length - len(suffix)].rstrip(" .")
    safe_name = f"{stem}{suffix}"
    if not stem or len(safe_name) > max_length:
        raise InvalidUpload("The file name is invalid")
    return safe_name


def _validate_docx(content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise InvalidUpload("The DOCX structure is invalid")
            if any(entry.flag_bits & 0x1 for entry in entries):
                raise InvalidUpload("Encrypted DOCX files are not supported")
            uncompressed_size = sum(entry.file_size for entry in entries)
            if uncompressed_size > 100 * 1024 * 1024:
                raise InvalidUpload("The DOCX expanded size is too large")
    except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise InvalidUpload("The DOCX structure is invalid") from exc


def validate_cv_content(file_name: str, declared_mime_type: str | None, content: bytes) -> str:
    suffix = PurePosixPath(file_name).suffix.lower()
    if suffix not in ALLOWED_DECLARED_MIME_TYPES:
        raise InvalidUpload("Only PDF and DOCX candidate documents are supported")

    declared = (declared_mime_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if declared not in ALLOWED_DECLARED_MIME_TYPES[suffix]:
        raise InvalidUpload("The declared MIME type does not match the file extension")

    if suffix == ".pdf":
        if not content.lstrip()[:5] == b"%PDF-":
            raise InvalidUpload("The file content is not a valid PDF")
        return PDF_MIME

    if not content.startswith(b"PK"):
        raise InvalidUpload("The file content is not a valid DOCX")
    _validate_docx(content)
    return DOCX_MIME


async def read_validated_upload(
    upload: UploadFile,
    *,
    max_bytes: int,
    chunk_bytes: int,
) -> ValidatedUpload:
    file_name = safe_file_name(upload.filename or "")
    hasher = hashlib.sha256()
    chunks: list[bytes] = []
    total = 0

    while True:
        chunk = await upload.read(chunk_bytes)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise UploadTooLarge("Candidate document exceeds the configured size limit")
        hasher.update(chunk)
        chunks.append(chunk)

    if total == 0:
        raise InvalidUpload("Candidate document is empty")

    content = b"".join(chunks)
    mime_type = validate_cv_content(file_name, upload.content_type, content)
    return ValidatedUpload(
        file_name=file_name,
        mime_type=mime_type,
        file_size=total,
        file_hash=hasher.hexdigest(),
        content=content,
    )
