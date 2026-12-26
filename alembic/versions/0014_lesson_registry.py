"""Register lesson governance metadata: frameworks and lesson versions.

Every lesson carries mandatory governance metadata — version, owner, and
the gate-1 approval — in its YAML spec, and the spec stays the truth:
approvals ride PRs. But "which lessons exist, at what version, approved by
whom, rendered when" is a question nobody can answer by grepping specs, so
this adds the queryable record: a ``framework`` table for the governance-law
sources lessons cite, and a ``lesson`` table holding one row per
(lesson, version) with its approval and render evidence. A later sync
command populates both from the tracked specs and framework-doc headers.

The approval coupling is enforced here as well as in the spec schema: an
approved lesson must name its approver and date, a draft must name neither,
and any other status fails both branches of the CHECK.

Revision ID: 0014_lesson_registry
Revises: 0013_video_generated_by
Create Date: 2026-12-25 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision: str = "0014_lesson_registry"
down_revision: str | None = "0013_video_generated_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "framework",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("key", sa.String(50), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("citation", sa.String(200), nullable=False),
        sa.Column("jurisdiction", sa.String(100), nullable=False),
        sa.Column("source", sa.String(500), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("key", name="uq_framework_key"),
    )

    op.create_table(
        "lesson",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("lesson_key", sa.String(50), nullable=False),
        sa.Column("version", sa.String(20), nullable=False),
        sa.Column("framework_id", PG_UUID(as_uuid=True), nullable=False),
        sa.Column("clause", sa.Text(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("owner", sa.String(120), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("approved_by", sa.String(120), nullable=True),
        sa.Column("approved_on", sa.Date(), nullable=True),
        sa.Column("spec_sha256", sa.String(64), nullable=True),
        sa.Column("video_sha256", sa.String(64), nullable=True),
        sa.Column("rendered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    # None: the metadata naming convention generates the FK name.
    op.create_foreign_key(
        None,
        "lesson",
        "framework",
        ["framework_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint("uq_lesson_key_version", "lesson", ["lesson_key", "version"])
    # SUFFIX ONLY — the convention prefixes ck_lesson_.
    op.create_check_constraint(
        "approval_fields",
        "lesson",
        "(status = 'approved' AND approved_by IS NOT NULL AND approved_on IS NOT NULL)"
        " OR (status = 'draft' AND approved_by IS NULL AND approved_on IS NULL)",
    )


def downgrade() -> None:
    op.drop_table("lesson")
    op.drop_table("framework")
