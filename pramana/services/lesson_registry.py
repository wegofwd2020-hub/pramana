"""Framework-doc headers and the lesson registry's parse and sync layers.

The YAML spec remains the source of truth; this module parses the governance
metadata that lives in the framework doc headers (``docs/frameworks/*.md``)
and syncs parsed specs and headers into the registry tables.

Running the sync requires the repo root on ``sys.path`` (it imports
``scripts.blender_lesson.spec``), so invoke it from the repo root — see
``python -m pramana.cli lessons sync``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pramana.db.models.lesson import Framework as FrameworkRow
from pramana.db.models.lesson import Lesson as LessonRow
from scripts.blender_lesson.spec import SpecError, load_lesson


class LessonRegistryError(Exception):
    """A framework doc or lesson spec cannot be read into the registry."""


@dataclass(frozen=True)
class FrameworkHeader:
    name: str
    citation: str
    jurisdiction: str
    source: str


@dataclass(frozen=True)
class RenderEvidence:
    video_sha256: str
    rendered_at: datetime


@dataclass(frozen=True)
class SyncReport:
    frameworks: int = 0
    lessons_created: int = 0
    lessons_updated: int = 0
    renders_attached: int = 0


_REQUIRED_HEADER_KEYS = ("Framework", "Citation", "Jurisdiction", "Source")

_HEADER_LINE = re.compile(r"^\*\*(.+?):\*\* (.+)$", flags=re.MULTILINE)


def parse_framework_header(text: str, *, source: str = "<text>") -> FrameworkHeader:
    """Parse the bold header lines of a framework doc into a :class:`FrameworkHeader`.

    Raises :class:`LessonRegistryError` naming ``source`` and the first required
    key that is missing.
    """
    header = dict(_HEADER_LINE.findall(text))
    for key in _REQUIRED_HEADER_KEYS:
        if key not in header:
            raise LessonRegistryError(
                f"{source}: framework header is missing {key!r}; expected '**{key}:** value'"
            )
    return FrameworkHeader(
        name=header["Framework"],
        citation=header["Citation"],
        jurisdiction=header["Jurisdiction"],
        source=header["Source"],
    )


def framework_key(clause: str) -> str:
    """Derive the registry key (``sox``) from a clause path or anchor."""
    return Path(clause.split("#", 1)[0]).stem.removeprefix("framework_")


def load_framework_header(repo_root: Path, clause: str) -> tuple[str, FrameworkHeader]:
    """Read the framework doc a lesson's ``clause`` points at and parse its header."""
    key = framework_key(clause)
    doc_path = repo_root / clause.split("#", 1)[0]
    try:
        text = doc_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LessonRegistryError(f"{doc_path}: cannot read framework doc: {exc}") from exc
    return key, parse_framework_header(text, source=str(doc_path))


def _resolve_render_evidence_dir(out_dir: Path, lesson_id: str) -> Path | None:
    """Resolve the render output directory for ``lesson_id`` under ``out_dir``.

    The renderer writes to the lowercase spec filename (``us-sox-0003``) while
    lesson ids are uppercase (``US-SOX-0003``), so resolution is case-tolerant:
    an exact ``<out_dir>/<lesson_id>`` match wins; otherwise the subdirectories
    of ``out_dir`` are scanned for casefold matches. Two casefold matches are
    ambiguous input and raise :class:`LessonRegistryError` naming them rather
    than guessing. No match yields ``None`` (never rendered).
    """
    exact = out_dir / lesson_id
    if exact.is_dir():
        return exact
    if not out_dir.is_dir():
        return None
    folded = lesson_id.casefold()
    matches = sorted(
        entry for entry in out_dir.iterdir() if entry.is_dir() and entry.name.casefold() == folded
    )
    if len(matches) > 1:
        named = ", ".join(str(match) for match in matches)
        raise LessonRegistryError(
            f"{out_dir}: ambiguous render evidence directories for lesson {lesson_id!r}: {named}"
        )
    return matches[0] if matches else None


