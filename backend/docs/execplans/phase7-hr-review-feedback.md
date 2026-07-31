# Phase 7 HR Review and Feedback

This ExecPlan adds an auditable human-review layer over immutable Phase 6
screening results. It does not change retrieval, scoring, recommendations, or
historical screening records.

## Goal

Deliver organization-scoped evidence review, candidate comparison, append-only
HR decisions, structured feedback/corrections, audit history, and a sanitized
evaluation export. AI recommendations remain decision-support signals and are
never copied into or treated as human decisions.

## Design decisions

- Add append-only `screening_decisions` and `screening_feedback` tables in
  migration `0007`. A new decision supersedes the latest decision for the run
  by reference; old rows are retained.
- Require `X-User-Id` for decisions, feedback, and exports. The user must be
  active and belong to the request organization.
- Accept review actions only for terminal `completed` or `manual_review` runs
  whose source document has not been deleted. Every lookup includes
  `organization_id`.
- Human decisions are `shortlist`, `hold`, `interview`, or `reject`. A rationale
  is mandatory. API responses expose AI recommendation and HR decision as
  separate fields.
- Feedback is append-only and typed as extraction, match, evidence, score, or
  ranking correction. Criterion/evidence references are validated as children
  of the selected screening run. Feedback records original value, corrected
  value, field name, comment, and actor without mutating Phase 3 or Phase 6
  outputs.
- The review board uses the same latest-compatible-terminal-run rules as Phase
  6 ranking and adds criterion summaries, latest HR decision, and feedback
  count for candidate comparison.
- Evaluation export is JSON and contains stable HMAC pseudonyms, versioned
  scores/labels, criterion metrics, decisions, and sanitized feedback. It
  excludes candidate names, contact details, document/chunk IDs, file names,
  page quotes, and raw CV text. Export requires a server-only
  `EVALUATION_EXPORT_HMAC_KEY` and records an audit event.

## Public API

- `GET /api/v1/vacancies/{vacancy_id}/review-board`
- `POST /api/v1/screening-runs/{run_id}/decision`
- `POST /api/v1/screening-runs/{run_id}/feedback`
- `GET /api/v1/screening-runs/{run_id}/feedback`
- `GET /api/v1/vacancies/{vacancy_id}/evaluation-export`

Review-board pagination uses `limit` and `offset`. Mutation and export endpoints
require both organization and actor headers. Controlled failures are `404` for
cross-organization or missing records, `409` for non-reviewable run state, `422`
for inconsistent correction references, and `503` when export pseudonymization
is not configured.

## Verification

- Migration upgrade/downgrade SQL and metadata constraints/indexes are tested.
- Contract and service tests cover organization isolation, actor enforcement,
  immutable decision history, separate AI/human fields, correction-reference
  validation, latest-run comparison, feedback history, pseudonym stability,
  export redaction, and audit creation.
- OpenAPI must register every Phase 7 endpoint and expose no secret setting.
- Ruff, mypy, full pytest, compileall, `uv lock --check`, `uv pip check`,
  `alembic check`, offline migration upgrade/downgrade, frontend build, and
  `git diff --check` must pass. Live PostgreSQL behavior is reported separately
  if the configured database is unavailable.

## Progress

- [x] Read Phase 7 contracts and audit current Phase 6 behavior.
- [x] Define review, decision, feedback, and export semantics.
- [x] Add migration and persistence models.
- [x] Add review and feedback modules and routes.
- [x] Add evaluation export sanitization and settings.
- [x] Add tests and documentation.
- [x] Complete deterministic verification: 123 tests, Ruff Phase 7 checks,
  mypy across 84 source files, lock/dependency checks, compileall, offline
  Alembic upgrade/downgrade, OpenAPI privacy audit, frontend build, and
  `git diff --check`.
- [x] Apply migrations `0001` through `0007` to the configured Supabase
  project through the authenticated MCP server. The remote Alembic revision is
  `0007_hr_review_feedback`.
- [ ] Run `alembic check` from the backend host after replacing the IPv6-only
  direct database endpoint with the Supavisor session-pooler URL.
