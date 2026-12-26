"""Schema tests for the lesson-registry models (no live Postgres needed)."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, UniqueConstraint

from pramana.db.models.lesson import Framework, Lesson


def test_table_names() -> None:
    assert Framework.__tablename__ == "framework"
    assert Lesson.__tablename__ == "lesson"


def test_framework_columns() -> None:
    cols = set(Framework.__table__.columns.keys())
    assert {
        "id",
        "key",
        "name",
        "citation",
        "jurisdiction",
        "source",
        "created_at",
        "updated_at",
    } <= cols


def test_lesson_columns() -> None:
    cols = set(Lesson.__table__.columns.keys())
    assert {
        "id",
        "lesson_key",
        "version",
        "framework_id",
        "clause",
        "title",
        "owner",
        "status",
        "approved_by",
        "approved_on",
        "spec_sha256",
        "video_sha256",
        "rendered_at",
        "created_at",
        "updated_at",
    } <= cols


def test_lesson_version_history_is_unique_per_lesson() -> None:
    uniques = [c for c in Lesson.__table__.constraints if isinstance(c, UniqueConstraint)]
    assert any(set(c.columns.keys()) == {"lesson_key", "version"} for c in uniques)


def test_lesson_approval_check_is_present() -> None:
    checks = [c.name for c in Lesson.__table__.constraints if isinstance(c, CheckConstraint)]
    assert "ck_lesson_approval_fields" in checks


def test_lesson_framework_fk_points_at_framework() -> None:
    fks = list(Lesson.__table__.c.framework_id.foreign_keys)
    assert len(fks) == 1
    assert isinstance(fks[0].target_fullname, str) and fks[0].target_fullname == "framework.id"
