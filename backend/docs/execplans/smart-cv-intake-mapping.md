# Smart CV Intake and Job Mapping

This ExecPlan simplifies candidate intake to a single CV upload and uses the
existing asynchronous parsing, indexing, and screening pipelines to recommend
the most suitable published vacancy. It does not turn an AI recommendation
into an HR decision.

## Goal

Allow HR to upload a PDF or DOCX without manually entering candidate identity
or selecting a target vacancy. After processing, the system extracts safe
contact fields from the CV, updates the candidate record, screens the current
document against every valid published vacancy, and exposes the best match
with transparent score, confidence, and progress.

## Design decisions

- Keep the existing two-step candidate and document persistence internally.
  The frontend creates a temporary candidate label and immediately uploads the
  selected CV; no identity field is shown to HR.
- Extract name, email, phone, and explicitly labelled location locally from
  normalized parser output. Protected characteristics remain excluded and
  contact data is not sent to the profile-extraction model.
- Preserve manually curated candidate values. Automatic extraction fills empty
  contact fields and replaces only the known temporary display name.
- Add an idempotent smart-mapping endpoint in the screening module. It creates
  at most one compatible run per candidate document, published requirement
  version, and scoring version.
- Compare only organization-scoped vacancies whose status and active
  requirement version are both published and contain criteria.
- Select the best match only from terminal runs with a score. Score is the
  primary ordering signal and confidence is the tie breaker.
- Keep every AI result separate from append-only HR decisions. Smart mapping
  is navigation and decision support, never automatic rejection or hiring.
- Reuse existing document and screening workers. No schema migration is
  required.

## Public API

- `POST /api/v1/candidates/intake`
- `POST /api/v1/candidates/{candidate_id}/smart-match`

The intake endpoint accepts a multipart `file` and returns the temporary
candidate plus queued document. The smart-match endpoint requires a ready candidate document. It returns all current
mapping runs, aggregate progress, and the best completed match when available.
Repeated calls return existing compatible runs and enqueue only missing work.

## Frontend flow

1. HR opens Upload CV.
2. HR selects one PDF or DOCX and submits.
3. The frontend creates the temporary candidate and uploads the file.
4. Document polling shows parsing, extraction, indexing, and screening state.
5. When the document is ready, smart mapping starts across all published jobs.
6. The best completed position is selected automatically and its explainable
   screening result is shown.

## Verification

- Unit tests cover identity extraction, non-overwrite behavior, organization
  scoping, valid-vacancy filtering, run deduplication, and best-match ordering.
- Existing candidate ingestion and screening tests remain green.
- OpenAPI includes the smart-mapping endpoint.
- Frontend production build and `git diff --check` pass.

## Progress

- [x] Audit the current candidate, parsing, indexing, screening, and frontend
  flow.
- [x] Define the upload-only and smart-mapping contracts.
- [x] Implement local identity extraction and candidate enrichment.
- [x] Implement idempotent smart mapping and tests.
- [x] Simplify the frontend intake and mapping UI.
- [x] Complete backend and frontend verification: targeted Ruff checks, mypy
  across 83 source files, 128 backend tests, frontend production build, and
  `git diff --check`.
