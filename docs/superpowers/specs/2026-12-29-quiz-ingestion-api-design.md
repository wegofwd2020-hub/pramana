# Quiz ingestion API — design (2026-12-29)

## Intent

The tracked quizzes for US-SOX-0001 and US-SOX-0003 live as JSON files beside
their lesson specs and are approved content, but the platform has no HTTP path
to turn them into content drafts. The ADR-013 in-process generator
(`create_quiz_draft`) exists behind no endpoint, and production has no
`LLM_API_KEY` anyway — so re-generating would not ingest the reviewed artifact
and would fail at runtime. The platform also has no course-creation route, and
production has zero `course` rows, so even a draft endpoint would have nothing
to attach a quiz to.

This design closes the two gaps with HTTP endpoints that make the tracked quiz
JSONs ingestible as `DRAFT` content drafts and then flow through the existing
human approval + publish gate.

## Goals

1. `POST /content-drafts/quiz` accepts a validated quiz payload (the exact
   shape of `scripts/blender_lesson/examples/*.quiz.json`) plus its course and
   citation identity, and lands it as a `DRAFT` `ContentDraft` for the caller's
   tenant. No LLM call, no API key required.
2. `POST /courses` creates a `Course` row in the caller's tenant and returns its
   id, so ingestion works end-to-end on a fresh deployment through the API.
3. Every ingested quiz is traceable: `source_citations`, provenance fields, and
   an audit entry (`content_draft.ingest_quiz`). Separation of duties is armed
   the same way as generation: the caller is recorded as
   `generated_by_user_id`, so the same user cannot approve the draft.

## Non-goals

- No HTTP shell for `create_quiz_draft` (LLM generation). It stays deferred
  until a managed `LLM_API_KEY` is configured in production; the service
  function already exists.
- No approval/publish/video work: the existing `/content-drafts/{id}/submit-for-review`,
  `/approve`, `/publish` endpoints already consume drafts produced here.
- No course list/get/update/archive endpoints; only the minimal create needed
  to ingest a quiz.
- No automatic production ingestion of the tracked files in code; the files stay
  repo artifacts and an operator posts them once the API is live.
- No idempotency key/dedup in v1: a repeated POST creates another draft (a
  reviewer can reject the duplicate). Package ingestion has its own natural key;
  a quiz payload has none.
- No multipart file upload; callers post JSON (`quiz` object), which is what the
  tracked files contain.

## Constraints

- `ContentDraft.course_id` is NOT NULL with an FK to `course`; `Course.title` is
  required and `tenant_id` comes from the authenticated principal, never the
  body.
- `GeneratedQuiz` / `validate_quiz` in `pramana/domain/content_generation.py`
  is the single schema contract for quiz payloads (extra fields forbidden,
  ≥1 question, ≥2 non-empty options, in-range `answer_index`, non-empty
  `citation`). Reuse it as the request schema for `quiz`.
- The tracked files cite `frameworks/framework_sox.md#section-404` /
  `#section-806`. The definitions library resolves anchors against *all*
  headings (`definitions_library.resolves`), not only the `###` picker list —
  `list_clauses` only returns `citable-sections`, so resolution must use
  `resolves`, not `list_clauses`.
- Definitions library root comes from `get_definitions_root()` (the container
  ships `docs/frameworks/` at `/app/docs/frameworks`).
- CI gates: `ruff check pramana tests scripts`, `ruff format --check`,
  `mypy pramana scripts`, `pytest`.

## Approaches

**Endpoint mode:**

- **(a) Ingest a quiz JSON payload, chosen.** `POST /content-drafts/quiz` takes
  `{course_id, title, framework, clause, citation_ref, quiz, provider?,
  model?}`. `quiz` is validated by `GeneratedQuiz`; the service resolves the
  citation against the definitions library, checks the course belongs to the
  tenant, persists a `DRAFT` via the existing `quiz_to_draft_fields` projection,
  and appends an audit entry. Works in production today (no LLM key) and
  ingests the *reviewed* questions verbatim.
- (b) Expose `create_quiz_draft` (LLM). Requires `LLM_API_KEY` in production
  (currently absent), costs a model call, and emits a *new* quiz rather than the
  approved file — wrong tool for formal ingestion of the tracked artifacts.
- (c) Both modes behind one route. Extra surface and branching for no near-term
  need; generation can be added later as its own route over the existing
  service.

**Course creation:**

