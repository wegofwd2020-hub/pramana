"""Unit tests for the lesson-registry sync's parse layer (no database)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pramana.services.lesson_registry import (
    FrameworkHeader,
    LessonRegistryError,
    RenderEvidence,
    framework_key,
    load_render_evidence,
    parse_framework_header,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SOX_DOC = REPO_ROOT / "docs" / "frameworks" / "framework_sox.md"


def test_the_sox_header_parses_to_its_published_law() -> None:
    header = parse_framework_header(SOX_DOC.read_text(encoding="utf-8"))
    assert header == FrameworkHeader(
        name="Sarbanes-Oxley Act of 2002",
        citation="Public Law 107-204",
        jurisdiction="United States",
        source="https://www.congress.gov/bill/107th-congress/house-bill/3763",
    )


def test_framework_key_comes_from_the_clause_path() -> None:
    assert framework_key("docs/frameworks/framework_sox.md#section-806") == "sox"
    assert framework_key("docs/frameworks/framework_sox.md") == "sox"


def test_a_header_missing_a_required_key_is_reported(tmp_path: Path) -> None:
    doc = tmp_path / "framework_x.md"
    doc.write_text(
        "# Framework Reference: X\n\n**Framework:** X Act\n**Jurisdiction:** Nowhere\n",
        encoding="utf-8",
    )
    with pytest.raises(LessonRegistryError, match=r"framework_x\.md"):
        parse_framework_header(doc.read_text(encoding="utf-8"), source=str(doc))


def test_no_provenance_means_no_render_evidence(tmp_path: Path) -> None:
    assert load_render_evidence(tmp_path, "US-SOX-0003") is None


def test_render_evidence_reads_hash_and_timestamp(tmp_path: Path) -> None:
    out = tmp_path / "US-SOX-0003"
    out.mkdir()
    (out / "provenance.json").write_text(
        '{"video_sha256": "' + "ab" * 32 + '", "rendered_at": "2026-12-25T10:00:00+00:00"}',
        encoding="utf-8",
    )
    evidence = load_render_evidence(tmp_path, "US-SOX-0003")
    assert evidence == RenderEvidence(
        video_sha256="ab" * 32, rendered_at=datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    )


def test_corrupt_provenance_is_reported(tmp_path: Path) -> None:
    out = tmp_path / "X"
    out.mkdir()
    (out / "provenance.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(LessonRegistryError, match="provenance"):
        load_render_evidence(tmp_path, "X")


def _write_provenance(out_dir: Path, dirname: str, video_sha256: str) -> Path:
    rendered = out_dir / dirname
    rendered.mkdir(parents=True)
    (rendered / "provenance.json").write_text(
        f'{{"video_sha256": "{video_sha256}", "rendered_at": "2026-12-25T10:00:00+00:00"}}',
        encoding="utf-8",
    )
    return rendered


def test_render_evidence_resolves_the_lowercase_render_dir(tmp_path: Path) -> None:
    # The renderer's canonical layout: lowercase spec filename as the output
    # directory, while the lesson id is uppercase.
    _write_provenance(tmp_path, "us-sox-0003", "ab" * 32)
    evidence = load_render_evidence(tmp_path, "US-SOX-0003")
    assert evidence == RenderEvidence(
        video_sha256="ab" * 32, rendered_at=datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    )


def test_exact_render_dir_wins_over_a_casefold_match(tmp_path: Path) -> None:
    _write_provenance(tmp_path, "US-SOX-0003", "aa" * 32)
    _write_provenance(tmp_path, "us-sox-0003", "bb" * 32)
    evidence = load_render_evidence(tmp_path, "US-SOX-0003")
    assert evidence is not None
    assert evidence.video_sha256 == "aa" * 32


def test_ambiguous_render_dirs_are_reported(tmp_path: Path) -> None:
    # Two casefold-matching dirs, neither the exact lesson id: loud, not guessed.
    first = _write_provenance(tmp_path, "US-sox-0003", "aa" * 32)
    second = _write_provenance(tmp_path, "us-SOX-0003", "bb" * 32)
    with pytest.raises(LessonRegistryError) as excinfo:
        load_render_evidence(tmp_path, "US-SOX-0003")
    message = str(excinfo.value)
    assert str(first) in message
    assert str(second) in message
