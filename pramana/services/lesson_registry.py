"""Framework-doc headers and the lesson registry's parse layer.

The YAML spec remains the source of truth; this module parses the governance
metadata that lives in the framework doc headers (``docs/frameworks/*.md``)
and, in later steps, syncs parsed specs and headers into the registry tables.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class LessonRegistryError(Exception):
    """A framework doc or lesson spec cannot be read into the registry."""


@dataclass(frozen=True)
class FrameworkHeader:
    name: str
    citation: str
    jurisdiction: str
    source: str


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