- **(a) Minimal `POST /courses`, chosen (user, 2026-12-29).** Matches the
  OpenAPI spec's existing `/courses` create entry: `title` required,
  `description`, `cooldown_days` (default 365), `pass_threshold_pct` (default
  80), `framework_tags`, `topic_tags`. Response is the `Course` view (id,
  title, ...). Gated to content_author/compliance_admin; audited as
  `course.created`.
- (b) Require an existing `course_id` and seed courses out-of-band. Unusable on
  a fresh tenant through the API and forces raw SQL for a first ingestion.
- (c) Inline course fields on the quiz request. Couples two resources in one
  call and hides course creation in a quiz route.

## Decisions (as agreed)

- Endpoint mode: ingest a validated quiz JSON payload (no LLM call).
- Course handling: add minimal `POST /courses`.
- `POST /content-drafts/quiz` body:
  `course_id` (uuid), `title` (1..200), `framework`, `clause`, `citation_ref`,
  `quiz` (`GeneratedQuiz`), optional `provider` and `model` for provenance
  (stored on `gen_provider` / `gen_model`; null when omitted — the tracked JSON
  files carry no model metadata). Extra fields forbidden.
- Validation:
  - `citation_ref` must resolve in the definitions library for `framework`
    (`definitions_library.resolves`), and every question's `citation` must
    resolve in the same framework doc; otherwise `ValidationError` → 422 naming
    the unresolved refs. This enforces "every claim cited" at ingestion.
  - `course_id` must exist in the caller's tenant → otherwise 404.
  - `quiz` is validated by pydantic (`GeneratedQuiz`) → malformed payload 422.
  - Tenant always comes from the principal; body cannot choose it.
- Persistence:
  - `ContentDraft` via `quiz_to_draft_fields`: `body={"quiz": ...}`,
    `source_citations=[{"framework", "clause", "ref": citation_ref}]`,
    `gen_engine="pramana"`, `gen_prompt_version=QUIZ_PROMPT_VERSION`,
    `gen_provider` / `gen_model` from the optional request fields,
    `generated_at=now`, `generated_by_user_id=caller`, `status="draft"`.
  - Audit event `content_draft.ingest_quiz` (new `ContentEvent.INGEST_QUIZ`),
    actor = caller, payload: `framework`, `clause`, `citation_ref`,
    `question_count`, `pass_threshold_pct`, `generated_by_user_id`, and
    `provider`/`model` when supplied.
  - `generated_at` records ingestion time; the tracked JSON has no timestamp.
  - `GeneratedDraftFields.gen_provider` / `gen_model` become `str | None` so
    ingested drafts may honestly omit unknown provenance; existing generation
    callers still pass provider/model from the provider.
  - Response: 201 `ContentDraftOut` (draft_id, course_id, status `draft`, title,
    framework from the source citation, verified false, created_at).
  - Auth gate: `content_author` or `compliance_admin` (same `_AUTHORING` gate as
    submit-for-review). Separation of duties remains at approval (existing
    domain check).
- `POST /courses` body follows OpenAPI `CourseCreate`; response follows
  OpenAPI `Course`: `course_id`, `title`, `description`,
  `current_version_id`, `cooldown_days`, `pass_threshold_pct`,
  `framework_tags`, `topic_tags`, `created_at`, `archived`, `archived_at`.
  `author_user_id` = caller; audit `course.created`. Auth gate:
  `content_author` or `compliance_admin`.
- Error mapping reuses the existing exception handlers: unresolved citation /
  bad quiz → 422, missing course → 404, role refused → 403, unauthenticated →
  401.
- OpenAPI spec (`docs/api/openapi.yaml`) gains the `/content-drafts/quiz`
  operation and `QuizIngestRequest` schema; the `/courses` create entry already
  exists and its schema matches the implementation.

## What's left to the builder

- `pramana/services/courses.py` (`create_course`), `pramana/api/courses.py`
  (`POST /courses`), `CourseCreate`/`CourseOut` schemas, router registration.
- `pramana/services/content_generation.py::ingest_quiz_draft`, optional
  provenance typing in `pramana/domain/content_generation.py`,
  `ContentEvent.INGEST_QUIZ`, `QuizIngestRequest` schema,
  `POST /content-drafts/quiz` route, `QuizIngestService` seam in dependencies.
- Unit/API tests with seams (routing, validation, status mapping, RBAC table
  entries) and integration tests against Postgres: create course → ingest the
  real tracked `us-sox-0001.quiz.json` → submit → approve by a different user →
  publish → verify `Question` rows and `Course.pass_threshold_pct`.
- OpenAPI update, handoff update after deploy.
