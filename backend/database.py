import os
import json
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional

DATA_DIR = os.path.join(os.path.dirname(__file__), 'data')
JOBS_FILE = os.path.join(DATA_DIR, 'jobs.json')
CANDIDATES_FILE = os.path.join(DATA_DIR, 'candidates.json')

def init_db():
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(JOBS_FILE):
        with open(JOBS_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f, indent=2)
    if not os.path.exists(CANDIDATES_FILE):
        with open(CANDIDATES_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f, indent=2)

def _read_json(filepath: str) -> List[Dict[str, Any]]:
    init_db()
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"Error reading {filepath}: {e}")
        return []

def _write_json(filepath: str, data: List[Dict[str, Any]]) -> None:
    init_db()
    try:
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"Error writing {filepath}: {e}")

class Database:
    @staticmethod
    def get_jobs() -> List[Dict[str, Any]]:
        return _read_json(JOBS_FILE)

    @staticmethod
    def get_job(job_id: str) -> Optional[Dict[str, Any]]:
        jobs = Database.get_jobs()
        for j in jobs:
            if j.get('id') == job_id:
                return j
        return None

    @staticmethod
    def create_job(job_data: Dict[str, Any]) -> Dict[str, Any]:
        jobs = Database.get_jobs()
        new_job = {
            "id": str(uuid.uuid4())[:8],
            "title": job_data.get("title", ""),
            "department": job_data.get("department", ""),
            "description": job_data.get("description", ""),
            "requirements": {
                "skills": job_data.get("requirements", {}).get("skills", []),
                "experienceYears": int(job_data.get("requirements", {}).get("experienceYears", 1)),
                "education": job_data.get("requirements", {}).get("education", "")
            },
            "createdAt": datetime.now().isoformat()
        }
        jobs.append(new_job)
        _write_json(JOBS_FILE, jobs)
        return new_job

    @staticmethod
    def delete_job(job_id: str) -> bool:
        jobs = Database.get_jobs()
        filtered = [j for j in jobs if j.get('id') != job_id]
        if len(jobs) == len(filtered):
            return False
        _write_json(JOBS_FILE, filtered)
        
        # Cascade delete candidates
        candidates = Database.get_candidates()
        filtered_candidates = [c for c in candidates if c.get('jobId') != job_id]
        _write_json(CANDIDATES_FILE, filtered_candidates)
        return True

    @staticmethod
    def get_candidates(job_id: Optional[str] = None) -> List[Dict[str, Any]]:
        candidates = _read_json(CANDIDATES_FILE)
        if job_id:
            return [c for c in candidates if c.get('jobId') == job_id]
        return candidates

    @staticmethod
    def get_candidate(candidate_id: str) -> Optional[Dict[str, Any]]:
        candidates = Database.get_candidates()
        for c in candidates:
            if c.get('id') == candidate_id:
                return c
        return None

    @staticmethod
    def create_candidate(candidate_data: Dict[str, Any]) -> Dict[str, Any]:
        candidates = Database.get_candidates()
        new_candidate = {
            "id": str(uuid.uuid4())[:8],
            "jobId": candidate_data.get("jobId"),
            "fileName": candidate_data.get("fileName", "resume.pdf"),
            "name": candidate_data.get("name", "Unknown"),
            "email": candidate_data.get("email", "Unknown"),
            "phone": candidate_data.get("phone", "Unknown"),
            "overallScore": int(candidate_data.get("overallScore", 0)),
            "scores": {
                "technical": int(candidate_data.get("scores", {}).get("technical", 0)),
                "experience": int(candidate_data.get("scores", {}).get("experience", 0)),
                "education": int(candidate_data.get("scores", {}).get("education", 0))
            },
            "fitStatus": candidate_data.get("fitStatus", "Unsuitable"),
            "experienceYears": int(candidate_data.get("experienceYears", 0)),
            "skillsMatched": candidate_data.get("skillsMatched", []),
            "skillsMissing": candidate_data.get("skillsMissing", []),
            "strengths": candidate_data.get("strengths", []),
            "redFlags": candidate_data.get("redFlags", []),
            "justification": candidate_data.get("justification", ""),
            "timeline": candidate_data.get("timeline", []),
            "education": candidate_data.get("education", []),
            "interviewQuestions": candidate_data.get("interviewQuestions", []),
            "createdAt": datetime.now().isoformat()
        }
        candidates.append(new_candidate)
        _write_json(CANDIDATES_FILE, candidates)
        return new_candidate

    @staticmethod
    def delete_candidate(candidate_id: str) -> bool:
        candidates = Database.get_candidates()
        filtered = [c for c in candidates if c.get('id') != candidate_id]
        if len(candidates) == len(filtered):
            return False
        _write_json(CANDIDATES_FILE, filtered)
        return True
