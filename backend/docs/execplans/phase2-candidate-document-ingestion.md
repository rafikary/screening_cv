# Phase 2 Candidate and Document Ingestion

This ExecPlan is a living implementation record for Phase 2. It follows
`PHASES.md`, `ARCHITECTURE.md`, `API.md`, and `AGENTS.md`.

## Goal

Deliver organization-scoped candidate CRUD and a durable CV ingestion path for
PDF and DOCX files. Original files must be stored only in the private Supabase
Storage bucket, while PostgreSQL remains the source of truth for candidate,
document, processing status, retry, and audit records.

Phase 2 stops at ingestion. LlamaParse, CandidateProfile extraction, chunking,
embeddings, and indexing remain Phase 3 and Phase 4 work.

## Design decisions

- Candidate deletion is soft deletion. Document deletion removes the private
  object and retains auditable metadata with a deleted status.
- Candidate list responses minimize sensitive fields. Email and phone are only
  returned by the organization-scoped detail endpoint.
- PDF and DOCX validation checks extension, declared content type, file size,
  and content signature. Upload reads are bounded and hashed incrementally.
- Duplicate detection is scoped to organization plus candidate plus SHA-256.
  An existing live document is returned idempotently instead of uploading or
  queueing a duplicate.
- Document versions are serialized by locking the candidate row. Version and
  checksum uniqueness are also enforced by PostgreSQL.
- Upload uses a two-stage state transition: persist `uploading`, upload to
  Storage, then persist `queued` plus a processing job. Storage objects are
  deleted as compensation when final database persistence fails.
- A durable PostgreSQL queue is used instead of FastAPI `BackgroundTasks`.
  Jobs use generations, attempts, availability timestamps, leases, and
  `FOR UPDATE SKIP LOCKED`; Phase 3 can attach the parser worker without
  changing the API or canonical status records.
- Queue and document transitions are append-only through job history and audit
  records. Failure messages are controlled codes and never raw provider errors.
- New public-schema tables have RLS enabled with no public policies. The trusted
  backend connection and server-only Storage key remain the only Phase 2 access
  path.

## Data and API contract

Add `candidates`, `candidate_documents`, and `document_processing_jobs` with
foreign keys, check constraints, indexes, partial unique indexes, and an
Alembic migration.

Implement:

- `POST/GET /api/v1/candidates`
- `GET/PATCH/DELETE /api/v1/candidates/{candidate_id}`
- `POST /api/v1/candidates/{candidate_id}/documents`
- `GET /api/v1/documents/{document_id}`
- `GET /api/v1/documents/{document_id}/status`
- `POST /api/v1/documents/{document_id}/reprocess`
- `DELETE /api/v1/documents/{document_id}`

All endpoints require `X-Organization-Id`. `X-User-Id` remains an optional audit
actor until the authentication phase is implemented. Storage paths, hashes,
credentials, and signed URLs are not returned.

## Verification

- Unit tests cover content-signature validation, bounded reads, filename
  normalization, weight-independent hashing, status transitions, retry rules,
  and queue SQL semantics.
- Contract tests cover all routes, organization headers, schemas, dynamic
  create/deduplicate statuses, and private response fields.
- Migration upgrade and downgrade SQL must include all tables, constraints,
  indexes, RLS statements, and clean reverse ordering.
- Run mapper configuration, compile checks, the complete pytest suite, and
  `git diff --check`.
- Supabase database and Storage calls are reported as externally unverified if
  network access is unavailable; local tests use deterministic fakes and never
  expose credentials.

## Progress

- [x] Read Phase 2 instructions and current Phase 0/1 implementation.
- [x] Verify current Supabase Storage and SQLAlchemy guidance.
- [x] Add models and migration.
- [x] Implement candidate and document modules.
- [x] Implement durable processing queue contract.
- [x] Add tests and documentation.
- [x] Complete local verification and external-integration report.
