# Blender lesson renderer: handoff (2026-10-19)

Resume here. Branch: `main` (the work branch `feat/blender-lesson-renderer`
was merged as https://github.com/wegofwd2020-hub/pramana/pull/56,
commit `b4aa3c5`, 2026-12-25 — gates 1 and 2 passed for US-SOX-0003;
task 6 (storyboard v2 for US-SOX-0001) completed 2026-12-26).

## Update (2026-12-24): picture issue fixed

Commit `885cdff` closes the open picture issue below. Root cause: materials
were lit — emission (the image) plus diffuse and specular under the sun
(energy 3.0) and white world summed past 1.0. Filmic compressed that (the
"visible but washed out" earlier frames); the Standard view transform clipped
it to white, so pictures vanished and boxes/text came out washed. Materials
are now unlit (black base, emission carries colour/image, specular off),
so colours render exact — wall (237,233,225) vs source (236,232,224), box
(112,162,207) vs BOX_RGBA encoded (111,162,206). Fresh 11-scene render of
US-SOX-0003 verified: office background, portraits, bubbles and dark text all
correct, `out/us-sox-0003/lesson.mp4` (55 s), `render.log` clean. Pending
decision 1 is done; the colour fix is confirmed.


## Update (2026-12-25): lesson metadata registry

Branch `feat/lesson-metadata-registry` (commits `6b9581e`..`eddc3db`, plus
this handoff update) adds governance metadata end to end:

- Specs now require `version` (`YYYY-MM-DD.N`) and `owner`; `approved_by` /
  `approved_on` are required iff `status: approved` and refused for drafts
  (pydantic at load, DB CHECK at insert). US-SOX-0003 is `2026-12-25.1`,
  approved by Kaundinya Labs LLC on 2026-12-24; US-SOX-0001 is a draft at
  the same version/owner with no approval fields.
- `provenance.json` written at render time carries `version`, `owner`,
  `approved_by`, `approved_on`, `rendered_at` alongside `status` and
  `video_sha256`. Verified on the 2026-12-25 re-render of US-SOX-0003
  (clean log, `lesson.mp4` written; tracked quiz copy restored to
  `out/us-sox-0003/quiz.json` afterwards).
- Framework docs (`docs/frameworks/*.md`) carry a bold header
  (Framework / Citation / Jurisdiction / Source) that is the single
  source for law metadata; lessons reference it via their `clause` path.
- Migration `0014_lesson_registry` adds `framework` and `lesson` tables.
- `python -m pramana.cli lessons sync` (from repo root, with
  `DATABASE_URL` set) upserts specs + headers and attaches render
  evidence from `out/<lesson-id>/provenance.json` when present.

Populate check (2026-12-25, embedded local Postgres, `alembic upgrade
head` then sync): 1 framework row (`sox`), 2 lesson rows
(US-SOX-0001 draft, no render evidence; US-SOX-0003 approved). A second
sync was a no-op for row counts. One defect surfaced during that check
and is now resolved: evidence attach looked for
`out/US-SOX-0003/provenance.json` (lesson-id case), while renders use
the lowercase `--out-dir out/us-sox-0003`, so the default sync that day
attached 0 renders (`video_sha256` null) despite a provenance file
being present. With the provenance reachable under the lesson-id path,
the same sync attached it (`renders_attached=1`, DB `video_sha256`
matching provenance), which isolated the cause to directory-name case.
Fixed in `521da47` (`lesson registry: resolve render evidence dirs
case-insensitively`): `load_render_evidence` resolves the render
directory case-insensitively (exact lesson-id directory wins; more
than one casefold match raises `LessonRegistryError` naming the
candidates rather than guessing). Regression tests cover the real
lowercase layout at unit level (`tests/test_lesson_registry.py`) and
integration level (`test_sync_attaches_lowercase_render_evidence` in
`tests/integration/test_lesson_registry_sync.py`). A final fix wave
(`eddc3db`) also made sync cross-check provenance identity (`lesson`
and `spec_sha256`, when present) against the current spec before
attaching evidence, and made the sync CLI exit 1 when `--spec-dir`
contains no lesson specs. The local populate above was against a
throwaway embedded Postgres; on 2026-12-26 the registry was populated
against the real deploy database — migration `0014` applied by the
deploy's migrate one-shot (exit 0, api healthy), `lessons sync` run in
the api container (1 framework `sox`, 2 lessons), and US-SOX-0003's
render evidence attached from a fresh render
(`video_sha256=bb6ba2c1741f57ce6ff8985fb7c686b1ab11cd5cde8e83ad5469c165451a80ca`,
`rendered_at=2026-12-26T15:49:44+00:00`). Note the api container's
`/app` is not volume-mounted for `out/`, so the provenance file was
copied in once; the attached values persist in the DB across container
recreates, but a future re-sync on a fresh container finds no evidence
file and leaves them in place (missing evidence never clears rows).


