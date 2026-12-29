"""Course creation + quiz-payload ingestion against a real Postgres.

Exercises the HTTP surface end to end: ``POST /courses`` creates the course,
``POST /content-drafts/quiz`` lands a tracked ``*.quiz.json`` payload as a
``DRAFT``, and the existing submit → approve (different user) → publish flow
materialises the quiz into an immutable course version.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pramana.api.app import create_app
from pramana.api.dependencies import get_db_session, get_definitions_root, get_principal
from pramana.db.models.audit import AuditLog
from pramana.db.models.content import ContentDraft
from pramana.db.models.course import AnswerOption, Course, CourseVersion, Question
from pramana.db.models.identity import RoleName, Tenant, User
from pramana.domain.content_generation import GEN_ENGINE, QUIZ_PROMPT_VERSION
from pramana.domain.enums import ContentDraftStatus, ContentEvent
from pramana.services.auth import Principal
from pramana.services.courses import CREATED_EVENT

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFINITIONS_ROOT = REPO_ROOT / "docs" / "frameworks"
EXAMPLES = REPO_ROOT / "scripts" / "blender_lesson" / "examples"
QUIZ_0001 = EXAMPLES / "us-sox-0001.quiz.json"
QUIZ_0003 = EXAMPLES / "us-sox-0003.quiz.json"


def _client(
    sessions: async_sessionmaker[AsyncSession],
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    roles: frozenset[str],
) -> TestClient:
    app = create_app()

    async def _override_session():
        async with sessions() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_principal] = lambda: Principal(
        user_id=user_id, tenant_id=tenant_id, roles=roles
    )
    app.dependency_overrides[get_definitions_root] = lambda: DEFINITIONS_ROOT
    return TestClient(app)


async def _seed_actors(db: AsyncSession) -> tuple[Tenant, User, User]:
    tenant = Tenant(id=uuid.uuid4(), name="T", short_code=uuid.uuid4().hex[:12])
    author = User(user_id=uuid.uuid4(), tenant_id=tenant.id, email=f"{uuid.uuid4()}@example.com")
    approver = User(user_id=uuid.uuid4(), tenant_id=tenant.id, email=f"{uuid.uuid4()}@example.com")
    db.add_all([tenant, author, approver])
    await db.commit()
    return tenant, author, approver


def _quiz_payload(
    quiz_file: Path, *, course_id: str, framework: str, clause: str, citation_ref: str
) -> dict[str, Any]:
    quiz = json.loads(quiz_file.read_text(encoding="utf-8"))
    return {
        "course_id": course_id,
        "title": f"{framework.upper()} {clause} quiz",
        "framework": framework,
        "clause": clause,
        "citation_ref": citation_ref,
        "quiz": quiz,
    }


async def test_create_course_persists_and_audits(db: AsyncSession, sessions) -> None:
    tenant, author, _approver = await _seed_actors(db)
    with _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    ) as c:
        resp = c.post(
            "/courses",
            json={
                "title": "SOX 404 — ICFR awareness",
                "description": "Enough to assess and report on controls.",
                "cooldown_days": 180,
                "pass_threshold_pct": 75,
                "framework_tags": ["sox"],
                "topic_tags": ["sox.404"],
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "SOX 404 — ICFR awareness"
    assert body["pass_threshold_pct"] == 75
    assert body["cooldown_days"] == 180
    assert body["framework_tags"] == ["sox"]
    assert body["archived"] is False
    assert body["created_at"] is not None

    course = await db.get(Course, uuid.UUID(body["course_id"]))
    assert course is not None
    assert course.tenant_id == tenant.id
    assert course.author_user_id == author.user_id
    assert course.title == "SOX 404 — ICFR awareness"
    assert course.topic_tags == ["sox.404"]

    audit = (
        await db.execute(
            select(AuditLog).where(
                AuditLog.entity_type == "course",
                AuditLog.entity_id == str(course.id),
                AuditLog.event_type == CREATED_EVENT,
            )
        )
    ).scalar_one()
    assert audit.actor_user_id == author.user_id
    assert audit.tenant_id == tenant.id
    assert audit.payload["title"] == "SOX 404 — ICFR awareness"


async def test_ingest_tracked_quiz_through_approval_to_publish(db: AsyncSession, sessions) -> None:
    tenant, author, approver = await _seed_actors(db)
    author_client = _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    )
    approver_client = _client(
        sessions,
        tenant_id=tenant.id,
        user_id=approver.user_id,
        roles=frozenset({RoleName.COMPLIANCE_ADMIN}),
    )

    with author_client as c:
        created = c.post("/courses", json={"title": "SOX 404 course"})
        assert created.status_code == 201, created.text
        course_id = created.json()["course_id"]

        payload = _quiz_payload(
            QUIZ_0001,
            course_id=course_id,
            framework="sox",
            clause="section-404",
            citation_ref="frameworks/framework_sox.md#section-404",
        )
        resp = c.post("/content-drafts/quiz", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "draft"
    assert body["framework"] == "sox"
    assert body["verified"] is False
    assert body["course_id"] == course_id
    draft_id = uuid.UUID(body["draft_id"])

    draft = await db.get(ContentDraft, draft_id)
    assert draft is not None
    assert draft.tenant_id == tenant.id
    assert draft.course_id == uuid.UUID(course_id)
    assert draft.status == ContentDraftStatus.DRAFT.value
    assert draft.body == {"quiz": json.loads(QUIZ_0001.read_text(encoding="utf-8"))}
    assert draft.source_citations == [
        {
            "framework": "sox",
            "clause": "section-404",
            "ref": "frameworks/framework_sox.md#section-404",
        }
    ]
    assert draft.gen_engine == GEN_ENGINE
    assert draft.gen_prompt_version == QUIZ_PROMPT_VERSION
    assert draft.gen_provider is None
    assert draft.gen_model is None
    assert draft.generated_by_user_id == author.user_id
    assert draft.package_id is None

    ingest_audit = (
        await db.execute(
            select(AuditLog).where(
                AuditLog.entity_type == "content_draft",
                AuditLog.entity_id == str(draft_id),
                AuditLog.event_type == f"content_draft.{ContentEvent.INGEST_QUIZ.value}",
            )
        )
    ).scalar_one()
    assert ingest_audit.actor_user_id == author.user_id
    assert ingest_audit.payload["question_count"] == 5
    assert ingest_audit.payload["pass_threshold_pct"] == 80
    assert ingest_audit.payload["generated_by_user_id"] == str(author.user_id)

    # submit-for-review by the author
    with author_client as c:
        submitted = c.post(f"/content-drafts/{draft_id}/submit-for-review")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "in_review"

    # approve + publish by a different compliance admin
    with approver_client as c:
        approved = c.post(
            f"/content-drafts/{draft_id}/approve",
            json={"attestation_text": "Questions match SOX 404."},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
        published = c.post(f"/content-drafts/{draft_id}/publish", json={})
    assert published.status_code == 201, published.text
    version_body = published.json()
    assert version_body["version_number"] == 1
    assert version_body["is_active"] is True
    version_id = uuid.UUID(version_body["version_id"])

    db.expire_all()
    version = await db.get(CourseVersion, version_id)
    assert version is not None
    assert version.course_id == uuid.UUID(course_id)
    questions = (
        (await db.execute(select(Question).where(Question.course_version_id == version_id)))
        .scalars()
        .all()
    )
    assert len(questions) == 5
    option_count = (
        await db.execute(
            select(func.count())
            .select_from(AnswerOption)
            .where(AnswerOption.question_id.in_([q.id for q in questions]))
        )
    ).scalar_one()
    assert option_count == 20  # 5 questions x 4 options in the tracked file

    course = await db.get(Course, uuid.UUID(course_id))
    assert course is not None
    assert course.pass_threshold_pct == 80
    # publish must point the course at the version learners actually get —
    # consumer start_quiz/start_view and assignment creation read this column
    assert course.current_version_id == version_id

    refreshed = await db.get(ContentDraft, draft_id)
    assert refreshed is not None
    assert refreshed.status == ContentDraftStatus.PUBLISHED.value
    assert refreshed.published_course_version_id == version_id


async def test_ingests_the_tracked_sox_0003_quiz_too(db: AsyncSession, sessions) -> None:
    tenant, author, _approver = await _seed_actors(db)
    with _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    ) as c:
        created = c.post("/courses", json={"title": "SOX 806 course"})
        assert created.status_code == 201, created.text
        payload = _quiz_payload(
            QUIZ_0003,
            course_id=created.json()["course_id"],
            framework="sox",
            clause="section-806",
            citation_ref="frameworks/framework_sox.md#section-806",
        )
        resp = c.post("/content-drafts/quiz", json=payload)
    assert resp.status_code == 201, resp.text
    draft = await db.get(ContentDraft, uuid.UUID(resp.json()["draft_id"]))
    assert draft is not None
    assert draft.body["quiz"] == json.loads(QUIZ_0003.read_text(encoding="utf-8"))


async def test_unresolved_citation_is_rejected_and_leaves_no_draft(
    db: AsyncSession, sessions
) -> None:
    tenant, author, _approver = await _seed_actors(db)
    with _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    ) as c:
        created = c.post("/courses", json={"title": "SOX 404 course"})
        payload = _quiz_payload(
            QUIZ_0001,
            course_id=created.json()["course_id"],
            framework="sox",
            clause="section-404",
            citation_ref="frameworks/framework_sox.md#section-404",
        )
        payload["quiz"]["questions"][0]["citation"] = "frameworks/framework_sox.md#section-999"
        resp = c.post("/content-drafts/quiz", json=payload)
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert "frameworks/framework_sox.md#section-999" in error["context"]["unresolved"]
    count = (await db.execute(select(func.count()).select_from(ContentDraft))).scalar_one()
    assert count == 0


async def test_course_must_belong_to_callers_tenant(db: AsyncSession, sessions) -> None:
    tenant, author, _approver = await _seed_actors(db)
    other_tenant = Tenant(id=uuid.uuid4(), name="Other", short_code=uuid.uuid4().hex[:12])
    db.add(other_tenant)
    await db.flush()
    other_course = Course(id=uuid.uuid4(), tenant_id=other_tenant.id, title="Other course")
    db.add(other_course)
    await db.commit()

    with _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    ) as c:
        payload = _quiz_payload(
            QUIZ_0001,
            course_id=str(other_course.id),
            framework="sox",
            clause="section-404",
            citation_ref="frameworks/framework_sox.md#section-404",
        )
        resp = c.post("/content-drafts/quiz", json=payload)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_generator_cannot_approve_their_own_ingested_quiz(db: AsyncSession, sessions) -> None:
    tenant, author, _approver = await _seed_actors(db)
    with _client(
        sessions,
        tenant_id=tenant.id,
        user_id=author.user_id,
        roles=frozenset({RoleName.CONTENT_AUTHOR, RoleName.COMPLIANCE_ADMIN}),
    ) as c:
        created = c.post("/courses", json={"title": "SOX 404 course"})
        payload = _quiz_payload(
            QUIZ_0001,
            course_id=created.json()["course_id"],
            framework="sox",
            clause="section-404",
            citation_ref="frameworks/framework_sox.md#section-404",
        )
        ingested = c.post("/content-drafts/quiz", json=payload)
        assert ingested.status_code == 201, ingested.text
        draft_id = ingested.json()["draft_id"]
        submitted = c.post(f"/content-drafts/{draft_id}/submit-for-review")
        assert submitted.status_code == 200, submitted.text
        approved = c.post(
            f"/content-drafts/{draft_id}/approve",
            json={"attestation_text": "Self approval must fail."},
        )
    assert approved.status_code == 409
    assert approved.json()["error"]["code"] == "separation_of_duties"


async def test_lifecycle_commits_on_prod_autoflush_false_session(
    db: AsyncSession, engine: object
) -> None:
    """The prod sessionmaker sets ``autoflush=False``; the lifecycle must commit.

    Regression for the first real prod publish (2026-12-29): with autoflush off
    and no relationship between ``content_draft.published_course_version_id``
    and ``course_version``, the commit-time flush ran the draft UPDATE before
    the course_version INSERT and hit
    ``fk_content_draft_published_course_version_id_course_version``. The default
    test sessionmaker (autoflush=True) masks the ordering by flushing the
    pending INSERT at the first ``session.execute`` inside ``publish_draft``.
    """
    tenant, author, approver = await _seed_actors(db)
    prod_sessions = async_sessionmaker(  # type: ignore[arg-type]
        engine, expire_on_commit=False, autoflush=False
    )

    app = create_app()
    holder: dict[str, Any] = {}

    async def _override_session():
        async with prod_sessions() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    app.dependency_overrides[get_db_session] = _override_session
    app.dependency_overrides[get_principal] = lambda: holder["p"]
    app.dependency_overrides[get_definitions_root] = lambda: DEFINITIONS_ROOT

    with TestClient(app) as c:
        holder["p"] = Principal(
            user_id=author.user_id,
            tenant_id=tenant.id,
            roles=frozenset({RoleName.CONTENT_AUTHOR}),
        )
        created = c.post("/courses", json={"title": "SOX 404 course"})
        assert created.status_code == 201, created.text
        course_id = created.json()["course_id"]

        payload = _quiz_payload(
            QUIZ_0001,
            course_id=course_id,
            framework="sox",
            clause="section-404",
            citation_ref="frameworks/framework_sox.md#section-404",
        )
        resp = c.post("/content-drafts/quiz", json=payload)
        assert resp.status_code == 201, resp.text
        draft_id = resp.json()["draft_id"]

        submitted = c.post(f"/content-drafts/{draft_id}/submit-for-review")
        assert submitted.status_code == 200, submitted.text

        holder["p"] = Principal(
            user_id=approver.user_id,
            tenant_id=tenant.id,
            roles=frozenset({RoleName.COMPLIANCE_ADMIN}),
        )
        approved = c.post(
            f"/content-drafts/{draft_id}/approve",
            json={"attestation_text": "Questions match SOX 404."},
        )
        assert approved.status_code == 200, approved.text

        published = c.post(f"/content-drafts/{draft_id}/publish", json={})
    assert published.status_code == 201, published.text
    body = published.json()
    assert body["version_number"] == 1
    assert body["is_active"] is True
