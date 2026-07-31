# Phase 6 Screening Engine

This ExecPlan is the implementation record for Phase 6. It follows
`PHASES.md`, `ARCHITECTURE.md`, `FLOWS.md`, `MVP.md`, `SCOPES.md`, and
`AGENTS.md`, and consumes the canonical evidence contract delivered in Phase 5.

## Goal

Create durable, organization-scoped screening runs that evaluate every approved
vacancy requirement against one explicitly selected candidate document. Combine
deterministic rules, semantic evidence scores, and a schema-validated
evidence-grounded LLM evaluator; persist explainable immutable results; calculate
weighted match and independent confidence scores; and expose run, retry,
evidence, and vacancy ranking APIs. Phase 6 produces an AI recommendation only.
HR decisions, corrections, and feedback remain Phase 7.

## Design decisions

- `app/modules/screening` owns queue lifecycle, provider abstraction, rule and
  semantic evaluation, confidence, scoring, orchestration, API schemas, worker,
  and ranking queries. Routers contain no scoring or provider behavior.
- PostgreSQL `screening_runs` is both the durable queue record and immutable
  result header. It stores the exact requirement version, candidate profile,
  document generation/index, retrieval/query/reranker, rule/semantic/scoring/
  confidence, prompt, provider, and model versions used. Terminal results are
  never overwritten; retry creates a new run linked by `retry_of_run_id`.
- `screening_criterion_results` stores weighted criterion score, maximum score,
  component scores, confidence, status, method, reason, and deterministic
  evaluation details. `screening_evidence` snapshots canonical source text,
  page range, retrieval strategies/scores, rank, strength, and LLM selection.
- Enqueue accepts unique candidate/document pairs. Every pair must belong to the
  current organization, use a live candidate and ready document, and have the
  active published requirement version plus a complete active index/profile.
  Concurrent active runs are deduplicated and protected by a partial unique
  index. A worker claims rows with `FOR UPDATE SKIP LOCKED`, leases work, recovers
  expired leases, retries transient failures with exponential backoff, and
  records safe failure codes without personal content.
- A run evaluates its snapshot even if a newer requirement/index is activated
  while it is queued. Internal retrieval may use the snapshotted published or
  archived requirement version and active or superseded index, but still applies
  exact organization/candidate/document/index filters and canonical hit checks.
- Rule evaluation handles exact skills, explicit minimum experience, education,
  and exact structured/evidence facts. Semantic score is derived from dense
  criterion evidence. OpenAI receives only one requirement and its bounded
  evidence snippets, never a full CV, and returns a strict Pydantic contract.
  Unknown chunk references or unsupported facts fail validation.
- Component weights are configuration, not prompt text. Available components are
  renormalized; no evidence always yields `not_found` and zero criterion score.
  Positive/partial results always retain evidence. Final score is the sum of
  criterion weighted scores and remains separate from confidence.
- Confidence combines parse/extraction quality, retrieval/evidence quality, date
  clarity, and evaluator confidence. Recommendation thresholds are configurable.
  Missing required criteria cap the AI recommendation; contradictory evidence or
  insufficient confidence yields `manual_review`, never an autonomous decision.
- Ranking selects the latest terminal run per candidate for the vacancy's active
  requirement version and current scoring version. It is a read model, not a
  mutable ranking table.
- Candidate-document deletion redacts persisted quoted evidence and excludes the
  affected run from ranking while retaining non-personal score/audit history.

## Data and API contract

Add three organization-scoped tables with constraints, indexes, foreign keys,
RLS, and an Alembic migration:

- `screening_runs`
- `screening_criterion_results`
- `screening_evidence`

Implement:

```text
POST /api/v1/vacancies/{vacancy_id}/screenings
GET  /api/v1/screening-runs/{screening_run_id}
POST /api/v1/screening-runs/{screening_run_id}/retry
GET  /api/v1/screening-runs/{screening_run_id}/evidence
GET  /api/v1/vacancies/{vacancy_id}/ranking
GET  /api/v1/candidates/{candidate_id}/screenings
```

Creation returns `202` with created or deduplicated queued runs. Read responses
show status/progress and controlled failure information; terminal responses add
score, confidence, recommendation, criterion breakdown, evidence, and complete
version provenance. Internal collection/vector IDs, provider errors, credentials,
and private paths remain hidden.

Provide a worker command:

```text
python -m app.modules.screening.worker --once
python -m app.modules.screening.worker
```

## Verification

- Unit tests cover every rule family, evidence requirement, semantic scoring,
  component renormalization, weighted final score, confidence independence,
  required-criterion recommendation caps, contradiction/manual-review behavior,
  and deterministic ordering.
- Provider tests cover async OpenAI structured output, evidence-only prompts,
  unknown chunk rejection, timeout/retry configuration, safe error mapping, and
  no protected/raw document content in logs.
- Queue/service tests cover enqueue deduplication, organization/document/version
  isolation, snapshot retrieval, lease recovery, retry/new-run history, atomic
  result persistence, exhausted/non-retryable failure, evidence redaction, and
  latest-compatible ranking.
- Contract tests cover all endpoints, required headers, request/response privacy,
  status codes, and evidence/result schemas.
- Migration upgrade/downgrade, RLS, constraints, partial uniqueness, mappers,
  complete pytest, mypy, Ruff, compile, dependency, OpenAPI, frontend build, and
  `git diff --check` must pass. Live OpenAI/Chroma/PostgreSQL behavior and HR
  evaluation metrics are reported separately and never claimed without evidence.

## Progress

- [x] Read Phase 6 contracts and audit Phase 5 retrieval/queue boundaries.
- [x] Verify current async OpenAI structured-output and retry APIs.
- [x] Add screening models, migration, configuration, and typed contracts.
- [x] Implement evaluation engines, provider, durable queue, and orchestration.
- [x] Implement screening, retry, evidence, ranking APIs, and deletion redaction.
- [x] Add tests and documentation.
- [x] Complete local verification and external-integration report.

## Verification result

- Backend: `99 passed`; mypy reports no issues in 72 source files. Repository
  fatal Ruff rules and strict Phase 6/retrieval Ruff checks pass. Compileall,
  `uv lock --check`, `uv pip check`, and `git diff --check` pass.
- Schema: SQLAlchemy configures 19 tables. Alembic offline upgrade creates all
  three screening tables and enables RLS; offline `0006 -> 0005` downgrade drops
  them in dependency order. Online migration remains unverified because the
  configured database health is `error`.
- Contract: OpenAPI contains 31 paths, including all six screening/history
  paths. Screening responses expose no failure message, collection name,
  private Storage path, or internal evaluation-details JSON.
- Frontend: Vite production build completes successfully.
- External smoke: OpenRouter returns a 2048-dimensional query vector and Chroma
  is reachable with one collection. Supabase Storage health is `error` and the
  configured legacy credential was rejected as invalid; therefore a
  live end-to-end screening run is not claimed. Screening quality/fairness
  metrics also remain unmeasured until a sanitized HR evaluation dataset exists.
