# Quiz ingestion API — implementation plan (2026-12-29)

Design: `docs/superpowers/specs/2026-12-29-quiz-ingestion-api-design.md`.

Two new HTTP endpoints: `POST /courses` (minimal create) and
`POST /content-drafts/quiz` (ingest a `GeneratedQuiz` payload as a `DRAFT`
`ContentDraft` for review/approve/publish). No LLM call; no migration.

## Execution context

- Worktree: `../pramana-quiz-ingestion-api`, branch `feat/quiz-ingestion-api`.
- CI gates: `ruff check pramana tests scripts`, `ruff format --check pramana
  tests scripts`, `mypy pramana scripts`, `pytest`.
- Local test recipe: embedded PG via `uv run --with pgserver`, URL
  `postgresql+asyncpg://postgres:@/pramana_test?host=/tmp/opencode/pgwt`.

## Task 1: `POST /courses` — create a course

1. `pramana/services/courses.py`: `create_course(session, *, tenant_id,
   author_user_id, title, description=None, cooldown_days=365,
   pass_threshold_pct=80, framework_tags=(), topic_tags=(), now) -> Course`.
   Construct `Course(id=uuid.uuid4(), ...)`, add + flush, append audit
   (`entity_type="course"`, `entity_id=str(course.id)`,
   `event_type="course.created"`, payload title/framework_tags/pass_threshold_pct,
   actor=author_user_id).
2. `pramana/api/schemas.py`: `CourseCreate` (extra forbid; title 1..200;
   description optional; cooldown_days ge 0 default 365; pass_threshold_pct
   0..100 default 80; framework_tags/topic_tags list[str] default []),
   `CourseOut` with `of(course)` (`course_id` from `course.id`, title,
   description, current_version_id, cooldown_days, pass_threshold_pct,
   framework_tags, topic_tags, created_at, archived=`archived_at is not None`,
   archived_at).
3. `pramana/api/dependencies.py`: `CourseService` protocol
   (`create_course(body) -> Course`) + `_DbCourseService` binding session,
   principal, `utcnow()` + `get_course_service`; export in `__all__`.
4. `pramana/api/courses.py`: router `/courses`, POST "" 201 `CourseOut`,
   dependency `require_roles(CONTENT_AUTHOR, COMPLIANCE_ADMIN)`; register in
   `pramana/api/app.py`.
5. Unit API test `tests/api/test_courses.py` with FakeCourseService override:
   201 body, 422 missing title/extra field, 403 roleless via RBAC table.
6. Add `("POST", "/courses", {...}, RoleName.CONTENT_AUTHOR)` to `GATED` in
   `tests/api/test_rbac.py` and override `get_course_service` in `build_client`.

## Task 2: `POST /content-drafts/quiz` — ingest quiz payload

1. `pramana/domain/content_generation.py`:
   - `GeneratedDraftFields.gen_model` / `gen_provider` typed `str | None`.
   - `quiz_to_draft_fields`: `provider_id: str | None = None`,
     `model: str | None = None` (keep positional/keyword compatibility for
     generation callers which pass strings).
2. `pramana/domain/enums.py`: add `ContentEvent.INGEST_QUIZ = auto()` (value
   `ingest_quiz`) with comment.
3. `pramana/services/content_generation.py`: `ingest_quiz_draft(session, *,
   quiz: GeneratedQuiz, tenant_id, course_id, title, framework, clause,
   citation_ref, generated_by_user_id, definitions_root: str | Path, now,
   provider_id: str | None = None, model: str | None = None) -> ContentDraft`.
   - Resolve `citation_ref` and every `q.citation` via
     `definitions_library.resolves(root, framework=framework, clause=clause,
     ref=...)`; collect unresolved and raise `ValidationError` (422) if any.
   - Verify `course_id` exists in tenant (`select(Course.id)...`) else
     `NotFoundError`.
   - `fields = quiz_to_draft_fields(...)`; `draft = ContentDraft(**...)`;
     add + flush.
   - Append audit `content_draft.ingest_quiz`, actor `generated_by_user_id`,
     payload framework, clause, citation_ref, question_count,
     pass_threshold_pct, generated_by_user_id, provider/model when set.
