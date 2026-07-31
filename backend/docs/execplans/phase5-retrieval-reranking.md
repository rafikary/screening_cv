# Phase 5 Retrieval and Reranking

This ExecPlan is the implementation record for Phase 5. It follows
`PHASES.md`, `ARCHITECTURE.md`, `FLOWS.md`, `MVP.md`, `SCOPES.md`, and
`AGENTS.md`, and consumes the active versioned index delivered in Phase 4.

## Goal

Retrieve criterion-specific evidence for one vacancy, candidate, and explicitly
selected candidate document. Dense and keyword results must be independently
scoped, merged without duplication, reranked reproducibly, and returned with
canonical PostgreSQL provenance. Missing evidence is explicit. Phase 5 does not
score criteria, recommend candidates, rank candidates, or persist screening
results; those remain Phase 6 responsibilities.

## Design decisions

- `app/modules/retrieval` owns deterministic criterion query generation,
  keyword retrieval, result fusion, reranking, orchestration, schemas, and its
  read-only API. Provider-specific vector behavior remains behind the existing
  embedding and Chroma interfaces.
- The API requires a selected `document_id`. The service only accepts a live
  candidate, a published active requirement version, a ready document belonging
  to that candidate, and a complete active index for the document's current
  processing generation.
- Every requirement gets a separate versioned query. Query embeddings are
  batched for efficiency while remaining distinct vectors. The persisted active
  index chooses the embedding provider and model so a re-indexed document is
  queried with compatible vectors.
- Chroma receives exact filters for organization, candidate, document,
  generation, and document index. Returned IDs, metadata, content hashes, and
  source text are checked against PostgreSQL `document_chunks`. Any cross-scope
  or corrupted hit fails closed and is never returned.
- Keyword retrieval uses a deterministic BM25-style scorer over the already
  scoped canonical chunks, with exact requirement-name phrase boosting. It is
  language-neutral and keeps technical tokens such as `C++`, `C#`, and
  `Node.js` intact.
- Dense and keyword rankings are deduplicated by canonical chunk ID and fused
  with reciprocal rank fusion. A versioned deterministic reranker combines
  normalized dense, keyword, fusion, and preferred-section signals. Thresholds
  map retained evidence to strength levels 1-3; an empty retained set becomes
  `not_found`.
- Responses expose source text, page range, strategy scores, evidence strength,
  and retrieval versions. They never expose collection names, vector IDs,
  content hashes, credentials, private paths, or raw provider errors. Logs only
  contain IDs, counts, versions, and latency.
- Phase 5 is read-only and adds no schema migration. Screening evidence
  persistence, criterion status, scoring, confidence, and recommendations are
  deferred to Phase 6.

## API contract

Add:

```text
POST /api/v1/vacancies/{vacancy_id}/candidates/{candidate_id}/evidence
```

The body requires `document_id`, accepts optional unique `requirement_ids`, and
accepts `top_k` within the configured public limit. The response identifies the
active requirement and document index versions and returns one result per
selected requirement with `found` or `not_found` status and ranked evidence.

Expected controlled failures are organization-safe `404` responses for missing
domain records, `409` for unpublished/not-ready/not-indexed state, `422` for
invalid requirement selection, and `503` for safe embedding/vector retrieval
failures.

## Verification

- Unit tests cover query templates, technical-token handling, exact phrase and
  BM25 ordering, fusion deduplication, deterministic reranking, strength
  thresholds, and explicit `not_found`.
- Chroma adapter tests cover batched queries, all mandatory metadata filters,
  cosine score conversion inputs, result parsing, and safe malformed-response
  failures.
- Service tests cover active-version selection, persisted-model use, document
  readiness, canonical hit validation, candidate/organization/document
  isolation, corruption fail-closed behavior, and private response fields.
- Contract tests cover route registration, required organization scope, typed
  request/response schemas, and controlled HTTP error mapping.
- Run complete pytest, mypy, Ruff, compile, OpenAPI, dependency, mapper, and
  `git diff --check` verification. Live OpenRouter, Chroma Cloud, and retrieval
  benchmark results are reported separately and never claimed without valid
  credentials and the sanitized HR-labelled evaluation dataset.

## Progress

- [x] Read Phase 5 contracts and audit the active Phase 4 index boundary.
- [x] Verify current Chroma filtered-query behavior.
- [x] Implement typed query, retrieval, fusion, reranking, and API contracts.
- [x] Add deterministic adapter, service, isolation, and API tests.
- [x] Update documentation and configuration.
- [x] Complete local verification and external-integration report.

## Verification record

- Complete suite: 82 tests passed.
- Type checking: 63 application source files passed mypy.
- Lint and compile: backend-wide essential Ruff rules, strict retrieval/provider
  checks, and compileall passed.
- SQLAlchemy/OpenAPI: 16 tables map successfully; 25 paths are registered. The
  retrieval endpoint requires organization scope and its schemas expose no
  collection name, vector ID, content hash, or private Storage path.
- Alembic: offline upgrade from base to head and downgrade from head to base
  passed. Phase 5 is read-only and adds no migration.
- Dependencies: the lockfile resolves 114 packages and all 112 installed
  packages are compatible. The frontend production build passed.
- Live provider: a generic, non-candidate OpenRouter query succeeded against
  `nvidia/nemotron-3-embed-1b:free` and returned a 2048-dimensional vector.
  Live diagnosis established that this route currently rejects optional
  `input_type`; the adapter now omits it by default and keeps it configurable
  for compatible providers.
- External state: Chroma Cloud authentication and read-only collection listing
  succeeded, but the configured database contains zero collections. PostgreSQL
  and Supabase Storage health checks returned `error`. No remote data or
  collection was created or changed.
- Evaluation status: no sanitized HR-labelled dataset or indexed live candidate
  evidence is available, so Recall@5, Recall@10, MRR, evidence source accuracy,
  and end-to-end candidate isolation are not claimed. Deterministic tests cover
  those contracts at the service/adapter boundary.
