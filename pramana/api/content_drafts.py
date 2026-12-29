"""``/content-drafts`` — the human review & approval gate (US-PLATFORM-0004).

HTTP shell over :mod:`pramana.services.content_review`, which drives the pure
:mod:`pramana.domain.content_approval` state machine. State-machine and
separation-of-duties errors are raised as :class:`~pramana.exceptions.PramanaError`
subclasses and mapped to status codes by :mod:`pramana.api.errors` (invalid
transition / SoD → 409, not found → 404, validation → 422).

``regenerate`` re-issues the draft's Package Request to Mentible (US-PLATFORM-0005)
via the content-requests surface (US-PLATFORM-0003); the returned package arrives
as a new ``package_version`` that supersedes this draft.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from pramana.api.dependencies import (
    ContentRequestService,
    ContentReviewService,
    QuizIngestService,
    get_content_request_service,
    get_content_review_service,
    get_quiz_ingest_service,
    require_roles,
)
from pramana.api.schemas import (
    ApproveRequest,
    ContentDraftDetail,
    ContentDraftOut,
    ContentDraftPage,
    ContentRequestOut,
    CourseVersionOut,
    Pagination,
    PublishRequest,
    QuizIngestRequest,
    RegenerateRequest,
    ReviewNotesRequest,
)
from pramana.db.models.identity import RoleName
from pramana.services.content_review import parse_status

router = APIRouter(prefix="/content-drafts", tags=["ContentDrafts"])

Service = Annotated[ContentReviewService, Depends(get_content_review_service)]
RequestService = Annotated[ContentRequestService, Depends(get_content_request_service)]
QuizIngestor = Annotated[QuizIngestService, Depends(get_quiz_ingest_service)]

# Authorisation. Authoring roles drive a draft up to review; only a compliance
# admin may resolve it. Auditors read the queue — seeing what was approved, and
# by whom, is the point of the review record — but never act on it.
_REVIEW_READ = require_roles(RoleName.CONTENT_AUTHOR, RoleName.COMPLIANCE_ADMIN, RoleName.AUDITOR)
_AUTHORING = require_roles(RoleName.CONTENT_AUTHOR, RoleName.COMPLIANCE_ADMIN)
_APPROVING = require_roles(RoleName.COMPLIANCE_ADMIN)


@router.get(
    "",
    response_model=ContentDraftPage,
    summary="List content drafts (review queue)",
    dependencies=[Depends(_REVIEW_READ)],
)
async def list_content_drafts(
    service: Service,
    status_: Annotated[str | None, Query(alias="status")] = None,
    framework: str | None = None,
    quarantined: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ContentDraftPage:
    parsed = parse_status(status_) if status_ is not None else None
    items, total = await service.list_drafts(
        status=parsed,
        framework=framework,
        quarantined=quarantined,
        page=page,
        page_size=page_size,
    )
    return ContentDraftPage(
        items=[ContentDraftOut.of(d) for d in items],
        pagination=Pagination(page=page, page_size=page_size, total=total),
    )


@router.post(
    "/quiz",
    status_code=status.HTTP_201_CREATED,
    response_model=ContentDraftOut,
    summary="Ingest a validated quiz payload as a draft",
    dependencies=[Depends(_AUTHORING)],
)
async def ingest_quiz(body: QuizIngestRequest, service: QuizIngestor) -> ContentDraftOut:
    """Land a reviewed quiz artifact as a ``DRAFT`` for the normal review gate."""
    draft = await service.ingest_quiz(
        course_id=body.course_id,
        title=body.title,
        framework=body.framework,
        clause=body.clause,
        citation_ref=body.citation_ref,
        quiz=body.quiz,
        provider_id=body.provider,
        model=body.model,
    )
    return ContentDraftOut.of(draft)


@router.get(
    "/{draft_id}",
    response_model=ContentDraftDetail,
    summary="Get a draft for review (preview payload)",
    dependencies=[Depends(_REVIEW_READ)],
)
async def get_content_draft(draft_id: uuid.UUID, service: Service) -> ContentDraftDetail:
    return ContentDraftDetail.of(await service.get_draft(draft_id))


@router.post(
    "/{draft_id}/submit-for-review",
    response_model=ContentDraftOut,
    summary="Open a draft for review",
    dependencies=[Depends(_AUTHORING)],
)
async def submit_for_review(draft_id: uuid.UUID, service: Service) -> ContentDraftOut:
    return ContentDraftOut.of(await service.submit_for_review(draft_id))


@router.post(
    "/{draft_id}/approve",
    response_model=ContentDraftOut,
    summary="Approve a draft (attestation + separation of duties)",
    dependencies=[Depends(_APPROVING)],
)
async def approve(draft_id: uuid.UUID, body: ApproveRequest, service: Service) -> ContentDraftOut:
    return ContentDraftOut.of(
        await service.approve(draft_id, attestation_text=body.attestation_text)
    )


@router.post(
    "/{draft_id}/request-changes",
    response_model=ContentDraftOut,
    summary="Request changes on a draft",
    dependencies=[Depends(_APPROVING)],
)
async def request_changes(
    draft_id: uuid.UUID, body: ReviewNotesRequest, service: Service
) -> ContentDraftOut:
    return ContentDraftOut.of(await service.request_changes(draft_id, notes=body.notes))


@router.post(
    "/{draft_id}/reject",
    response_model=ContentDraftOut,
    summary="Reject a draft (terminal)",
    dependencies=[Depends(_APPROVING)],
)
async def reject(
    draft_id: uuid.UUID, body: ReviewNotesRequest, service: Service
) -> ContentDraftOut:
    return ContentDraftOut.of(await service.reject(draft_id, notes=body.notes))


@router.post(
    "/{draft_id}/publish",
    status_code=status.HTTP_201_CREATED,
    response_model=CourseVersionOut,
    summary="Publish an approved draft to an immutable course version",
    dependencies=[Depends(_APPROVING)],
)
async def publish(
    draft_id: uuid.UUID, service: Service, body: PublishRequest | None = None
) -> CourseVersionOut:
    body = body or PublishRequest()
    cv = await service.publish(draft_id, is_material_change=body.is_material_change)
    return CourseVersionOut.of(cv)


@router.post(
    "/{draft_id}/regenerate",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ContentRequestOut,
    summary="Regenerate a draft with updated parameters",
    dependencies=[Depends(_AUTHORING)],
)
async def regenerate(
    draft_id: uuid.UUID,
    requests: RequestService,
    body: RegenerateRequest | None = None,
) -> ContentRequestOut:
    body = body or RegenerateRequest()
    cr = await requests.regenerate(draft_id, parameter_overrides=body.parameter_overrides)
    return ContentRequestOut.of(cr)