## Update (2026-12-26): US-SOX-0001 visual fixes, approval, storyboard v2

Four PRs, all merged, deployed and synced (box ends at `3ee2f31`, deploy
smoke green, `lessons sync` re-run idempotent — `lessons_created=0` on the
second pass):

- **PR #58** (`7110743`): this handoff's stale "merge PR #57, then deploy"
  resume prompt fixed after it misled a re-read into re-running finished
  steps.
- **PR #59** (`6ff1080`): the user's review of the (stale, October) render
  found light fonts, labels overflowing flow boxes, and no office backdrop.
  Fixes: labels now wrap to their box width in `layout._wrap_flow_label`
  (`Box.label_size`, shrink 0.42 → 0.26 floor); `background:
  assets/us-sox-0001/office.png` generated by the placeholder generator;
  and — after the user asked for more contrast — `BOX_RGBA` darkened to
  `(0.03, 0.09, 0.22)` so white labels read ~7.5:1 instead of ~2.8:1
  (shared palette; future US-SOX-0003 renders get the same lift).
- **PR #60** (`f90736b`): gate-1 approval of US-SOX-0001
  (`approved_by: Kaundinya Labs LLC`, `approved_on: 2026-12-26`).
- **PR #61** (`3ee2f31`): storyboard v2 (task 6) — 14 scenes in five beats
  (hook dialogue, objectives, core + manager/intern worked example, recap,
  quiz handoff), `version: 2026-12-26.1`, plus
  `scripts/blender_lesson/examples/us-sox-0001.quiz.json`. Gate 2 accepted
  on beat frames; the MP4 is `out/us-sox-0001/lesson.mp4` (71.2 s,
  provenance `approved`, spec hash matching).

Registry state after the sync: `US-SOX-0001` has **two** version rows —
`2026-12-25.1` (superseded, keeps its evidence) and `2026-12-26.1`
(current, `video_sha256=732084857499d05d…`, `rendered_at=2026-12-26T19:54:26+00:00`);
`US-SOX-0003` unchanged. Sync upserts per `(lesson_key, version)`, so a
version bump adds a history row rather than overwriting.


## Update (2026-12-29): quiz ingestion API + minimal course creation

PR #63 (merge `ddfc313`, branch `feat/quiz-ingestion-api`) adds the formal
platform ingestion path the renderer work was waiting on, deployed with
smoke green. No lesson registry change, so no sync was needed.

- `POST /courses` creates a course (`title` required; `description`,
  `cooldown_days`, `pass_threshold_pct`, `framework_tags`, `topic_tags`;
  defaults 365/80; `content_author`/`compliance_admin`; audited
  `course.created`). This closes the fresh-tenant gap: prod previously had
  0 courses and no route to make one. List/get/update/archive remain
  deferred.
- `POST /content-drafts/quiz` ingests a validated `GeneratedQuiz` payload
  — the exact shape of the tracked `*.quiz.json` files — as a `DRAFT`
  `ContentDraft`, with **no LLM call** (prod still has no `LLM_API_KEY`).
  Body: `course_id`, `title`, `framework`, `clause`, `citation_ref`,
  `quiz`, optional `provider`/`model`. The service resolves `citation_ref`
  and every question `citation` against the definitions library (422 with
  the unresolved refs), 404s a course outside the caller's tenant, records
  the caller as `generated_by_user_id` so separation of duties still bars
  self-approval, stamps `gen_engine=pramana` /
  `gen_prompt_version=pramana-quiz-2026-06` (provider/model null when
  omitted), and audits `content_draft.ingest_quiz`. The existing
  submit → approve (different user) → publish flow materialises the quiz
  questions and propagates `pass_threshold_pct`.
