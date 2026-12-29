"""HTTP-layer tests for ``POST /courses`` (minimal course creation).

The course-service seam is overridden, so these exercise routing, schema
validation, and response shaping without a database.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from pramana.api.app import create_app
from pramana.api.dependencies import get_course_service, get_principal
from pramana.db.models.course import Course
from pramana.db.models.identity import RoleName
from pramana.services.auth import Principal

TENANT = uuid.uuid4()
CALLER = uuid.uuid4()


def make_course(*, title: str = "SOX 404 — ICFR awareness") -> Course:
    course = Course(
        id=uuid.uuid4(),
        tenant_id=TENANT,
        author_user_id=CALLER,
        title=title,
        description="Controls training",
        cooldown_days=365,
        pass_threshold_pct=80,
        framework_tags=["sox"],
        topic_tags=["sox.404"],
        current_version_id=None,
        created_at=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
    )
    course.archived_at = None
    return course


class FakeCourseService:
    def __init__(self, *, course: Course | None = None) -> None:
        self.course = course or make_course()
        self.calls: list[dict[str, object]] = []

    async def create_course(self, body):
        self.calls.append(dict(body))
        return self.course


def client(service: FakeCourseService) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_course_service] = lambda: service
    app.dependency_overrides[get_principal] = lambda: Principal(
        user_id=CALLER,
        tenant_id=TENANT,
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    )
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_create_course_returns_201_course() -> None:
    course = make_course()
    service = FakeCourseService(course=course)
    c = next(client(service))
    resp = c.post(
        "/courses",
        json={
            "title": course.title,
            "description": "Controls training",
            "framework_tags": ["sox"],
            "topic_tags": ["sox.404"],
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["course_id"] == str(course.id)
    assert body["title"] == course.title
    assert body["framework_tags"] == ["sox"]
    assert body["topic_tags"] == ["sox.404"]
    assert body["cooldown_days"] == 365
    assert body["pass_threshold_pct"] == 80
    assert body["archived"] is False
    assert body["archived_at"] is None
    assert service.calls[0]["title"] == course.title
    # Defaults are applied by the schema before reaching the service.
    assert service.calls[0]["cooldown_days"] == 365
    assert service.calls[0]["pass_threshold_pct"] == 80


def test_create_course_requires_title() -> None:
    c = next(client(FakeCourseService()))
    resp = c.post("/courses", json={})
    assert resp.status_code == 422


def test_create_course_rejects_extra_fields() -> None:
    c = next(client(FakeCourseService()))
    resp = c.post("/courses", json={"title": "x", "tenant_id": str(uuid.uuid4())})
    assert resp.status_code == 422


def test_create_course_rejects_out_of_range_threshold() -> None:
    c = next(client(FakeCourseService()))
    resp = c.post("/courses", json={"title": "x", "pass_threshold_pct": 101})
    assert resp.status_code == 422
