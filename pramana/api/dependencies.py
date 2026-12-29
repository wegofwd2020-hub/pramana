"""FastAPI dependency providers.

Kept separate from the routers so tests can override individual seams
(``app.dependency_overrides[...]``) without importing route internals.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from pramana.api.schemas import MentibleProgressWebhook
from pramana.config import get_settings
from pramana.db.models.content import ContentDraft
from pramana.db.models.content_request import ContentRequest
from pramana.db.models.course import Course, CourseVersion
from pramana.db.models.identity import RoleName
from pramana.db.session import session_scope
from pramana.domain.consumable_package import SignatureVerifier
from pramana.domain.content_approval import utcnow
from pramana.domain.content_generation import GeneratedQuiz
from pramana.domain.enums import ContentDraftStatus, ContentRequestStatus
from pramana.exceptions import AuthenticationError, AuthorizationError, EntitlementRequiredError
from pramana.services import content_generation, content_requests, content_review, courses
from pramana.services.auth import (
    JwksKeySource,
    OidcJwtVerifier,
    Principal,
    TokenVerifier,
    resolve_principal,
)
from pramana.services.certificate_pdf import PdfRenderer, build_weasyprint_renderer
from pramana.services.consumer.entitlements import has_active_entitlement_for_course
from pramana.services.consumer_library import ingest_consumable_package
from pramana.services.mentible_client import (
    HttpMentibleClient,
    MentibleClient,
    NullMentibleClient,
)
from pramana.services.package_signing import HmacSignatureVerifier
from pramana.services.player import AssetUrlSigner, null_asset_signer

__all__ = [
    "EntitlementChecker",
    "Principal",
    "get_asset_signer",
    "get_content_request_service",
    "get_content_review_service",
    "get_course_service",
    "get_db_session",
    "get_definitions_root",
    "get_entitlement_checker",
    "get_mentible_client",
    "get_mentible_webhook_handler",
    "get_package_ingestor",
    "get_pdf_renderer",
    "get_principal",
    "get_quiz_ingest_service",
    "get_signature_verifier",
    "get_token_verifier",
    "get_webhook_signature_verifier",
    "require_course_entitlement",
]


def get_definitions_root() -> Path:
    """The definitions-library root directory (the "law" picker source)."""
    return Path(get_settings().definitions_root)


def get_mentible_client() -> MentibleClient:
    """The outbound Mentible client, chosen by configuration.

    A real HTTP client when ``mentible_request_url`` is set, else the no-op
    :class:`NullMentibleClient` so commissioning works without Mentible present.
    """
    url = get_settings().mentible_request_url
    return HttpMentibleClient(url) if url else NullMentibleClient()


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped session that commits on success, rolls back on error."""
    async with session_scope() as session:
        yield session


def get_signature_verifier() -> SignatureVerifier:
    """Build the package signature verifier from configured key custody."""
    secret = get_settings().mentible_package_hmac_secret.get_secret_value()
    return HmacSignatureVerifier(secret)


def get_webhook_signature_verifier() -> SignatureVerifier:
    """Build the *webhook* signature verifier (distinct secret from packages)."""
    secret = get_settings().mentible_webhook_hmac_secret.get_secret_value()
    return HmacSignatureVerifier(secret)


def get_pdf_renderer() -> PdfRenderer:
    """The certificate PDF renderer. Overridden in tests with a fake.

    WeasyPrint needs native libraries; keeping it behind a dependency means the
    test suite never imports it.
    """
    return build_weasyprint_renderer()


def get_asset_signer() -> AssetUrlSigner:
    """The player's asset-URL signer. Default: pass-through (no presigning).

    A deployment overrides this with an S3 presigner; kept a seam so the player
    manifest is testable without boto3.
    """
    return null_asset_signer


class PackageIngestor(Protocol):
    """The seam the ingestion route depends on.

    A protocol (not the bare service function) so the HTTP layer can be tested
    independently of the database: tests override :func:`get_package_ingestor`
    with a fake that returns a stub draft or raises a domain exception.
    """

    async def ingest(
        self,
        *,
        manifest: Mapping[str, Any],
        tenant_id: uuid.UUID,
        course_id: uuid.UUID,
    ) -> ContentDraft: ...


class _ServicePackageIngestor:
    """Default ingestor: binds a session + verifier and delegates to the service."""

    def __init__(self, session: AsyncSession, verifier: SignatureVerifier) -> None:
        self._session = session
        self._verifier = verifier

    async def ingest(
        self,
        *,
        manifest: Mapping[str, Any],
        tenant_id: uuid.UUID,
        course_id: uuid.UUID,
    ) -> ContentDraft:
        return await ingest_consumable_package(
            self._session,
            manifest=manifest,
            tenant_id=tenant_id,
            course_id=course_id,
            verifier=self._verifier,
            now=utcnow(),
        )