- OpenAPI updated with the route and `QuizIngestRequest` /
  `GeneratedQuiz` / `GeneratedQuestion` schemas and the /courses create
  entry. Tests cover API fakes (`tests/api/test_courses.py`,
  `tests/api/test_content_drafts.py`, `tests/api/test_rbac.py`) and a
  real-Postgres integration suite (`tests/integration/test_quiz_ingestion.py`)
  that ingests both tracked SOX quizzes and runs the full lifecycle.
  Gates: ruff/format/mypy clean; full pytest 1045 passed, 1 xfailed,
  4 known environmental failures in `test_audit_role_privileges.py`.
  Post-deploy check: unauthenticated POST to both new routes returns 401
  (routes live and gated).
- The tracked quiz files were **not** auto-ingested by the PR itself; see
  the next update — they were ingested and published in prod the same day.


## Update (2026-12-29): tracked quizzes ingested and published in prod

The operator call happened the same day, and it found (and fixed) a real
publish bug.

- **PR #65** (`04021b9`): the first real publish crashed —
  `get_sessionmaker` runs `autoflush=False` and
  `ContentDraft.published_course_version_id` has no relationship to
  `course_version`, so the commit-time flush ran the draft UPDATE before
  the course_version INSERT and tripped
  `fk_content_draft_published_course_version_id_course_version`. The
  integration fixture's sessionmaker (autoflush on) masked the ordering, so
  every test passed while prod publish was broken from the start (nothing
  had ever published). Fix: an explicit `session.flush()` in
  `publish_draft` right after the inserts, plus a regression test that
  runs the full lifecycle on an `autoflush=False` session. CI 4/4,
  deployed same day, smoke green.
- Ingested in-container through the real routes (principals injected; no
  OIDC machine token), two identities in the WeGoFwd tenant:
  `wegofwd2020+author@gmail.com` (`content_author`, seeded out of band —
  ingest + submit) and `wegofwd2020@gmail.com` (`compliance_admin`,
  approve + publish). Separation of duties is visible in the audit chain:
  `ingest_quiz`/`submit_for_review` actor ≠ `approve`/`publish` actor.
- Result: **2 courses, 2 published drafts, 2 active course versions,
  10 questions / 40 options**:

  | course | id | draft | version |
  |---|---|---|---|
  | SOX 404 — ICFR awareness | `12d20316-5d17-4377-bba7-7f22b3afecc5` | `524fc81d-9916-41a1-a551-5aecbcc4b297` | `4d2af826-88b9-4f57-8ef2-55a4e6f1750a` (v1) |
  | SOX 806 — whistleblower protection | `e35c4485-6b54-4df8-8a3b-4c13dbd8fe01` | `0d4696c6-e06f-44e8-bcf7-748c5c6a217c` | `a96a370c-923d-4446-9cb0-79a0b5dad6da` (v1) |

- Attestations cite the lesson gates (0001 storyboard v2 gate 2 accepted
  2026-12-26; 0003 gate 1 approved 2026-12-24). Audit: `course.created` ×2,
  `content_draft.ingest_quiz` ×2, submit/approve/publish ×2 each.
  `verify_audit.py`: 13 rows, chain unbroken. Post-run smoke 5/5.
- **Second publish bug found by fresh-context review of PR #65** (PR #67,
  `d674e3c`): `publish_draft` never wrote `course.current_version_id` —
  no prod code path ever did (only the test fixture seeds it), so every
  API-published course stayed `NULL` there and learner
  `start_quiz`/`start_view` plus assignment creation raised
  `course has no active version` even with entitlement. Same
  fixture-masks-prod shape as the autoflush bug. Fix: the Course UPDATE at
  publish now always sets `current_version_id` (threshold propagation
  stays conditional). Deployed same day; the two already-published prod
  courses were repaired with a direct UPDATE (both now point at their v1
  versions, threshold 80).
- Quiz-only: `video_asset_id` is null on both versions (no video block) —
  the lesson MP4s are not attached; that stays on the VIDEO-1 path.
- Not in the consumer catalog yet: publishing creates the course version,
  but a learner sees it only once the course sits in an entitled package.


## Where things stand

Working on vaganam (Ubuntu 24.04, Blender 4.0.2, ffmpeg, Piper).