def load_render_evidence(
    out_dir: Path,
    lesson_id: str,
    *,
    expected_spec_sha256: str | None = None,
) -> RenderEvidence | None:
    """Read ``<out_dir>/<lesson_id>/provenance.json`` render evidence, if rendered.

    The evidence directory is resolved case-tolerantly (see
    :func:`_resolve_render_evidence_dir`): the renderer's lowercase output
    directory attaches to the uppercase lesson id. A lesson that has never
    been rendered has no provenance file and yields ``None``; a
    present-but-unreadable file is a :class:`LessonRegistryError`.

    When the file carries a ``lesson`` key it must match ``lesson_id``, and
    when it carries ``spec_sha256`` it must match ``expected_spec_sha256``
    (when given) — otherwise the render predates the current spec and
    attaching it would pair the new spec hash with a stale video hash.
    Keys absent from legacy provenance files are not checkable and allowed.
    """
    evidence_dir = _resolve_render_evidence_dir(out_dir, lesson_id)
    if evidence_dir is None:
        return None
    path = evidence_dir / "provenance.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LessonRegistryError(f"{path}: cannot read provenance: {exc}") from exc
    if not isinstance(data, dict):
        raise LessonRegistryError(f"{path}: provenance is not a JSON object")
    if "lesson" in data and data["lesson"] != lesson_id:
        raise LessonRegistryError(
            f"{path}: provenance lesson {data['lesson']!r} does not match "
            f"spec lesson {lesson_id!r}; refusing to attach stale render evidence"
        )
    if (
        expected_spec_sha256 is not None
        and "spec_sha256" in data
        and data["spec_sha256"] != expected_spec_sha256
    ):
        raise LessonRegistryError(
            f"{path}: provenance spec_sha256 {data['spec_sha256']!r} does not match "
            f"the current spec {expected_spec_sha256!r}; refusing to attach stale "
            "render evidence (re-render the lesson)"
        )
    video_sha256 = data.get("video_sha256")
    if not isinstance(video_sha256, str):
        raise LessonRegistryError(f"{path}: provenance is missing a string 'video_sha256'")
    rendered_at_raw = data.get("rendered_at")
    if not isinstance(rendered_at_raw, str):
        raise LessonRegistryError(f"{path}: provenance is missing a string 'rendered_at'")
    try:
        rendered_at = datetime.fromisoformat(rendered_at_raw)
    except ValueError as exc:
        raise LessonRegistryError(
            f"{path}: provenance 'rendered_at' is not a timestamp: {exc}"
        ) from exc
    return RenderEvidence(video_sha256=video_sha256, rendered_at=rendered_at)


async def sync_lessons(
    session: AsyncSession,
    spec_paths: Sequence[Path],
    repo_root: Path,
    out_dir: Path,
) -> SyncReport:
    """Upsert every spec (and its framework header) into the registry tables.

    Flushes per spec and commits once at the end. ``frameworks`` counts rows
    touched (one per spec processed); a re-sync rewrites the same values, so
    row counts are unchanged and no render evidence is lost.
    """
    frameworks = 0
    lessons_created = 0
    lessons_updated = 0
    renders_attached = 0

    for path in spec_paths:
        try:
            lesson, spec_sha256 = load_lesson(path)
        except SpecError as exc:
            raise LessonRegistryError(str(exc)) from exc

        # Load (and identity-check) evidence before mutating any rows, so a
        # stale render fails the sync without touching the registry.
        evidence = load_render_evidence(out_dir, lesson.id, expected_spec_sha256=spec_sha256)

        key, header = load_framework_header(repo_root, lesson.clause)
        framework = (
            await session.execute(select(FrameworkRow).where(FrameworkRow.key == key))
        ).scalar_one_or_none()
        if framework is None:
            framework = FrameworkRow(
                key=key,
                name=header.name,
                citation=header.citation,
                jurisdiction=header.jurisdiction,
                source=header.source,
            )
            session.add(framework)
        else:
            framework.name = header.name
            framework.citation = header.citation
            framework.jurisdiction = header.jurisdiction
            framework.source = header.source
        frameworks += 1
        await session.flush()

        row = (
            await session.execute(
                select(LessonRow).where(
                    LessonRow.lesson_key == lesson.id,
                    LessonRow.version == lesson.version,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            session.add(
                LessonRow(
                    lesson_key=lesson.id,
                    version=lesson.version,
                    framework_id=framework.id,
                    clause=lesson.clause,
                    title=lesson.title,
                    owner=lesson.owner,
                    status=lesson.status,
                    approved_by=lesson.approved_by,
                    approved_on=lesson.approved_on,
                    spec_sha256=spec_sha256,
                    video_sha256=evidence.video_sha256 if evidence else None,
                    rendered_at=evidence.rendered_at if evidence else None,
                )
            )
            lessons_created += 1
        else:
            row.clause = lesson.clause
            row.title = lesson.title
            row.owner = lesson.owner
            row.status = lesson.status
            row.approved_by = lesson.approved_by
            row.approved_on = lesson.approved_on
            row.framework_id = framework.id
            row.spec_sha256 = spec_sha256
            if evidence is not None and (
                evidence.video_sha256 != row.video_sha256 or evidence.rendered_at != row.rendered_at
            ):
                row.video_sha256 = evidence.video_sha256
                row.rendered_at = evidence.rendered_at
                renders_attached += 1
            lessons_updated += 1
        await session.flush()

    await session.commit()
    return SyncReport(
        frameworks=frameworks,
        lessons_created=lessons_created,
        lessons_updated=lessons_updated,
        renders_attached=renders_attached,
    )
