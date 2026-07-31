import json
import logging
import os
import re
from contextlib import asynccontextmanager
from tempfile import SpooledTemporaryFile
from typing import Any, Literal

import openai
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pypdf import PdfReader

from app.core.database import dispose_database_engine
from app.core.logging import RequestLoggingMiddleware, configure_logging
from app.core.openai import (
    OpenAIStructuredOutputError,
    create_openai_client,
    parse_structured_output,
)
from app.core.settings import get_settings
from app.modules.candidates.router import router as candidates_router
from app.modules.documents.router import candidate_documents_router, documents_router
from app.modules.feedback.router import router as feedback_router
from app.modules.health.router import router as health_router
from app.modules.parsing.router import candidates_router as candidate_profiles_router
from app.modules.parsing.router import documents_router as document_parsing_router
from app.modules.retrieval.router import router as retrieval_router
from app.modules.reviews.router import router as reviews_router
from app.modules.screening.router import router as screening_router
from app.modules.vacancies.router import router as vacancies_router
from database import Database, init_db

load_dotenv()
init_db()
settings = get_settings()
logger = logging.getLogger("cv_screening.legacy_api")


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging(settings.log_level)
    yield
    await dispose_database_engine()


app = FastAPI(
    title=settings.app_name,
    description="Backend API for job management and AI-assisted CV screening.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestLoggingMiddleware)
app.include_router(health_router)
app.include_router(vacancies_router)
app.include_router(candidates_router)
app.include_router(candidate_documents_router)
app.include_router(documents_router)
app.include_router(document_parsing_router)
app.include_router(candidate_profiles_router)
app.include_router(retrieval_router)
app.include_router(screening_router)
app.include_router(reviews_router)
app.include_router(feedback_router)


class JobRequirements(BaseModel):
    skills: list[str] = Field(default_factory=list)
    experienceYears: int = 1
    education: str = ""


class JobCreate(BaseModel):
    title: str = ""
    department: str = ""
    description: str
    requirements: JobRequirements = Field(default_factory=JobRequirements)
    useAI: bool = False


class GeneratedJob(BaseModel):
    title: str
    department: str
    description: str
    requirements: JobRequirements


class CandidateScores(BaseModel):
    technical: float = Field(ge=0, le=100)
    experience: float = Field(ge=0, le=100)
    education: float = Field(ge=0, le=100)


class CandidateTimelineItem(BaseModel):
    period: str
    role: str
    company: str
    description: str


class CandidateEducationItem(BaseModel):
    degree: str
    institution: str
    year: str


class GeneratedCandidate(BaseModel):
    name: str
    email: str
    phone: str
    overallScore: float = Field(ge=0, le=100)
    scores: CandidateScores
    fitStatus: Literal["Excellent", "Potential", "Unsuitable"]
    experienceYears: int = Field(ge=0)
    skillsMatched: list[str]
    skillsMissing: list[str]
    strengths: list[str]
    redFlags: list[str]
    justification: str
    timeline: list[CandidateTimelineItem]
    education: list[CandidateEducationItem]
    interviewQuestions: list[str]


def _clamp_score(value: float) -> int:
    return max(0, min(100, round(value)))


def _openai_configured() -> bool:
    return bool(settings.openai_api_key) and not settings.screening_disable_ai


async def _generate_structured[StructuredOutput: BaseModel](
    *,
    instructions: str,
    input_text: str,
    output_type: type[StructuredOutput],
) -> StructuredOutput | None:
    if not _openai_configured():
        return None
    client = create_openai_client(settings)
    try:
        return await parse_structured_output(
            client,
            settings,
            model=settings.openai_model,
            instructions=instructions,
            input_text=input_text,
            output_type=output_type,
            max_output_tokens=settings.openai_max_output_tokens,
            code_prefix="legacy_generation",
        )
    except (OpenAIStructuredOutputError, openai.APIError, ValueError, TypeError) as exc:
        logger.warning(
            "legacy_openai_generation_failed",
            extra={"component": "legacy_api", "error_type": type(exc).__name__},
        )
        return None
    finally:
        await client.close()


def _split_skills(value: str) -> list[str]:
    parts = re.split(r"[,;\n]| dan | and |\|", value, flags=re.IGNORECASE)
    skills = []
    for part in parts:
        skill = part.strip(" -:\t")
        if 2 <= len(skill) <= 60 and skill.lower() not in {"skills", "requirements"}:
            skills.append(skill)
    return list(dict.fromkeys(skills))


def _fallback_job_from_description(description: str) -> dict[str, Any]:
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    first_line = lines[0] if lines else "Untitled Position"
    title = re.sub(
        r"^(job title|posisi|role)\s*:\s*", "", first_line, flags=re.IGNORECASE
    )

    department = "General"
    for line in lines:
        dept_match = re.search(
            r"(department|departemen|divisi)\s*:\s*(.+)", line, re.IGNORECASE
        )
        if dept_match:
            department = dept_match.group(2).strip()
            break
    if department == "General" and re.search(
        r"developer|engineer|api|database|frontend|backend|ai|machine learning",
        description,
        re.IGNORECASE,
    ):
        department = "Technology"

    experience_match = re.search(
        r"(\d+)\s*(?:\+)?\s*(?:years?|tahun)", description, re.IGNORECASE
    )
    skills = []
    known_skills = [
        "Python",
        "FastAPI",
        "Flask",
        "Laravel",
        "PHP",
        "Express.js",
        "Node.js",
        "Vue.js",
        "React",
        "JavaScript",
        "TypeScript",
        "HTML5",
        "CSS3",
        "PostgreSQL",
        "MySQL",
        "REST API",
        "Git",
        "Machine Learning",
        "Generative AI",
        "LangChain",
        "LangGraph",
        "RAG",
        "Dify",
    ]
    for skill in known_skills:
        if re.search(rf"\b{re.escape(skill)}\b", description, re.IGNORECASE):
            skills.append(skill)

    if not skills:
        skills = _split_skills(description)[:10]

    education = ""
    education_match = re.search(
        r"(bachelor|sarjana|s1|diploma|degree|computer science|informatika)[^\n.]*",
        description,
        re.IGNORECASE,
    )
    if education_match:
        education = education_match.group(0).strip()

    return {
        "title": title[:120] or "Untitled Position",
        "department": department[:80],
        "description": description,
        "requirements": {
            "skills": skills[:14],
            "experienceYears": int(experience_match.group(1))
            if experience_match
            else 1,
            "education": education or "Not specified",
        },
    }


async def _build_ai_job(description: str) -> dict[str, Any]:
    generated = await _generate_structured(
        instructions=(
            "Extract a concise job record from the supplied description. "
            "Use only supported facts and leave education empty when unspecified."
        ),
        input_text=description,
        output_type=GeneratedJob,
    )
    if generated:
        payload = generated.model_dump()
        payload["description"] = payload.get("description") or description
        return payload
    return _fallback_job_from_description(description)


async def _extract_pdf_text(file: UploadFile) -> str:
    content = await file.read()
    await file.seek(0)
    if not content:
        return ""

    try:
        with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as tmp:
            tmp.write(content)
            tmp.seek(0)
            reader = PdfReader(tmp)
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n".join(pages).strip()
    except Exception as exc:
        print(f"PDF extraction failed for {file.filename}: {exc}")
        return ""


def _extract_candidate_name(file_name: str, text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines[:8]:
        if 2 <= len(line) <= 80 and not re.search(
            r"resume|curriculum|vitae|cv\b|email|phone", line, re.IGNORECASE
        ):
            return line

    base_name = os.path.splitext(file_name)[0]
    readable = re.sub(r"[_-]+", " ", base_name).strip()
    return readable.title() if readable else "Unknown"


def _extract_email(text: str) -> str:
    match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    return match.group(0) if match else "Unknown"


def _extract_phone(text: str) -> str:
    match = re.search(r"(?:\+?\d[\d\s().-]{7,}\d)", text)
    return match.group(0).strip() if match else "Unknown"


def _extract_experience_years(text: str) -> int:
    matches = re.findall(
        r"(\d+)\s*(?:\+)?\s*(?:years?|yrs?|tahun)", text, re.IGNORECASE
    )
    if not matches:
        return 0
    return max(int(value) for value in matches)


def _fallback_candidate(
    job: dict[str, Any], file_name: str, text: str
) -> dict[str, Any]:
    requirements = job.get("requirements") or {}
    required_skills = requirements.get("skills") or []
    text_lower = text.lower()

    matched = [
        skill
        for skill in required_skills
        if skill and re.search(rf"\b{re.escape(skill.lower())}\b", text_lower)
    ]
    missing = [skill for skill in required_skills if skill not in matched]

    required_exp = int(requirements.get("experienceYears") or 0)
    candidate_exp = _extract_experience_years(text)

    technical = _clamp_score((len(matched) / max(len(required_skills), 1)) * 100)
    experience = (
        100 if required_exp <= 0 else _clamp_score((candidate_exp / required_exp) * 100)
    )
    education_text = str(requirements.get("education") or "").lower()
    education = 70
    if education_text and education_text != "not specified":
        education = (
            100
            if any(
                token in text_lower
                for token in ["bachelor", "sarjana", "s1", "degree", "diploma"]
            )
            else 45
        )

    overall = _clamp_score((technical * 0.5) + (experience * 0.3) + (education * 0.2))
    if overall >= 80:
        fit_status = "Excellent"
    elif overall >= 60:
        fit_status = "Potential"
    else:
        fit_status = "Unsuitable"

    strengths = []
    if matched:
        strengths.append(f"Matched required skills: {', '.join(matched[:5])}.")
    if candidate_exp >= required_exp > 0:
        strengths.append(f"Experience meets the target of {required_exp} years.")

    red_flags = []
    if missing:
        red_flags.append(f"Missing required skills: {', '.join(missing[:5])}.")
    if required_exp > 0 and candidate_exp < required_exp:
        red_flags.append(
            f"Detected experience is below the target of {required_exp} years."
        )

    return {
        "jobId": job["id"],
        "fileName": file_name,
        "name": _extract_candidate_name(file_name, text),
        "email": _extract_email(text),
        "phone": _extract_phone(text),
        "overallScore": overall,
        "scores": {
            "technical": technical,
            "experience": experience,
            "education": education,
        },
        "fitStatus": fit_status,
        "experienceYears": candidate_exp,
        "skillsMatched": matched,
        "skillsMissing": missing,
        "strengths": strengths,
        "redFlags": red_flags,
        "justification": (
            f"Candidate scored {overall}% against {job.get('title', 'this role')} "
            f"based on skill match, detected experience, and education signals."
        ),
        "timeline": [],
        "education": [],
        "interviewQuestions": [
            f"Can you describe your strongest experience related to {job.get('title', 'this role')}?",
            "Which projects best demonstrate the matched skills in your resume?",
            "How would you close the gaps identified for this position?",
        ],
    }


async def _build_ai_candidate(
    job: dict[str, Any],
    file_name: str,
    text: str,
) -> dict[str, Any]:
    generated = await _generate_structured(
        instructions=(
            "Screen the candidate against the supplied job using only CV evidence. "
            "Do not infer protected traits or unsupported experience. Scores must be from 0 to 100."
        ),
        input_text=(
            f"Job:\n{json.dumps(job, ensure_ascii=False)}\n\n"
            f"CV filename: {file_name}\nCV text:\n{text[:14_000]}"
        ),
        output_type=GeneratedCandidate,
    )
    if not generated:
        return _fallback_candidate(job, file_name, text)

    fallback = _fallback_candidate(job, file_name, text)
    fallback.update(generated.model_dump())
    fallback["jobId"] = job["id"]
    fallback["fileName"] = file_name
    fallback["overallScore"] = _clamp_score(fallback.get("overallScore", 0))
    scores = fallback.get("scores") or {}
    fallback["scores"] = {
        "technical": _clamp_score(scores.get("technical", 0)),
        "experience": _clamp_score(scores.get("experience", 0)),
        "education": _clamp_score(scores.get("education", 0)),
    }
    if fallback.get("fitStatus") not in {"Excellent", "Potential", "Unsuitable"}:
        fallback["fitStatus"] = _fallback_candidate(job, file_name, text)["fitStatus"]
    return fallback


async def _screen_file_for_job(file: UploadFile, job: dict[str, Any]) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    text = await _extract_pdf_text(file)
    if not text:
        text = os.path.splitext(file.filename)[0].replace("_", " ").replace("-", " ")

    candidate_data = await _build_ai_candidate(job, file.filename, text)
    return Database.create_candidate(candidate_data)


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "CV Screening API is running"}


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "jobs": len(Database.get_jobs()),
        "candidates": len(Database.get_candidates()),
        "openaiConfigured": _openai_configured(),
    }


