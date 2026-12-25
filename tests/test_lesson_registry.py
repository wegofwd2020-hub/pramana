"""Unit tests for the lesson-registry sync's parse layer (no database)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pramana.services.lesson_registry import (
    FrameworkHeader,
    LessonRegistryError,
    framework_key,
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
