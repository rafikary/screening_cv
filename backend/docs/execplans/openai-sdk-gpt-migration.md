# OpenAI SDK and GPT Migration

This ExecPlan replaces every active Google Gen AI and Gemini integration before
Phase 7. It applies to vacancy extraction, candidate profile extraction,
evidence-grounded screening, compatibility endpoints, settings, dependencies,
workers, tests, frontend copy, and operational documentation.

## Goal

Remove the Google Gen AI SDK and all Gemini model/configuration dependencies.
Use the official OpenAI Python SDK and strict Pydantic structured outputs
throughout. Preserve the current privacy, evidence, queue, retry, versioning,
deterministic fallback, and scoring contracts.

## Design decisions

- Use `openai.AsyncOpenAI` for modular production providers and the legacy API.
  Network calls stay asynchronous and never block the FastAPI event loop.
- Use `client.responses.parse(..., text_format=PydanticModel)` for the official
  OpenAI endpoint. In `auto` mode, other OpenAI-compatible base URLs use
  `client.chat.completions.parse(..., response_format=PydanticModel)` because
  compatible gateways may not implement the Responses API response envelope.
  Refusal, incomplete, empty, malformed, or schema-invalid responses become
  controlled provider errors.
- Default to `gpt-5.6-terra`, the current balanced GPT-5.6 tier. Model IDs remain
  environment-configurable. Extraction and screening use low reasoning effort,
  bounded output tokens, `store=False`, explicit SDK timeout, and SDK retries.
- Store provider provenance as `openai`; old persisted records remain historical
  and are not rewritten. New prompt/version identifiers distinguish OpenAI
  output from prior Google-generated records.
- Keep OpenRouter/Nemotron embeddings unchanged. This migration concerns the
  generative SDK/model only; changing the retrieval embedding space would
  require a separate re-index migration.
- Preserve deterministic vacancy fallback when OpenAI is unavailable. Candidate
  profile and screening remain fail-closed because silently fabricating either
  result would violate evidence and quality contracts.
- Remove `google-genai`, Google API environment aliases, Gemini class/function
  names, Gemini UI copy, and active documentation claims. Add `openai` and
  `OPENAI_API_KEY` configuration without exposing credentials.

## Verification

- Tests cover successful OpenAI Pydantic parsing, refusal/empty output, timeout,
  retryable/non-retryable status mapping, client closure, provider provenance,
  and evidence citation validation.
- Search confirms no active `google-genai`, `google.genai`, `Gemini`,
  `GEMINI_API_KEY`, `GOOGLE_API_KEY`, or `GOOGLE_GENAI_API_KEY` references remain
  outside historical migration notes if any are intentionally retained.
- `uv lock --check`, `uv pip check`, Ruff, mypy, pytest, compileall, OpenAPI
  privacy checks, frontend build, and `git diff --check` pass.
- A live OpenAI structured-output smoke test runs only when a configured key is
  present. Failure is reported accurately and does not invalidate deterministic
  provider tests.

## Progress

- [x] Audit active Google/Gemini dependencies and call sites.
- [x] Verify current OpenAI model and SDK guidance.
- [x] Replace dependencies and settings.
- [x] Migrate vacancy, profile, screening, and legacy providers.
- [x] Add automatic Chat Completions compatibility for non-OpenAI gateways and
  regression coverage for malformed Responses API payloads.
- [x] Update workers, tests, frontend copy, and documentation.
- [x] Complete deterministic local verification: 107 tests, Ruff scoped checks,
  mypy across 74 source files, lock/dependency checks, compileall, offline
  Alembic upgrade/downgrade, OpenAPI credential audit, and frontend build.
- [ ] Run a live structured-output smoke request after `OPENAI_API_KEY` is
  configured in the local backend environment. The current environment has no
  OpenAI credential, so this external check is intentionally not claimed.