@app.get("/api/jobs")
def list_jobs() -> list[dict[str, Any]]:
    return Database.get_jobs()


@app.post("/api/jobs")
async def create_job(payload: JobCreate) -> dict[str, Any]:
    if payload.useAI:
        job_data = await _build_ai_job(payload.description)
    else:
        if not payload.title.strip() or not payload.department.strip():
            raise HTTPException(
                status_code=400, detail="title and department are required"
            )
        job_data = payload.model_dump(exclude={"useAI"})

    return Database.create_job(job_data)


@app.delete("/api/jobs")
def delete_job(id: str = Query(...)) -> dict[str, Any]:
    deleted = Database.delete_job(id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"deleted": True, "id": id}


@app.get("/api/candidates")
def list_candidates(jobId: str | None = None) -> list[dict[str, Any]]:
    return Database.get_candidates(jobId)


@app.delete("/api/candidates")
def delete_candidate(id: str = Query(...)) -> dict[str, Any]:
    deleted = Database.delete_candidate(id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return {"deleted": True, "id": id}


@app.post("/api/screen")
async def screen_for_job(
    jobId: str = Form(...),
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    job = Database.get_job(jobId)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    candidates = []
    errors = []
    for file in files:
        try:
            candidates.append(await _screen_file_for_job(file, job))
        except Exception as exc:
            errors.append({"fileName": file.filename, "error": str(exc)})

    return {"candidates": candidates, "errors": errors}


@app.post("/api/screen-global")
async def screen_global(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    jobs = Database.get_jobs()
    if not jobs:
        raise HTTPException(
            status_code=400, detail="Create at least one job before screening CVs."
        )

    candidates = []
    errors = []
    for file in files:
        try:
            if not file.filename or not file.filename.lower().endswith(".pdf"):
                raise ValueError("Only PDF files are supported.")

            text = await _extract_pdf_text(file)
            if not text:
                text = (
                    os.path.splitext(file.filename)[0]
                    .replace("_", " ")
                    .replace("-", " ")
                )

            scored = [_fallback_candidate(job, file.filename, text) for job in jobs]
            best_job = jobs[
                max(range(len(scored)), key=lambda index: scored[index]["overallScore"])
            ]
            candidate_data = await _build_ai_candidate(best_job, file.filename, text)
            candidates.append(Database.create_candidate(candidate_data))
        except Exception as exc:
            errors.append({"fileName": file.filename, "error": str(exc)})

    return {"candidates": candidates, "errors": errors}
