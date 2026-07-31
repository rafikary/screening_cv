# Phase 4 Chunking, Embeddings, and Indexing

This ExecPlan is the implementation record for Phase 4. It follows
`PHASES.md`, `ARCHITECTURE.md`, `FLOWS.md`, `PLANS.md`, `TECH_STACKS.md`, and
`AGENTS.md`, and extends the durable document worker delivered in Phases 2-3.

## Goal

Turn every schema-valid, non-manual-review candidate profile into versioned,
evidence-oriented chunks, generate embeddings through a replaceable provider,
and index them in Chroma without exposing or mixing candidate data. PostgreSQL
remains canonical and a completed document becomes `ready` only after the
selected index has been validated and activated.

## Design decisions

- `app/modules/chunking` owns deterministic section-aware chunk construction.
  Structured experience and skill evidence stays together; the remaining
  normalized CV sections become semantic section chunks. Personal-information
  sections are excluded. Chonkie is invoked only when a section exceeds the
  configured character threshold, and its output is normalized into an
  internal typed contract.
- `app/modules/embeddings` defines the async provider interface and owns batch
  validation, retry classification, vector normalization, and the OpenRouter
  adapter. The initial model is `nvidia/nemotron-3-embed-1b:free`; all provider,
  model, dimension, and latency metadata is persisted without logging CV text.
- `app/modules/indexing` owns the Chroma boundary and orchestration. The Chroma
  client is wrapped behind an async interface and synchronous SDK calls run off
  the event loop. Collection names are versioned and configured for cosine
  distance. Every upsert carries organization, candidate, document, document
  version, generation, chunk type, section, page, chunking version, embedding
  model, and index version metadata.
- `document_indexes` represents an immutable index attempt/version and its
  lifecycle. `document_chunks` contains canonical chunk text and metadata but
  never vector values. A partial unique index permits only one active index per
  document. The previous active index is marked `superseded` only after every
  expected Chroma ID is validated, which preserves rollback safety.
- Chunk content hashes and vector IDs are deterministic. Repeated processing
  resumes the same building index, skips persisted chunks, checks Chroma for
  already-upserted vector IDs before calling the embedding provider, and uses
  idempotent Chroma upserts for crash recovery across the database/vector-store
  transaction boundary.
- The existing durable document job remains the pipeline coordinator. Phase 3
  persistence no longer completes a successful job immediately; it advances to
  chunking. A retry detects an existing parse/profile for the same generation
  and resumes Phase 4 without repeating LlamaParse or OpenAI calls. Manual-review
  profiles remain terminal and are never indexed automatically.
- Re-indexing is an explicit maintenance command that creates a new index
  version from an immutable persisted parse/profile generation. It supports a
  dry run, optional version/provider/model overrides, safe activation, and the
  same retry-safe orchestration as normal processing. Phase 4 does not implement
  search, query generation, result merging, or reranking.
- Document deletion removes Chroma vectors before deleting canonical chunk/index
  records. If vector deletion fails, deletion remains failed and retryable so no
  retrievable personal evidence is silently orphaned.

## Data and operational contract

Add organization-scoped `document_indexes` and `document_chunks` tables with
generation/version uniqueness, status and dimension constraints, lookup
indexes, partial active uniqueness, foreign keys, and RLS enabled. Extend
processing stage validation to include `chunking`, `embedding`, and `indexing`.

Configuration covers chunking thresholds and versions, OpenRouter endpoint,
credentials, model, batching/retries/timeouts, Chroma Cloud tenant/database/key,
collection, and index worker behavior. Secrets remain backend-only.

Provide maintenance commands:

```text
python -m app.modules.indexing.reindex --document-id ID --organization-id ID --dry-run
python -m app.modules.indexing.reindex --document-id ID --organization-id ID
```

The normal worker remains:

```text
python -m app.modules.parsing.worker --once
python -m app.modules.parsing.worker
```

## Verification

- Unit tests cover section-aware chunk shape, stable ordering/hashes, protected
  section exclusion, oversized-section Chonkie use, OpenRouter batch ordering,
  dimension/finite-vector validation, error classification, and vector
  normalization.
- Adapter tests cover Chroma Cloud configuration, complete isolation metadata,
  idempotent upsert, existing-ID checks, validation, and delete behavior without
  requiring live credentials.
- Service tests cover first indexing, resume after partial Chroma success,
  generation isolation, activation/supersession, manual-review exclusion,
  retryable and terminal failures, re-indexing, and deletion cleanup.
- Migration upgrade/downgrade SQL, SQLAlchemy mappers, OpenAPI privacy, compile,
  lint, mypy, dependency consistency, and the complete pytest suite must pass.
- Live OpenRouter and Chroma Cloud smoke tests are reported separately and are
  never claimed when credentials or network access are unavailable. Retrieval
  quality benchmarking remains explicit evidence rather than an unverified
  accuracy claim.

## Progress

- [x] Read Phase 4 contracts and audit the Phase 3 persistence/worker boundary.
- [x] Verify current Chonkie, Chroma, and OpenRouter embedding APIs.
- [x] Add configuration, models, and migration.
- [x] Implement deterministic chunking and provider/vector-store adapters.
- [x] Integrate retry-safe indexing into the durable worker and deletion flow.
- [x] Add re-index command, tests, and documentation.
- [x] Complete local verification and external-integration report.

## Verification record

- Complete suite: 66 tests passed.
- Type checking: 56 application source files passed mypy.
- Lint: backend-wide essential Ruff rules and strict Phase 3/4 Ruff checks passed.
- SQLAlchemy: 16 tables mapped successfully, including `document_indexes` and
  `document_chunks`.
- Alembic: offline upgrade and Phase 4 downgrade passed with constraints,
  indexes, partial active uniqueness, foreign keys, and RLS statements.
- Dependencies: the lockfile resolves 114 packages and all 112 installed
  packages are compatible.
- OpenAPI: 24 paths remain available; collection names, vector IDs, provider
  credentials, and re-index controls are not exposed publicly.
- Commands: worker and re-index CLI help/argument contracts execute successfully.
- External status: no OpenRouter key or Chroma Cloud key/tenant/database is
  configured locally, so live embedding and Chroma smoke tests were not
  possible. Configured PostgreSQL and Supabase Storage health checks both
  returned `error`; no remote migration or data mutation was attempted.
- Evaluation status: deterministic Indonesian/English-safe chunk and adapter
  fixtures pass, but retrieval-quality benchmarking against the required
  sanitized HR-labelled dataset remains unavailable and no accuracy claim is
  made.
