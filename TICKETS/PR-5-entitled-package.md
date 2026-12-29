# PR-5 — Put the published SOX courses into an entitled package (learner reachability)

**Labels:** P1, product, content
**Refs:** `docs/blender-lesson-handoff-2026-10-19.md` (2026-12-29 ingestion update), TICKETS/VIDEO-1

## Why

Both tracked SOX quizzes are published in prod (2026-12-29: courses
`12d20316` / `e35c4485`, active versions `4d2af826` / `a96a370c`,
`current_version_id` repaired in PR #67), but **nothing is reachable by a
learner**: the consumer gate chain is

```
learner → active entitlement for a package → package_course → course → current_version_id
```

and prod currently has **0 packages, 0 package_courses, 0 entitlements**
(verified in-container 2026-12-29). Until a package exists, contains both
courses, and is granted to a learner, the published content sits invisible
behind `require_course_entitlement`.

## Gap

There is **no API or service that creates a `Package` or attaches a course
to one**:

- `Package` / `PackageCourse` rows are only ever created by tests
  (`tests/integration/conftest.py`, consumer test seeds) — grep shows no
  prod writer.
- The only product ingest path is `ingest_consumable_package`
  (`pramana/services/consumer_library.py`), which expects an
  HMAC-signed Mentible push manifest — not usable for a locally seeded
  operator package.
- `POST /admin/consumers` (`pramana/api/consumer_admin.py`) creates a
  consumer and grants an entitlement to an **already-existing**
  `package_id`, so it 404s while no package exists.

## Acceptance criteria

- [ ] A package exists in prod containing both published SOX courses
      (`PackageCourse` rows for `12d20316` and `e35c4485`, sensible
      `display_order`, `is_published = true`), with the slug/title decided
      at execution (e.g. `sox-fundamentals`).
- [ ] At least one learner path is proven end-to-end: a consumer user with
      an active entitlement for that package can
      `GET /packages/{id}/lessons` and see both courses, and
      `start_quiz` on one of them loads the published v1 questions (the
      PR #67 `current_version_id` fix makes this work — it must be
      exercised against prod, not just tests).
- [ ] The creation mechanism is decided and recorded here — either
      (a) a one-shot operator script (same in-container TestClient pattern
      as the 2026-12-29 ingestion), or
      (b) proper admin endpoints `POST /admin/packages` +
      `POST /admin/packages/{id}/courses` (compliance_admin), which is the
      reusable product answer and pairs with the deferred course
      list/get/update/archive endpoints.
- [ ] Audit rows exist for whatever write path is used (package created,
      course attached, entitlement granted) and `verify_audit.py` still
      reports an unbroken chain.
- [ ] If learners are provisioned for this: they arrive via the SSO path
      (prod currently has only the 2 operational WeGoFwd identities — no
      consumer users), or via `POST /admin/consumers` if local consumer
      accounts are acceptable for the pilot.
- [ ] Handoff doc updated: the "not in the consumer catalog yet" caveat is
      closed or narrowed, and the resume prompt drops this candidate.

## Status

- [ ] Open — filed 2026-12-29 after the quiz ingestion run (ledger:
      `/tmp/opencode/pramana-quiz-ingest-ledger.md`).