def get_package_ingestor(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    verifier: Annotated[SignatureVerifier, Depends(get_signature_verifier)],
) -> PackageIngestor:
    """Provide the default database-backed package ingestor."""
    return _ServicePackageIngestor(session, verifier)


# ---------------------------------------------------------------------------
# Authentication — OIDC bearer token → Principal
# ---------------------------------------------------------------------------
async def _httpx_get_json(url: str) -> Mapping[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data: Mapping[str, Any] = resp.json()
        return data


@lru_cache(maxsize=1)
def get_token_verifier() -> TokenVerifier:
    """Build the process-singleton OIDC verifier (JWKS cache persists across requests)."""
    s = get_settings()
    return OidcJwtVerifier(
        issuer=s.sso_issuer_url,
        audience=s.jwt_audience,
        algorithms=[s.jwt_algorithm],
        key_source=JwksKeySource(s.sso_issuer_url, http_get_json=_httpx_get_json),
    )


def _bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization")
    if not header:
        raise AuthenticationError("missing Authorization header")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError("expected an 'Authorization: Bearer <token>' header")
    return token


async def get_principal(
    request: Request,
    verifier: Annotated[TokenVerifier, Depends(get_token_verifier)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Principal:
    """Resolve the authenticated principal from the request's OIDC bearer token.

    Extracts the bearer token, verifies it (signature + ``iss``/``aud``/``exp``)
    against the issuer's JWKS, and maps the ``sub`` claim to a Pramana user.
    """
    token = _bearer_token(request)
    claims = await verifier.verify(token)
    return await resolve_principal(
        session, claims, now=utcnow(), email_claim=get_settings().oidc_email_claim
    )


def require_roles(*names: str) -> Callable[[Principal], Principal]:
    """Build a dependency that admits only principals holding one of ``names``.

    Layered over :func:`get_principal`, so an unauthenticated caller still gets
    401 and one authenticated-but-unauthorised gets 403 (``AuthorizationError``).
    """

    def _require(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
        if not principal.has_any_role(*names):
            raise AuthorizationError(
                "caller lacks a required role",
                context={"required": list(names)},
            )
        return principal

    return _require


#: Roles that may read another user's training records. Managers supervise,
#: compliance admins administer, auditors inspect — everyone else sees only
#: their own record.
STAFF_READ_ROLES = (RoleName.MANAGER, RoleName.COMPLIANCE_ADMIN, RoleName.AUDITOR)


def may_read_others(caller: Principal) -> bool:
    """True if the caller may see training records that are not their own."""
    return caller.has_any_role(*STAFF_READ_ROLES)


def assert_may_read_user(caller: Principal, requested: uuid.UUID | None) -> None:
    """Refuse a caller asking for another user's records without a staff role.

    Naming yourself is always allowed; omitting the filter is handled by the
    caller (list routes narrow the scope to self rather than refusing).
    """
    if requested is None or requested == caller.user_id or may_read_others(caller):
        return
    raise AuthorizationError(
        "caller may not read another user's records",
        context={"required": list(STAFF_READ_ROLES)},
    )


def forbid_cross_user_read(
    caller: Annotated[Principal, Depends(get_principal)],
    user_id: uuid.UUID | None = None,
) -> None:
    """Route dependency: refuse a ``?user_id=`` naming someone else.

    Declared as a dependency rather than checked in the handler so the refusal
    happens before the route opens a database session — an unauthorised caller
    should cost a role lookup, not a query.
    """
    assert_may_read_user(caller, user_id)


# ---------------------------------------------------------------------------
# Content-review service seam
# ---------------------------------------------------------------------------
class ContentReviewService(Protocol):
    """The seam the ``/content-drafts`` routes depend on, so the HTTP layer is
    testable without a database (tests override :func:`get_content_review_service`)."""

    async def list_drafts(
        self,
        *,
        status: ContentDraftStatus | None,
        framework: str | None,
        quarantined: bool,
        page: int,
        page_size: int,
    ) -> tuple[Sequence[ContentDraft], int]: ...

    async def get_draft(self, draft_id: uuid.UUID) -> ContentDraft: ...

    async def submit_for_review(self, draft_id: uuid.UUID) -> ContentDraft: ...

    async def approve(self, draft_id: uuid.UUID, *, attestation_text: str) -> ContentDraft: ...

    async def request_changes(self, draft_id: uuid.UUID, *, notes: str) -> ContentDraft: ...

    async def reject(self, draft_id: uuid.UUID, *, notes: str) -> ContentDraft: ...

    async def publish(self, draft_id: uuid.UUID, *, is_material_change: bool) -> CourseVersion: ...


class _DbContentReviewService:
    """Default review service: binds a session + principal to the service layer."""

    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self._s = session
        self._p = principal

    async def list_drafts(
        self,
        *,
        status: ContentDraftStatus | None,
        framework: str | None,
        quarantined: bool,
        page: int,
        page_size: int,
    ) -> tuple[Sequence[ContentDraft], int]:
        return await content_review.list_drafts(
            self._s,
            tenant_id=self._p.tenant_id,
            status=status,
            framework=framework,
            quarantined=quarantined,
            page=page,
            page_size=page_size,
        )

    async def get_draft(self, draft_id: uuid.UUID) -> ContentDraft:
        return await content_review.get_draft(
            self._s, draft_id=draft_id, tenant_id=self._p.tenant_id
        )

    async def submit_for_review(self, draft_id: uuid.UUID) -> ContentDraft:
        return await content_review.submit_for_review(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            actor_user_id=self._p.user_id,
            now=utcnow(),
        )

    async def approve(self, draft_id: uuid.UUID, *, attestation_text: str) -> ContentDraft:
        return await content_review.approve_draft(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            approver_user_id=self._p.user_id,
            attestation_text=attestation_text,
            now=utcnow(),
        )

    async def request_changes(self, draft_id: uuid.UUID, *, notes: str) -> ContentDraft:
        return await content_review.request_changes(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            actor_user_id=self._p.user_id,
            notes=notes,
            now=utcnow(),
        )

    async def reject(self, draft_id: uuid.UUID, *, notes: str) -> ContentDraft:
        return await content_review.reject_draft(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            actor_user_id=self._p.user_id,
            notes=notes,
            now=utcnow(),
        )

    async def publish(self, draft_id: uuid.UUID, *, is_material_change: bool) -> CourseVersion:
        return await content_review.publish_draft(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            publisher_user_id=self._p.user_id,
            now=utcnow(),
            is_material_change=is_material_change,
        )


def get_content_review_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> ContentReviewService:
    """Provide the default database-backed content-review service."""
    return _DbContentReviewService(session, principal)


# ---------------------------------------------------------------------------
# Quiz-ingestion service seam
# ---------------------------------------------------------------------------
class QuizIngestService(Protocol):
    """The seam ``POST /content-drafts/quiz`` depends on (overridden in tests)."""

    async def ingest_quiz(
        self,
        *,
        course_id: uuid.UUID,
        title: str,
        framework: str,
        clause: str,
        citation_ref: str,
        quiz: GeneratedQuiz,
        provider_id: str | None,
        model: str | None,
    ) -> ContentDraft: ...


class _DbQuizIngestService:
    """Default quiz-ingest service: binds session, principal, and library root."""

    def __init__(self, session: AsyncSession, principal: Principal, definitions_root: Path) -> None:
        self._s = session
        self._p = principal
        self._root = definitions_root

    async def ingest_quiz(
        self,
        *,
        course_id: uuid.UUID,
        title: str,
        framework: str,
        clause: str,
        citation_ref: str,
        quiz: GeneratedQuiz,
        provider_id: str | None,
        model: str | None,
    ) -> ContentDraft:
        return await content_generation.ingest_quiz_draft(
            self._s,
            quiz=quiz,
            tenant_id=self._p.tenant_id,
            course_id=course_id,
            title=title,
            framework=framework,
            clause=clause,
            citation_ref=citation_ref,
            generated_by_user_id=self._p.user_id,
            definitions_root=self._root,
            now=utcnow(),
            provider_id=provider_id,
            model=model,
        )


def get_quiz_ingest_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_principal)],
    definitions_root: Annotated[Path, Depends(get_definitions_root)],
) -> QuizIngestService:
    """Provide the default database-backed quiz-ingest service."""
    return _DbQuizIngestService(session, principal, definitions_root)


# ---------------------------------------------------------------------------
# Course service seam
# ---------------------------------------------------------------------------
class CourseService(Protocol):
    """The seam ``POST /courses`` depends on (overridden in tests)."""

    async def create_course(self, body: Mapping[str, Any]) -> Course: ...


class _DbCourseService:
    """Default course service: binds a session + principal to the service layer."""

    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self._s = session
        self._p = principal

    async def create_course(self, body: Mapping[str, Any]) -> Course:
        return await courses.create_course(
            self._s,
            tenant_id=self._p.tenant_id,
            author_user_id=self._p.user_id,
            title=body["title"],
            description=body.get("description"),
            cooldown_days=body.get("cooldown_days", 365),
            pass_threshold_pct=body.get("pass_threshold_pct", 80),
            framework_tags=body.get("framework_tags", ()),
            topic_tags=body.get("topic_tags", ()),
            now=utcnow(),
        )


def get_course_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> CourseService:
    """Provide the default database-backed course service."""
    return _DbCourseService(session, principal)


# ---------------------------------------------------------------------------
# Content-request (commission) service seam
# ---------------------------------------------------------------------------
class ContentRequestService(Protocol):
    """The seam the ``/content-requests`` + regenerate routes depend on."""

    async def commission(self, body: Mapping[str, Any]) -> ContentRequest: ...

    async def regenerate(
        self, draft_id: uuid.UUID, *, parameter_overrides: Mapping[str, Any] | None
    ) -> ContentRequest: ...

    async def list_requests(
        self,
        *,
        framework: str | None,
        status: ContentRequestStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[Sequence[ContentRequest], int]: ...

    async def get_request(self, request_id: uuid.UUID) -> ContentRequest: ...


class _DbContentRequestService:
    """Default commission service: binds session, principal, library, and client."""

    def __init__(
        self,
        session: AsyncSession,
        principal: Principal,
        definitions_root: Path,
        mentible: MentibleClient,
    ) -> None:
        self._s = session
        self._p = principal
        self._root = definitions_root
        self._mentible = mentible

    async def commission(self, body: Mapping[str, Any]) -> ContentRequest:
        return await content_requests.commission_request(
            self._s,
            body=body,
            tenant_id=self._p.tenant_id,
            requested_by=self._p.user_id,
            definitions_root=self._root,
            mentible=self._mentible,
            now=utcnow(),
        )

    async def regenerate(
        self, draft_id: uuid.UUID, *, parameter_overrides: Mapping[str, Any] | None
    ) -> ContentRequest:
        return await content_requests.regenerate_from_draft(
            self._s,
            draft_id=draft_id,
            tenant_id=self._p.tenant_id,
            requested_by=self._p.user_id,
            parameter_overrides=parameter_overrides,
            definitions_root=self._root,
            mentible=self._mentible,
            now=utcnow(),
        )

    async def list_requests(
        self,
        *,
        framework: str | None,
        status: ContentRequestStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[Sequence[ContentRequest], int]:
        return await content_requests.list_requests(
            self._s,
            tenant_id=self._p.tenant_id,
            framework=framework,
            status=status,
            page=page,
            page_size=page_size,
        )

    async def get_request(self, request_id: uuid.UUID) -> ContentRequest:
        return await content_requests.get_request(
            self._s, request_id=request_id, tenant_id=self._p.tenant_id
        )


def get_content_request_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_principal)],
    definitions_root: Annotated[Path, Depends(get_definitions_root)],
    mentible: Annotated[MentibleClient, Depends(get_mentible_client)],
) -> ContentRequestService:
    """Provide the default database-backed content-request (commission) service."""
    return _DbContentRequestService(session, principal, definitions_root, mentible)