- Pipeline works end to end: spec, narration, Blender frames, ffmpeg, MP4. A video plays.
- Dialogue scenes work: speech bubbles, a cast with two voices, and text and audio look right.
- Pictures (portraits and office background) are coded and the plan contains them (19 picture entries for US-SOX-0003). In the last render, scene 5 showed no portrait and no background. Cause not yet known.
- Colour: switched to the Standard view transform (`a992399`) to stop the washed-out look. Not yet confirmed in a render.

## Open issue: pictures not visible in the render

Next step, on vaganam, from the repo root:

```bash
git pull && git log --oneline -1          # expect a992399
grep -c '"type": "picture"' out/us-sox-0003/work/scene-05/job.json   # expect 2
~/venvs/lesson/bin/python -m scripts.blender_lesson.cli \
  scripts/blender_lesson/examples/us-sox-0003.yaml \
  --out-dir out/us-sox-0003 --blender blender \
  --python /home/sivam/venvs/piper/bin/python \
  --piper-model /home/sivam/voices/en_US-lessac-medium.onnx \
  --voices-dir /home/sivam/voices --allow-draft 2>&1 | tee render.log
grep -i "image\|picture\|error\|warn" render.log | head -30
```

- Job file shows 0 pictures: the render used an old job or spec. Re-pull and remove `out/us-sox-0003` before rendering.
- Job file shows 2 pictures but the frame has none: Blender loads but does not draw them. Look at `render.log`. Likely places: the emissive texture setup in `render_bpy._picture`, or camera clipping for the z = -0.05 layer.

Pictures were visible in an earlier frame (before `a992399`), so the picture code works at least partly.

## Files and where they live

- `scripts/blender_lesson/cli.py`: entry point, exit codes, asset checks, provenance.
- `scripts/blender_lesson/spec.py`: lesson spec, cast, background, bubble length limit (160).
- `scripts/blender_lesson/layout.py`: bubble and portrait layout on a 16×9 canvas.
- `scripts/blender_lesson/primitives.py`: box, arrow, headline, picture (no third-party imports; Blender loads this).
- `scripts/blender_lesson/render_bpy.py`: runs inside Blender. Standard view transform, emissive pictures, light bubble fill.
- `scripts/blender_lesson/narrate.py`, `setup_piper.py`: Piper.
- `scripts/blender_lesson/make_placeholder_assets.py`: generates the placeholder portraits and office (Pillow needed only for this).
- `scripts/blender_lesson/examples/us-sox-0003.yaml`: DRAFT two-speaker script (manager and intern), 11 scenes.
- `scripts/blender_lesson/examples/assets/us-sox-0003/`: placeholder PNGs (manager, intern, office).
- `tests/test_blender_lesson.py`: 103 tests. `tests/test_setup_piper.py`: setup tests. All pass.
- `docs/blender-lesson-renderer.md`: runbook.

## Environment on vaganam

- Lesson venv: `~/venvs/lesson` (pydantic, pyyaml). Run the CLI with this interpreter, not system `python3`.
- Piper venv: `~/venvs/piper` (piper-tts).
- Voices: `~/voices/` holds `en_US-lessac-medium` (narrator), `en_US-ryan-high` (manager) and `en_US-joe-medium` (intern), each as `.onnx` and `.onnx.json`.
- A stray folder `~/voice` (singular) holds a copy of joe-medium from a typo. Safe to delete.

## Commits on the branch (this session)

- `2d023b6` keep pydantic out of the Blender import path (render_bpy failed inside Blender).
- `7edb97f` concat list paths relative to the list file.
- `228a2d1` clear stale frames before each scene renders.
- `8194488` dialogue scenes with cast voices and speech bubbles.
- `d255f2c` portraits, office background, picture primitive.
- `c251ce9` resolve asset paths to absolute.
- `a992399` Standard view transform.

## Pending decisions and tasks

1. ~~Fix the picture render, then confirm the colour fix in a fresh frame.~~
   Done 2026-12-24, see "Update" above (`885cdff`).
2. ~~Check that the manager and intern voices sound right.~~ Done 2026-12-24:
   all three preview clips (manager/ryan-high, intern/joe-medium,
   narrator/lessac-medium) confirmed correct in tone and volume; no swap.
