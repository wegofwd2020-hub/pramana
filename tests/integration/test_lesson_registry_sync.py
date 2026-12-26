"""Lesson-registry sync against a real database.

The YAML specs stay the source of truth; ``sync_lessons`` upserts the
framework/lesson registry rows from the example specs, attaching render
evidence from ``provenance.json`` when present.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pramana.db.models.lesson import Framework, Lesson
from pramana.services.lesson_registry import LessonRegistryError, SyncReport, sync_lessons
from scripts.blender_lesson.spec import load_lesson

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = REPO_ROOT / "scripts" / "blender_lesson" / "examples"
SPEC_0003 = EXAMPLES / "us-sox-0003.yaml"
SPEC_0001 = EXAMPLES / "us-sox-0001.yaml"
SPEC_0003_SHA256 = load_lesson(SPEC_0003)[1]


def _provenance_json(video_sha256: str, *, lesson: str = "US-SOX-0003") -> str:
    return (
        f'{{"lesson": "{lesson}", "spec_sha256": "{SPEC_0003_SHA256}", '
        f'"video_sha256": "{video_sha256}", "rendered_at": "2026-12-25T10:00:00+00:00"}}'
    )


async def _lesson(sessions: async_sessionmaker[AsyncSession], lesson_key: str) -> Lesson:
    async with sessions() as session:
        row = (
            await session.execute(select(Lesson).where(Lesson.lesson_key == lesson_key))
        ).scalar_one()
        await session.refresh(row)
        return row


async def test_sync_registers_the_framework_and_both_example_specs(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    async with sessions() as session:
        report = await sync_lessons(
            session,
            [SPEC_0003, SPEC_0001],
            repo_root=REPO_ROOT,
            out_dir=tmp_path,  # no provenance -> no evidence
        )
    assert report == SyncReport(
        frameworks=2, lessons_created=2, lessons_updated=0, renders_attached=0
    )

    async with sessions() as session:
        framework = (
            await session.execute(select(Framework).where(Framework.key == "sox"))
        ).scalar_one()
        assert framework.citation == "Public Law 107-204"

        approved = await _lesson(sessions, "US-SOX-0003")
        assert approved.version == "2026-12-25.1"
        assert approved.status == "approved"
        assert approved.approved_by == "Kaundinya Labs LLC"
        assert approved.approved_on == date(2026, 12, 24)
        assert approved.video_sha256 is None
        assert approved.rendered_at is None
        assert approved.framework_id == framework.id

        second = await _lesson(sessions, "US-SOX-0001")
        assert second.version == "2026-12-26.1"
        assert second.status == "approved"
        assert second.approved_by == "Kaundinya Labs LLC"
        assert second.approved_on == date(2026, 12, 26)


async def test_sync_is_idempotent(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    specs = [SPEC_0003, SPEC_0001]

    # First sync attaches render evidence for US-SOX-0003.
    video_sha256 = "cd" * 32
    rendered_at = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    rendered_out = tmp_path / "rendered"
    (rendered_out / "US-SOX-0003").mkdir(parents=True)
    (rendered_out / "US-SOX-0003" / "provenance.json").write_text(
        _provenance_json(video_sha256), encoding="utf-8"
    )
    async with sessions() as session:
        await sync_lessons(session, specs, repo_root=REPO_ROOT, out_dir=rendered_out)

    before = await _lesson(sessions, "US-SOX-0003")
    assert before.video_sha256 == video_sha256
    assert before.rendered_at == rendered_at
    snapshot = (
        before.title,
        before.owner,
        before.status,
        before.approved_by,
        before.approved_on,
        before.video_sha256,
        before.rendered_at,
    )

    # Second sync runs with no render present (empty out_dir): it must not
    # duplicate rows, drift field values, or lose the attached evidence.
    empty_out = tmp_path / "empty"
    empty_out.mkdir()
    async with sessions() as session:
        second = await sync_lessons(session, specs, repo_root=REPO_ROOT, out_dir=empty_out)
    assert second.lessons_created == 0
    assert second.renders_attached == 0

    async with sessions() as session:
        framework_count = (
            await session.execute(select(func.count()).select_from(Framework))
        ).scalar_one()
        keys = (
            await session.execute(
                select(Lesson.lesson_key, Lesson.version).order_by(Lesson.lesson_key)
            )
        ).all()
    assert framework_count == 1
    assert set(keys) == {
        ("US-SOX-0001", "2026-12-26.1"),
        ("US-SOX-0003", "2026-12-25.1"),
    }
    assert len(keys) == 2

    after = await _lesson(sessions, "US-SOX-0003")
    assert after.video_sha256 == video_sha256
    assert after.rendered_at == rendered_at
    assert (
        after.title,
        after.owner,
        after.status,
        after.approved_by,
        after.approved_on,
        after.video_sha256,
        after.rendered_at,
    ) == snapshot


async def test_sync_attaches_render_evidence(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    async with sessions() as session:
        await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)

    out = tmp_path / "US-SOX-0003"
    out.mkdir(parents=True, exist_ok=True)
    video_sha256 = "ab" * 32
    rendered_at = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    (out / "provenance.json").write_text(_provenance_json(video_sha256), encoding="utf-8")

    async with sessions() as session:
        report = await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)
    assert report.renders_attached == 1

    row = await _lesson(sessions, "US-SOX-0003")
    assert row.video_sha256 == video_sha256
    assert row.rendered_at == rendered_at


async def test_sync_attaches_lowercase_render_evidence(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    # Regression guard for the canonical render layout: the renderer writes
    # ``out/us-sox-0003/`` (lowercase spec filename) while the lesson id is
    # ``US-SOX-0003``; the evidence must still attach.
    async with sessions() as session:
        await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)

    out = tmp_path / "us-sox-0003"
    out.mkdir(parents=True, exist_ok=True)
    video_sha256 = "ef" * 32
    rendered_at = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    (out / "provenance.json").write_text(_provenance_json(video_sha256), encoding="utf-8")

    async with sessions() as session:
        report = await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)
    assert report.renders_attached == 1

    row = await _lesson(sessions, "US-SOX-0003")
    assert row.video_sha256 == video_sha256
    assert row.rendered_at == rendered_at


async def test_sync_refuses_stale_render_evidence(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    # A provenance rendered from a different spec (same version) must not
    # attach: the DB would otherwise pair the new spec hash with the old video.
    out = tmp_path / "us-sox-0003"
    out.mkdir(parents=True)
    provenance = out / "provenance.json"
    provenance.write_text(
        '{"lesson": "US-SOX-0003", "spec_sha256": "' + "stale" * 13 + '", '
        '"video_sha256": "' + "ab" * 32 + '", "rendered_at": "2026-12-25T10:00:00+00:00"}',
        encoding="utf-8",
    )
    async with sessions() as session:
        with pytest.raises(LessonRegistryError) as excinfo:
            await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)
        await session.rollback()
    message = str(excinfo.value)
    assert str(provenance) in message
    assert "spec_sha256" in message


async def test_sync_rejects_ambiguous_render_dirs(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    # Two casefold-matching dirs (neither the exact id) are ambiguous input:
    # sync must fail loudly naming both, never guess which render to attach.
    first = tmp_path / "US-sox-0003"
    second = tmp_path / "us-SOX-0003"
    for rendered in (first, second):
        rendered.mkdir(parents=True)
        (rendered / "provenance.json").write_text(_provenance_json("ab" * 32), encoding="utf-8")

    async with sessions() as session:
        with pytest.raises(LessonRegistryError) as excinfo:
            await sync_lessons(session, [SPEC_0003], repo_root=REPO_ROOT, out_dir=tmp_path)
        await session.rollback()
    message = str(excinfo.value)
    assert str(first) in message
    assert str(second) in message


async def test_db_refuses_an_approved_lesson_without_an_approver(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        framework = Framework(
            key="sox",
            name="Sarbanes-Oxley Act of 2002",
            citation="Public Law 107-204",
            jurisdiction="United States",
            source="https://www.congress.gov/bill/107th-congress/house-bill/3763",
        )
        session.add(framework)
        await session.flush()

        session.add(
            Lesson(
                lesson_key="US-SOX-9999",
                version="2026-12-25.1",
                framework_id=framework.id,
                clause="docs/frameworks/framework_sox.md#section-806",
                title="Unapproved but claiming approval",
                owner="Kaundinya Labs LLC",
                status="approved",
                approved_by=None,
                approved_on=None,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