4. `pramana/api/schemas.py`: `QuizIngestRequest` (extra forbid; course_id uuid,
   title 1..200, framework/clause/citation_ref non-empty, `quiz:
   GeneratedQuiz`, `provider: str | None = None`, `model: str | None = None`).
   Import `GeneratedQuiz` from `pramana.domain.content_generation` (tests check
   its schema is rejected when malformed).
5. `pramana/api/dependencies.py`: `QuizIngestService` protocol
   (`ingest_quiz(*, course_id, title, framework, clause, citation_ref, quiz,
   provider_id, model) -> ContentDraft`) + `_DbQuizIngestService` binding
   session, principal, definitions_root, `utcnow()`; `get_quiz_ingest_service`;
   export.
6. `pramana/api/content_drafts.py`: POST `/quiz` (declare before `/{draft_id}`
   routes), 201 `ContentDraftOut`, `_AUTHORING` gate; service call; return
   `ContentDraftOut.of(draft)`.
7. Tests:
   - `tests/test_content_generation.py`: pure projection optional provenance,
     `ingest_quiz_draft` service with real definitions root / fake session? Prefer
     integration for DB; unit test validation of unresolved citation using a
     fake or tmp root + lightweight fake session; or rely on integration tests.
   - `tests/api/test_content_drafts.py`: FakeIngestService override; 201 response
     (status draft, framework sox, verified false), unresolved citation
     ValidationError→422, missing course NotFoundError→404, malformed quiz 422,
     extra field 422.
   - `tests/api/test_rbac.py`: add `("POST", "/content-drafts/quiz", {...},
     RoleName.CONTENT_AUTHOR)` to `GATED`, override `get_quiz_ingest_service`.
   - `tests/integration/test_quiz_ingestion.py`: real Postgres + TestClient
     session override + definitions root = repo `docs/frameworks`:
     1. POST /courses as author → 201, row persists, audit `course.created`.
     2. POST /content-drafts/quiz with the real
        `scripts/blender_lesson/examples/us-sox-0001.quiz.json` payload →
        201 draft, DB body quiz matches file, source_citations, provenance
        engine pramana/prompt version, `generated_by_user_id` author, audit
        `content_draft.ingest_quiz`.
     3. Full lifecycle: submit-for-review (author), approve (different
        compliance admin user), publish → `CourseVersion` with 5 questions,
        `Course.pass_threshold_pct == 80`, draft PUBLISHED.
     4. 422 on unresolved question citation / wrong-tenant course 404.
     5. Same-user approve fails 409 (separation of duties preserved).
   - Optionally ingest `us-sox-0003.quiz.json` too in integration test to prove
     both tracked artifacts validate.

## Task 3: docs + handoff

- `docs/api/openapi.yaml`: add `POST /content-drafts/quiz` operation and
  `QuizIngestRequest` schema. `/courses` create already in spec; verify schema
  matches.
- Update `docs/blender-lesson-handoff-2026-10-19.md` after deploy: endpoints,
  CI/PR numbers, prod state, how to ingest tracked quizzes, resume prompt.

## Task 4: gates, PR, deploy, merge

1. `ruff check pramana tests scripts`, `ruff format --check pramana tests scripts`,
   `mypy pramana scripts`.
2. Local full pytest with embedded PG: expect baseline 1026 passed + 1 xfailed
   + 4 known env failures (`tests/integration/test_audit_role_privileges.py`) —
   new tests add on top and must pass.
3. Commit design + plan, implementation commits (conventional messages), push
   branch, open PR, wait CI 4/4, squash/merge-commit convention (merge commit),
   delete branch/worktree, verify auto-deploy smoke, update handoff via follow-up
   docs PR, then final report.