3. ~~Real artwork: the placeholders are simple drawings.~~ Done 2026-12-24:
   image-model generation was unavailable (empty OpenCode balance), so the
   Pillow generator itself was upgraded — richer flat-vector portraits and
   office scene, drawn at 2x for clean edges — and the new PNGs shipped under
   the same names. The old byte-identity test was replaced (2026-12-24) by
   "files exist, decode, portraits square, background 16:9". Commissioned
   artwork can still replace the PNGs later.
4. ~~SME and legal review of the US-SOX-0003 script (gate 1).~~ Approved
   2026-12-24 (script, the `#### Section 806` paragraph, and the quiz — all
   three signed off together). `status: draft` → `status: approved` in the
   YAML; `--allow-draft` removed from the run command. §806 wording confirmed
   against `docs/frameworks/framework_sox.md`.
5. ~~Quiz (not built).~~ Done 2026-12-24: 5 questions, pass at 4 of 5 (80%),
   generated by the ADR-013 in-process generator from the enriched §806 clause
   with `frameworks/framework_sox.md#section-806` citations on every item.
   Artifact: `scripts/blender_lesson/examples/us-sox-0003.quiz.json`
   (approved; Q1 distractors hardened during review; tracked next to the spec
   because the render wipes `out/` — copy it into `out/us-sox-0003/` when
   bundling a deliverable, and a test guards the tracked one). Formal platform ingestion now has
   `POST /content-drafts/quiz` (PR #63, 2026-12-29; ingests the tracked JSON
   verbatim, no LLM call) plus `POST /courses`; both tracked quizzes were
   ingested and published in prod the same day (2 courses, 2 active
   versions — see the 2026-12-29 ingestion update above). `create_quiz_draft`
   (LLM generation) still has no HTTP shell and prod has no `LLM_API_KEY`.
   Retake rule still open: whether a retake re-watches the video
   (`VIDEO_MIN_WATCH_PCT` already gates first attempt).
6. ~~Storyboard v2 for US-SOX-0001 (hook, objectives, worked example, recap, quiz).~~ Done 2026-12-26: PR #61 (`3ee2f31`), approved at gates 1 and 2 — 14 scenes, 71 s, `version: 2026-12-26.1`, quiz `scripts/blender_lesson/examples/us-sox-0001.quiz.json` (5 questions, pass 80%, `#section-404` citations, schema-checked by `validate_quiz` in a test). Deployed and synced: the registry keeps both US-SOX-0001 version rows, each with its render evidence.
7. ~~Open the PR for `feat/blender-lesson-renderer`~~ Opened 2026-12-24:
   https://github.com/wegofwd2020-hub/pramana/pull/56
8. ~~Gate 2: a human reviews each rendered MP4 against its approved script
   before publication.~~ Passed 2026-12-25 for US-SOX-0003 ("this looks
   good"). Two revision rounds happened during the review: (a) titles moved
   to centred opaque rounded plates with auto-shrink for long headlines,
   speech bubbles drawn as rounded cards raised clear above the portrait;
   (b) bubbles compacted (narrower, smaller type, gap 0.25 -> 1.0) since the
   narration carries the words. Both rounds preview-verified as single frames
   before re-render; the approved MP4 is `out/us-sox-0003/lesson.mp4` (56 s,
   11 scenes, provenance status `approved`).

## Resume prompt

"Continue the Blender lesson renderer. Read docs/blender-lesson-handoff-2026-10-19.md. All tracked tasks are done: the registry is live (PR #57, deployed, populated), US-SOX-0001 and US-SOX-0003 passed gates 1 and 2, the quiz ingestion API is live (PR #63) and both tracked quizzes are now ingested and published in prod (2026-12-29: courses `12d20316`/`e35c4485`, active versions `4d2af826`/`a96a370c`; two publish bugs found on first use are fixed — flush ordering in PR #65, `course.current_version_id` in PR #67 — and the two prod courses repaired). No task is pending. Open candidates if the user wants work: putting the courses into an entitled package so learners can actually reach them, an LLM-generation endpoint once a managed `LLM_API_KEY` is configured, the retake-rule question noted under task 5, attaching the lesson MP4s to the published versions (VIDEO-1 path), and the course list/get/update/archive endpoints (still deferred)."
