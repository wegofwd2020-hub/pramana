"""Lesson-registry ORM models.

Tables:

- :class:`Framework` — a governance-law source (e.g. SOX), keyed by a short
  slug such as ``"sox"``; the framework doc header is its source of truth.
- :class:`Lesson` — one versioned lesson spec's governance metadata:
  version, owner, gate-1 approval, and (when rendered) render evidence.
  The YAML spec stays the truth; this table is the queryable registry
  rebuilt from specs plus renders by the sync command.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from pramana.db.base import Base
from pramana.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

__all__ = ["Framework", "Lesson"]


class Framework(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A governance-law source a lesson cites, e.g. SOX."""

    __tablename__ = "framework"

    key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)  # e.g. "sox"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    citation: Mapped[str] = mapped_column(String(200), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(500), nullable=False)  # URL or path


class Lesson(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One versioned lesson spec's governance metadata and render evidence.

    ``status`` is ``draft`` or ``approved``; an approved lesson must record
    who approved it and when, and a draft must record neither — enforced by
    the ``approval_fields`` CHECK (the naming convention prefixes
    ``ck_lesson_``).
    """

    __tablename__ = "lesson"

    lesson_key: Mapped[str] = mapped_column(String(50), nullable=False)  # spec id, e.g. US-SOX-0003
    version: Mapped[str] = mapped_column(String(20), nullable=False)
    framework_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("framework.id", ondelete="RESTRICT"), nullable=False
    )
    clause: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    owner: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # draft | approved
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    spec_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    video_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rendered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("lesson_key", "version", name="uq_lesson_key_version"),
        CheckConstraint(
            "(status = 'approved' AND approved_by IS NOT NULL AND approved_on IS NOT NULL)"
            " OR (status = 'draft' AND approved_by IS NULL AND approved_on IS NULL)",
            name="approval_fields",
        ),
    )
