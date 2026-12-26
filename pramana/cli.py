"""``pramana`` command-line entry point.

Run from the repo root (the lesson sync imports ``scripts.blender_lesson.spec``,
which requires the repo root on ``sys.path``) with ``DATABASE_URL`` pointing at
a reachable Postgres:

    python -m pramana.cli lessons sync
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

from pramana.db.models.lesson import Lesson as LessonRow
from pramana.db.session import get_sessionmaker
from pramana.services.lesson_registry import LessonRegistryError, sync_lessons
from scripts.blender_lesson.spec import SpecError, load_lesson


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pramana")
    subparsers = parser.add_subparsers(dest="command", required=True)

    lessons = subparsers.add_parser("lessons", help="Lesson registry commands")
    lessons_sub = lessons.add_subparsers(dest="lessons_command", required=True)

    sync = lessons_sub.add_parser(
        "sync", help="Upsert lesson specs and framework headers into the registry"
    )
    sync.add_argument("--repo-root", type=Path, default=Path("."))
    sync.add_argument("--spec-dir", type=Path, default=Path("scripts/blender_lesson/examples"))
    sync.add_argument("--out-dir", type=Path, default=Path("out"))
    return parser


async def _run_sync(spec_paths: list[Path], repo_root: Path, out_dir: Path) -> None:
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        outcomes: dict[Path, str] = {}
        for spec in spec_paths:
            try:
                lesson, _ = load_lesson(spec)
            except SpecError as exc:
                raise LessonRegistryError(str(exc)) from exc
            existing = (
                await session.execute(
                    select(LessonRow.id).where(
                        LessonRow.lesson_key == lesson.id,
                        LessonRow.version == lesson.version,
                    )
                )
            ).scalar_one_or_none()
            outcomes[spec] = "updated" if existing is not None else "created"
        report = await sync_lessons(session, spec_paths, repo_root=repo_root, out_dir=out_dir)
    for spec in spec_paths:
        print(f"lesson {spec.stem}: {outcomes[spec]}")
    print(
        "sync complete: "
        f"frameworks={report.frameworks} lessons_created={report.lessons_created} "
        f"lessons_updated={report.lessons_updated} renders_attached={report.renders_attached}"
    )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command != "lessons" or args.lessons_command != "sync":
        return 2

    repo_root: Path = args.repo_root
    spec_dir: Path = args.spec_dir if args.spec_dir.is_absolute() else repo_root / args.spec_dir
    out_dir: Path = args.out_dir if args.out_dir.is_absolute() else repo_root / args.out_dir
    spec_paths = sorted(spec_dir.glob("*.yaml"))
    if not spec_paths:
        print(f"error: no lesson specs found in {spec_dir}", file=sys.stderr)
        return 1

    try:
        asyncio.run(_run_sync(spec_paths, repo_root, out_dir))
    except (LessonRegistryError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
