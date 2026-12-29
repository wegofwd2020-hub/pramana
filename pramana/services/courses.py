"""Course administration — the minimal create path used by quiz ingestion.

Courses are the mutable metadata shell a content draft hangs off
(``content_draft.course_id`` is NOT NULL) and that a published
:class:`~pramana.db.models.course.CourseVersion` belongs to. Until now nothing
in the HTTP surface could create one, which left a fresh deployment unable to
ingest any content at all. This module holds the create service; the route in
:mod:`pramana.api.courses` is a thin shell over it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from pramana.db.models.course import Course
from pramana.services.audit import append_audit

CREATED_EVENT = "course.created"


async def create_course(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    author_user_id: uuid.UUID,
    title: str,
    now: datetime,
    description: str | None = None,
    cooldown_days: int = 365,
    pass_threshold_pct: int = 80,
    framework_tags: Sequence[str] = (),
    topic_tags: Sequence[str] = (),
) -> Course:
    """Insert a course in the caller's tenant and append its audit entry.

    The caller owns the transaction (commit/rollback); this flushes so the
    server-assigned timestamps and the audit ``entity_id`` are available.
    """
    course = Course(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        author_user_id=author_user_id,
        title=title,
        description=description,
        cooldown_days=cooldown_days,
        pass_threshold_pct=pass_threshold_pct,
        framework_tags=list(framework_tags),
        topic_tags=list(topic_tags),
    )
    session.add(course)
    await session.flush()

    await append_audit(
        session,
        tenant_id=tenant_id,
        actor_user_id=author_user_id,
        entity_type="course",
        entity_id=str(course.id),
        event_type=CREATED_EVENT,
        payload={
            "title": title,
            "pass_threshold_pct": pass_threshold_pct,
            "cooldown_days": cooldown_days,
            "framework_tags": list(framework_tags),
            "topic_tags": list(topic_tags),
        },
        occurred_at=now,
    )
    return course