# ---------------------------------------------------------------------------
# Mentible progress webhook seam (inbound, machine-to-machine)
# ---------------------------------------------------------------------------
class MentibleWebhookHandler(Protocol):
    """The seam the progress-webhook route depends on.

    A protocol so the HTTP layer (HMAC verification + parsing) is testable
    without a database. ``handle`` returns ``(applied, resulting_status)`` where
    ``applied`` is ``False`` for a benign no-op (unknown / already-progressed
    request)."""

    async def handle(self, payload: MentibleProgressWebhook) -> tuple[bool, str | None]: ...


class _DbMentibleWebhookHandler:
    """Default handler: dispatches the webhook event to the content-request service."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def handle(self, payload: MentibleProgressWebhook) -> tuple[bool, str | None]:
        if payload.event == "progress":
            cr = await content_requests.mark_generating(
                self._s,
                request_id=payload.request_id,
                tenant_id=payload.tenant_id,
                progress_pct=payload.progress_pct,
                eta=payload.eta,
                now=utcnow(),
            )
        else:  # "failure"
            cr = await content_requests.mark_failed(
                self._s,
                request_id=payload.request_id,
                tenant_id=payload.tenant_id,
                reason=payload.detail,
                now=utcnow(),
            )
        return (cr is not None, cr.status if cr is not None else None)


def get_mentible_webhook_handler(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MentibleWebhookHandler:
    """Provide the default database-backed Mentible webhook handler."""
    return _DbMentibleWebhookHandler(session)


# ---------------------------------------------------------------------------
# Consumer entitlement gate
# ---------------------------------------------------------------------------
EntitlementChecker = Callable[..., Awaitable[bool]]


def get_entitlement_checker() -> EntitlementChecker:
    """Seam: the entitlement predicate. Overridden in tests."""
    return has_active_entitlement_for_course


async def require_course_entitlement(
    course_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_principal)],
    checker: Annotated[EntitlementChecker, Depends(get_entitlement_checker)],
) -> Principal:
    ok = await checker(
        session,
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        course_id=course_id,
        now=utcnow(),
    )
    if not ok:
        raise EntitlementRequiredError(
            "no active entitlement for this lesson", context={"course_id": str(course_id)}
        )
    return principal
