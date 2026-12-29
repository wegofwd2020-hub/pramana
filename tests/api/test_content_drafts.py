"""HTTP-layer tests for the /content-drafts review queue.

The review-service seam is overridden, so these exercise routing, schema
validation, and exception -> status-code mapping without a database.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from fastapi.testclient import TestClient

from pramana.api.app import create_app
from pramana.api.dependencies import get_content_review_service, get_principal
from pramana.db.models.content import ContentDraft
from pramana.db.models.course import CourseVersion
from pramana.db.models.identity import RoleName
from pramana.exceptions import (
    InvalidStateTransitionError,
    NotFoundError,
    SeparationOfDutiesError,
)
from pramana.services.auth import Principal


def make_draft(status: str = "received") -> ContentDraft:
    d = ContentDraft(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        course_id=uuid.uuid4(),
        status=status,
        title="FCPA Anti-Bribery",
        body={"modules": [{"heading": "x"}], "quiz": {"questions": [1]}},
        source_citations=[{"framework": "fcpa", "clause": "anti-bribery"}],
        package_id=uuid.uuid4(),
        package_version=1,
    )
    d.gen_engine = "mentible"
    d.review_notes = None
    return d


class FakeService:
    def __init__(self, *, draft=None, items=None, total=0, cv=None, raises=None):
        self.draft = draft or make_draft()
        self.items = items if items is not None else [self.draft]
        self.total = total
        self.cv = cv
        self.raises = raises

    def _maybe_raise(self):
        if self.raises is not None:
            raise self.raises

    async def list_drafts(self, **kw):
        self._maybe_raise()
        return self.items, self.total

    async def get_draft(self, draft_id):
        self._maybe_raise()
        return self.draft

    async def submit_for_review(self, draft_id):
        self._maybe_raise()
        return self.draft

    async def approve(self, draft_id, *, attestation_text):
        self._maybe_raise()
        return self.draft

    async def request_changes(self, draft_id, *, notes):
        self._maybe_raise()
        return self.draft

    async def reject(self, draft_id, *, notes):
        self._maybe_raise()
        return self.draft

    async def publish(self, draft_id, *, is_material_change):
        self._maybe_raise()
        return self.cv


def client(service: FakeService) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_content_review_service] = lambda: service
    # A compliance admin holds every role this router gates on, so these tests
    # stay about routing and status mapping. Authorization itself is covered in
    # tests/api/test_rbac.py.
    app.dependency_overrides[get_principal] = lambda: Principal(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        roles=frozenset({RoleName.COMPLIANCE_ADMIN}),
    )
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_list_queue() -> None:
    draft = make_draft("in_review")
    c = next(client(FakeService(draft=draft, items=[draft], total=1)))
    resp = c.get("/content-drafts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["pagination"]["total"] == 1
    assert body["items"][0]["status"] == "in_review"
    assert body["items"][0]["framework"] == "fcpa"
    assert body["items"][0]["verified"] is True


def test_list_rejects_bad_status() -> None:
    c = next(client(FakeService()))
    resp = c.get("/content-drafts", params={"status": "bogus"})
    assert resp.status_code == 409  # InvalidStateTransitionError


def test_get_draft_detail() -> None:
    draft = make_draft("in_review")
    c = next(client(FakeService(draft=draft)))
    resp = c.get(f"/content-drafts/{draft.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["modules"] == draft.body["modules"]
    assert body["provenance"]["engine"] == "mentible"


def test_get_draft_404() -> None:
    c = next(client(FakeService(raises=NotFoundError("nope"))))
    resp = c.get(f"/content-drafts/{uuid.uuid4()}")
    assert resp.status_code == 404


def test_submit_for_review() -> None:
    c = next(client(FakeService(draft=make_draft("in_review"))))
    resp = c.post(f"/content-drafts/{uuid.uuid4()}/submit-for-review")
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_review"


def test_approve() -> None:
    c = next(client(FakeService(draft=make_draft("approved"))))
    resp = c.post(
        f"/content-drafts/{uuid.uuid4()}/approve",
        json={"attestation_text": "I attest this is accurate."},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"


def test_approve_separation_of_duties_is_409() -> None:
    c = next(client(FakeService(raises=SeparationOfDutiesError("approver == generator"))))
    resp = c.post(
        f"/content-drafts/{uuid.uuid4()}/approve",
        json={"attestation_text": "x"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "separation_of_duties"


def test_approve_requires_attestation() -> None:
    c = next(client(FakeService()))
    resp = c.post(f"/content-drafts/{uuid.uuid4()}/approve", json={})
    assert resp.status_code == 422  # missing attestation_text


def test_request_changes() -> None:
    c = next(client(FakeService(draft=make_draft("draft"))))
    resp = c.post(
        f"/content-drafts/{uuid.uuid4()}/request-changes",
        json={"notes": "Fix the citation."},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "draft"


def test_reject() -> None:
    c = next(client(FakeService(draft=make_draft("rejected"))))
    resp = c.post(f"/content-drafts/{uuid.uuid4()}/reject", json={"notes": "Inaccurate."})
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"


def test_invalid_transition_is_409() -> None:
    c = next(client(FakeService(raises=InvalidStateTransitionError("not in review"))))
    resp = c.post(f"/content-drafts/{uuid.uuid4()}/reject", json={"notes": "x"})
    assert resp.status_code == 409


def test_publish_returns_course_version() -> None:
    cv = CourseVersion(id=uuid.uuid4(), course_id=uuid.uuid4(), version_number=1, is_active=True)
    c = next(client(FakeService(cv=cv)))
    resp = c.post(f"/content-drafts/{uuid.uuid4()}/publish", json={})
    assert resp.status_code == 201
    body = resp.json()
    assert body["version_number"] == 1
    assert body["is_active"] is True


# ---------------------------------------------------------------------------
# Quiz ingestion (POST /content-drafts/quiz)
# ---------------------------------------------------------------------------
def make_quiz_draft() -> ContentDraft:
    d = ContentDraft(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        course_id=uuid.uuid4(),
        status="draft",
        title="SOX 404 quiz",
        body={"quiz": {"pass_threshold_pct": 80, "questions": []}},
        source_citations=[
            {
                "framework": "sox",
                "clause": "section-404",
                "ref": "frameworks/framework_sox.md#section-404",
            }
        ],
    )
    d.package_id = None
    d.package_version = None
    d.gen_engine = "pramana"
    d.review_notes = None
    return d


def quiz_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "course_id": str(uuid.uuid4()),
        "title": "SOX 404 quiz",
        "framework": "sox",
        "clause": "section-404",
        "citation_ref": "frameworks/framework_sox.md#section-404",
        "quiz": {
            "pass_threshold_pct": 80,
            "questions": [
                {
                    "prompt": "What must management assess under SOX 404?",
                    "options": ["Internal control over financial reporting", "Revenue"],
                    "answer_index": 0,
                    "citation": "frameworks/framework_sox.md#section-404",
                }
            ],
        },
    }
    body.update(overrides)
    return body


class FakeQuizIngestService:
    def __init__(self, *, draft: ContentDraft | None = None, raises: Exception | None = None):
        self.draft = draft or make_quiz_draft()
        self.raises = raises
        self.calls: list[dict[str, object]] = []

    async def ingest_quiz(self, **kwargs):
        self.calls.append(kwargs)
        if self.raises is not None:
            raise self.raises
        return self.draft


def quiz_client(service: FakeQuizIngestService) -> Iterator[TestClient]:
    from pramana.api.dependencies import get_quiz_ingest_service

    app = create_app()
    app.dependency_overrides[get_quiz_ingest_service] = lambda: service
    app.dependency_overrides[get_principal] = lambda: Principal(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    )
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_ingest_quiz_returns_201_draft() -> None:
    draft = make_quiz_draft()
    service = FakeQuizIngestService(draft=draft)
    c = next(quiz_client(service))
    resp = c.post("/content-drafts/quiz", json=quiz_body(provider="anthropic", model="m"))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["draft_id"] == str(draft.id)
    assert body["status"] == "draft"
    assert body["framework"] == "sox"
    assert body["verified"] is False
    assert body["course_id"] == str(draft.course_id)
    assert service.calls[0]["provider_id"] == "anthropic"
    assert service.calls[0]["model"] == "m"
    assert service.calls[0]["quiz"] is not None


def test_ingest_quiz_unresolved_citation_is_422() -> None:
    from pramana.exceptions import ValidationError

    service = FakeQuizIngestService(raises=ValidationError("bad citation"))
    c = next(quiz_client(service))
    resp = c.post("/content-drafts/quiz", json=quiz_body())
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_ingest_quiz_missing_course_is_404() -> None:
    service = FakeQuizIngestService(raises=NotFoundError("course not found in tenant"))
    c = next(quiz_client(service))
    resp = c.post("/content-drafts/quiz", json=quiz_body())
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_ingest_quiz_malformed_quiz_is_422() -> None:
    service = FakeQuizIngestService()
    c = next(quiz_client(service))
    bad = quiz_body()
    quiz = dict(bad["quiz"])  # type: ignore[arg-type]
    quiz["questions"] = [
        {
            "prompt": "Q?",
            "options": ["a", "b"],
            "answer_index": 9,
            "citation": "frameworks/framework_sox.md#section-404",
        }
    ]
    bad["quiz"] = quiz
    resp = c.post("/content-drafts/quiz", json=bad)
    assert resp.status_code == 422
    assert service.calls == []


def test_ingest_quiz_rejects_extra_fields() -> None:
    service = FakeQuizIngestService()
    c = next(quiz_client(service))
    resp = c.post(
        "/content-drafts/quiz",
        json=quiz_body(tenant_id=str(uuid.uuid4())),
    )
    assert resp.status_code == 422
    assert service.calls == []


def test_regenerate_returns_202_content_request() -> None:
    from pramana.api.dependencies import get_content_request_service
    from pramana.db.models.content_request import ContentRequest

    cr = ContentRequest(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        framework="fcpa",
        title="t",
        status="requested",
        requested_by=uuid.uuid4(),
        spec={},
    )
    cr.course_id = cr.package_id = cr.draft_id = None

    class FakeRequests:
        async def regenerate(self, draft_id, *, parameter_overrides):
            return cr

    app = create_app()
    app.dependency_overrides[get_content_request_service] = lambda: FakeRequests()
    app.dependency_overrides[get_principal] = lambda: Principal(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        roles=frozenset({RoleName.CONTENT_AUTHOR}),
    )
    with TestClient(app) as c:
        resp = c.post(
            f"/content-drafts/{uuid.uuid4()}/regenerate",
            json={"parameter_overrides": {"title": "New"}},
        )
    app.dependency_overrides.clear()
    assert resp.status_code == 202
    assert resp.json()["request_id"] == str(cr.id)
