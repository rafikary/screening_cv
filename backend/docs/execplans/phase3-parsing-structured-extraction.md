# Phase 3 Parsing and Structured Extraction

This ExecPlan is the implementation record for Phase 3. It follows
`PHASES.md`, `ARCHITECTURE.md`, `FLOWS.md`, `OUTPUT_EXAMPLE.md`, and
`AGENTS.md` and builds on the durable document queue delivered in Phase 2.

## Goal

Turn each organization-scoped candidate document into a normalized,
page-aware parse and a schema-validated candidate profile. Processing must be
asynchronous, retry-safe, auditable, and explicit about low-quality results.
Phase 3 stops before chunking, embeddings, and indexing.

## Design decisions

- `app/modules/parsing` owns provider adapters, normalization, section
  detection, extraction, quality assessment, persistence orchestration, and
  the worker entrypoint. Provider SDK details do not leak into routers or the
  document queue.
- LlamaParse is accessed through the official asynchronous Llama Cloud SDK.
  Original files are downloaded server-side from private Supabase Storage and
  uploaded as bytes; signed URLs and service credentials are never persisted.
- Normalized Markdown, page metadata, detected sections, and profile records
  are persisted in PostgreSQL. The full provider response is not retained.
  A normalized parse artifact is stored in the private processing bucket
  and its path remains backend-only.
- Parsed documents and profiles are immutable by document processing
  generation. Reprocessing writes a new generation and never overwrites
  historical results.
- OpenAI structured output extracts only the approved `CandidateProfile`
  schema. Pydantic validates every result. Prompts forbid unsupported facts
  and protected traits and require source page and source text for each skill
  and experience.
- Experience duration is recomputed deterministically from explicit `YYYY-MM`
  ranges with overlapping months counted once. Ambiguous or missing dates do
  not contribute to the computed total.
- Parse quality is deterministic and versioned. It combines page coverage,
  usable text, broken-character ratio, section detection, evidence validity,
  and date clarity. A valid result below the configured threshold becomes
  `manual_review`; empty/invalid provider output and schema failures use the
  durable retry/failure path.
- Worker transitions are `downloading`, `parsing`, `normalizing`, and
  `extracting`, followed by Phase 4 `chunking` for valid output or the terminal
  `manual_review`/`failed` states. Each claim
  checks the document generation before external calls. Database persistence
  and final job transition are committed atomically.
- Provider failures are mapped to stable safe codes. Rate limits, connection
  failures, timeouts, and server failures are retryable. Authentication,
  unsupported input, invalid configuration, and deterministic validation
  errors are non-retryable. Raw CV text and provider error bodies are not
  logged.

## Data and API contract

Add organization-scoped `parsed_documents`, `candidate_profiles`,
`candidate_experiences`, and `candidate_skills` tables with foreign keys,
generation uniqueness, evidence constraints, indexes, and RLS enabled. Extend
document processing jobs with a `manual_review` terminal state.

Expose read-only organization-scoped results:

- `GET /api/v1/documents/{document_id}/parse`
- `GET /api/v1/candidates/{candidate_id}/profile`

Both return the latest successful generation by default and may select a
specific generation. Parse responses expose normalized content and section/page
metadata but never Storage paths or provider job identifiers. Profile responses
include provenance versions and source evidence but no protected-trait fields.

Provide a worker command:

```text
python -m app.modules.parsing.worker --once
python -m app.modules.parsing.worker
```

The continuous mode recovers expired leases, claims one eligible job at a
time, sleeps when idle, and shuts down cleanly. Phase 4 now consumes the
persisted generation before the document is marked `ready`; retry resumes from
that immutable output without repeating parser or extraction provider calls.

## Verification

- Unit tests cover normalization, section aliases, date calculation, evidence
  validation, quality thresholds, provider error classification, and prompt
  privacy constraints.
- Service tests cover generation idempotency, organization isolation,
  successful persistence, manual review, retryable failure, non-retryable
  failure, stale generation cancellation, and no raw personal data in logs.
- Contract tests cover the new read APIs, response privacy, headers, and
  historical generation selection.
- Migration SQL is checked in both directions, including constraints, indexes,
  and RLS. Mapper configuration, compile checks, dependency checks, the full
  pytest suite, and `git diff --check` must pass.
- A configured live LlamaParse/Supabase/OpenAI smoke test is reported separately
  from deterministic local tests and is never claimed when credentials or
  network access are unavailable.

## Progress

- [x] Read Phase 3 instructions and inspect the Phase 2 queue/storage boundary.
- [x] Verify current Llama Cloud, OpenAI structured-output, and Supabase guidance.
- [x] Add configuration, models, and migration.
- [x] Implement provider adapters and deterministic parsing logic.
- [x] Implement durable worker orchestration and persistence.
- [x] Add result APIs, tests, and documentation.
- [x] Complete local verification and external-integration report.

## Verification record

- Complete suite: 54 tests passed.
- Type checking: 46 application source files passed mypy.
- Lint: backend-wide essential Ruff rules and strict Phase 3 Ruff checks passed.
- SQLAlchemy: 14 tables mapped successfully.
- Alembic: offline upgrade and downgrade passed with all four Phase 3 tables,
  the `manual_review` job constraint, indexes, and RLS statements.
- Dependencies: lockfile resolves 55 packages and all 53 installed packages
  are compatible.
- OpenAPI: both Phase 3 routes require organization scope and expose no
  artifact paths, provider job IDs, or protected-trait fields.
- External status: local configuration has no Llama Cloud API key, so a live
  LlamaParse smoke test was not possible. Read-only PostgreSQL and Supabase
  Storage health checks returned `error`; no remote migration or data mutation
  was attempted. OpenAI behavior is covered deterministically through the
  structured-output adapter contract, not claimed as a live call.
