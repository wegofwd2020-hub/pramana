"""The Blender lesson renderer: spec, layout, plan, assembly, scene build, CLI.

Mock data lives in ``tests/fixtures/blender_lesson``. Blender and Piper are
replaced by small fake executables that behave like the real ones for the
purposes of the pipeline (they write frames and a WAV file), so the whole path
runs in CI without a GPU or a voice model. Tests that need real ffmpeg are
skipped when it is not installed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import stat
import struct
import subprocess
import sys
import zlib
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest
import yaml

from scripts.blender_lesson import cli
from scripts.blender_lesson.assemble import (
    AssemblyError,
    build_concat_list,
    build_scene_clip_cmd,
    build_srt,
    format_srt_time,
    run_tool,
)
from scripts.blender_lesson.layout import BUBBLE_WRAP_CHARS, layout_visual
from scripts.blender_lesson.narrate import NarrationError, build_piper_cmd, probe_duration
from scripts.blender_lesson.plan import estimate_duration, plan_jobs, timeline
from scripts.blender_lesson.primitives import (
    CANVAS_H,
    CANVAS_W,
    Arrow,
    Box,
    Headline,
    LayoutError,
    primitive_from_dict,
    primitive_to_dict,
)
from scripts.blender_lesson.render_bpy import BOX_RGBA, RenderError, build_scene
from scripts.blender_lesson.spec import (
    ChecklistVisual,
    DialogueVisual,
    FlowVisual,
    Lesson,
    SpecError,
    TextVisual,
    load_lesson,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "blender_lesson"
SAMPLE = FIXTURES / "sample_lesson.yaml"
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")


def _write(tmp: Path, name: str, text: str) -> Path:
    path = tmp / name
    path.write_text(text, encoding="utf-8")
    return path


def _lesson_text(scenes: str, status: str = "approved") -> str:
    approval = "approved_by: Tester\napproved_on: 2026-01-02\n" if status == "approved" else ""
    return (
        "id: T-1\ntitle: T\nclause: c\nversion: 2026-01-02.1\nowner: Tester\n"
        f"status: {status}\n{approval}scenes:\n{scenes}"
    )


# ---------------------------------------------------------------- spec


class TestSpec:
    def test_the_sample_fixture_loads(self) -> None:
        lesson, sha = load_lesson(SAMPLE)
        assert lesson.id == "TEST-LESSON-1"
        assert [s.id for s in lesson.scenes] == [1, 2, 3, 4]
        assert len(sha) == 64

    def test_status_defaults_to_draft(self, tmp_path: Path) -> None:
        text = _lesson_text(
            "  - id: 1\n    narration: hi\n    visual: {kind: text, headline: H}\n", status="draft"
        ).replace("status: draft\n", "")
        lesson, _ = load_lesson(_write(tmp_path, "s.yaml", text))
        assert lesson.status == "draft"

    def test_rejects_duplicate_scene_ids(self, tmp_path: Path) -> None:
        scenes = (
            "  - id: 1\n    narration: a\n    visual: {kind: text, headline: H}\n"
            "  - id: 1\n    narration: b\n    visual: {kind: text, headline: H}\n"
        )
        with pytest.raises(SpecError, match="unique"):
            load_lesson(_write(tmp_path, "s.yaml", _lesson_text(scenes)))

    def test_rejects_out_of_order_scene_ids(self, tmp_path: Path) -> None:
        scenes = (
            "  - id: 2\n    narration: a\n    visual: {kind: text, headline: H}\n"
            "  - id: 1\n    narration: b\n    visual: {kind: text, headline: H}\n"
        )
        with pytest.raises(SpecError, match="id order"):
            load_lesson(_write(tmp_path, "s.yaml", _lesson_text(scenes)))

    def test_rejects_an_unknown_visual_kind(self, tmp_path: Path) -> None:
        scenes = "  - id: 1\n    narration: a\n    visual: {kind: hologram}\n"
        with pytest.raises(SpecError, match="does not validate"):
            load_lesson(_write(tmp_path, "s.yaml", _lesson_text(scenes)))

    def test_rejects_an_unknown_field(self, tmp_path: Path) -> None:
        scenes = (
            "  - id: 1\n    narration: a\n    visual: {kind: text, headline: H}\n    music: loud\n"
        )
        with pytest.raises(SpecError, match="does not validate"):
            load_lesson(_write(tmp_path, "s.yaml", _lesson_text(scenes)))

    def test_rejects_an_overlong_label(self, tmp_path: Path) -> None:
        scenes = (
            "  - id: 1\n    narration: a\n    visual: {kind: flow, steps: ['"
            + "x" * 41
            + "', 'b']}\n"
        )
        with pytest.raises(SpecError, match="does not validate"):
            load_lesson(_write(tmp_path, "s.yaml", _lesson_text(scenes)))

    def test_rejects_malformed_yaml(self, tmp_path: Path) -> None:
        with pytest.raises(SpecError, match="not valid YAML"):
            load_lesson(_write(tmp_path, "s.yaml", "id: [unclosed"))

    def test_missing_file_is_a_spec_error(self, tmp_path: Path) -> None:
        with pytest.raises(SpecError, match="cannot read"):
            load_lesson(tmp_path / "nope.yaml")


class TestLessonMetadata:
    def test_owner_is_mandatory(self, tmp_path: Path) -> None:
        text = _lesson_text(
            "  - id: 1\n    narration: hi\n    visual: {kind: text, headline: H}\n"
        ).replace("owner: Tester\n", "")
        with pytest.raises(SpecError, match="owner"):
            load_lesson(_write(tmp_path, "s.yaml", text))

    def test_rejects_a_malformed_version(self, tmp_path: Path) -> None:
        text = _lesson_text(
            "  - id: 1\n    narration: hi\n    visual: {kind: text, headline: H}\n"
        ).replace("version: 2026-01-02.1", "version: v1")
        with pytest.raises(SpecError, match="version"):
            load_lesson(_write(tmp_path, "s.yaml", text))

    def test_approval_is_refused_without_an_approver(self, tmp_path: Path) -> None:
        text = _lesson_text(
            "  - id: 1\n    narration: hi\n    visual: {kind: text, headline: H}\n"
        ).replace("approved_on: 2026-01-02\n", "")
        with pytest.raises(SpecError, match="approved_on"):
            load_lesson(_write(tmp_path, "s.yaml", text))

    def test_a_draft_cannot_record_approval(self, tmp_path: Path) -> None:
        text = (
            _lesson_text(
                "  - id: 1\n    narration: hi\n    visual: {kind: text, headline: H}\n",
                status="draft",
            )
            + "approved_by: Tester\napproved_on: 2026-01-02\n"
        )
        with pytest.raises(SpecError, match="draft"):
            load_lesson(_write(tmp_path, "s.yaml", text))

    def test_the_real_example_specs_carry_governance_metadata(self) -> None:
        approved, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        assert approved.version == "2026-12-25.1"
        assert approved.owner == "Kaundinya Labs LLC"
        assert approved.approved_by == "Kaundinya Labs LLC"
        assert approved.approved_on == date(2026, 12, 24)
        approved_0001, _ = load_lesson(EXAMPLES / "us-sox-0001.yaml")
        assert approved_0001.status == "approved"
        assert approved_0001.version == "2026-12-26.1"
        assert approved_0001.owner == "Kaundinya Labs LLC"
        assert approved_0001.approved_by == "Kaundinya Labs LLC"
        assert approved_0001.approved_on == date(2026, 12, 26)


# ---------------------------------------------------------------- layout


class TestLayout:
    def test_flow_has_a_box_per_step_and_an_arrow_between(self) -> None:
        prims = layout_visual(FlowVisual(kind="flow", steps=["A", "B", "C"]))
        boxes = [p for p in prims if isinstance(p, Box)]
        arrows = [p for p in prims if isinstance(p, Arrow)]
        assert [b.label for b in boxes] == ["A", "B", "C"]
        assert len(arrows) == 2

    def test_flow_labels_wrap_to_the_box_width(self) -> None:
        prims = layout_visual(
            FlowVisual(
                kind="flow",
                steps=["Design controls", "Test controls", "Report deficiencies", "Assess"],
            )
        )
        boxes = [p for p in prims if isinstance(p, Box)]
        long_label = next(b for b in boxes if b.label.startswith("Report"))
        assert "\n" in long_label.label, "a label wider than its box must wrap"
        for box in boxes:
            lines = box.label.split("\n")
            assert len(lines) <= 3, f"{box.label!r} needs more lines than the box is tall"
            for line in lines:
                # Same Bfont width heuristic as _title: 0.45 * size per char.
                assert len(line) * 0.45 * box.label_size <= box.w + 1e-9, (
                    f"{line!r} overflows a {box.w}-unit box at size {box.label_size}"
                )
            assert box.label_size in (0.42, 0.26)

    def test_short_flow_labels_stay_single_line(self) -> None:
        prims = layout_visual(FlowVisual(kind="flow", steps=["A", "B", "C"]))
        boxes = [p for p in prims if isinstance(p, Box)]
        assert [b.label for b in boxes] == ["A", "B", "C"]
        assert all(b.label_size == 0.42 for b in boxes)

    def test_a_shrunk_label_size_round_trips_through_the_job_form(self) -> None:
        box = Box(x=0.0, y=0.0, w=2.0, h=1.6, label="tiny", label_size=0.26)
        assert primitive_from_dict(primitive_to_dict(box)) == box

    def test_a_job_file_without_label_size_still_loads(self) -> None:
        # Job files written before label_size existed must keep working.
        box = primitive_from_dict(
            {"type": "box", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "label": "a"}
        )
        assert box == Box(x=0.0, y=0.0, w=1.0, h=1.0, label="a", label_size=0.42)

    def test_every_box_stays_on_the_canvas(self) -> None:
        for visual in (
            FlowVisual(kind="flow", steps=["one", "two", "three", "four", "five", "six"]),
            ChecklistVisual(kind="checklist", items=[f"item {i}" for i in range(8)]),
        ):
            for box in (p for p in layout_visual(visual) if isinstance(p, Box)):
                assert box.x >= 0 and box.x + box.w <= CANVAS_W
                assert box.y >= 0 and box.y + box.h <= CANVAS_H

    def test_checklist_rows_do_not_overlap(self) -> None:
        prims = [
            p
            for p in layout_visual(ChecklistVisual(kind="checklist", items=list("abcdefgh")))
            if isinstance(p, Box)
        ]
        ordered = sorted(prims, key=lambda b: b.y, reverse=True)
        for upper, lower in pairwise(ordered):
            assert lower.y + lower.h <= upper.y

    def test_text_becomes_a_headline_on_a_centred_plate(self) -> None:
        plate, headline = layout_visual(TextVisual(kind="text", headline="Hello"))
        assert isinstance(plate, Box) and plate.label == ""
        assert isinstance(headline, Headline)
        assert headline.x == CANVAS_W / 2 and headline.y == CANVAS_H / 2
        # the plate sits exactly behind the headline, opaque and larger than it
        assert plate.x < headline.x < plate.x + plate.w
        assert plate.y < headline.y < plate.y + plate.h

    def test_every_title_fits_the_canvas_and_its_plate(self) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        for scene in lesson.scenes:
            if not isinstance(scene.visual, TextVisual):
                continue
            plate, headline = layout_visual(scene.visual)
            assert isinstance(plate, Box) and isinstance(headline, Headline)
            assert plate.x >= 0 and plate.x + plate.w <= CANVAS_W
            # Bfont's measured worst case is ~0.46 * size per character; the
            # text must stay inside the plate with room to spare.
            text_w = len(headline.text) * 0.46 * headline.size
            assert text_w <= plate.w, f"scene {scene.id} title overflows its plate"

    def test_layout_is_deterministic(self) -> None:
        visual = FlowVisual(kind="flow", steps=["a", "b"])
        assert layout_visual(visual) == layout_visual(visual)

    def test_primitives_round_trip_through_the_job_form(self) -> None:
        for prim in layout_visual(FlowVisual(kind="flow", steps=["a", "b"])):
            assert primitive_from_dict(primitive_to_dict(prim)) == prim

    def test_an_unknown_primitive_type_is_rejected(self) -> None:
        with pytest.raises(LayoutError):
            primitive_from_dict({"type": "sphere"})


# ---------------------------------------------------------------- plan


class TestPlan:
    def _lesson(self) -> Lesson:
        lesson, _ = load_lesson(SAMPLE)
        return lesson

    def test_frames_are_duration_times_fps_rounded_up(self, tmp_path: Path) -> None:
        jobs = plan_jobs(self._lesson(), tmp_path, fps=24, durations={1: 2.01})
        assert jobs[0].frames == 49

    def test_unmeasured_scenes_fall_back_to_an_estimate(self, tmp_path: Path) -> None:
        jobs = plan_jobs(self._lesson(), tmp_path, fps=24, durations={1: 3.0})
        assert jobs[0].duration_s == 3.0
        assert jobs[1].duration_s == estimate_duration(self._lesson().scenes[1].narration)

    def test_estimate_has_a_floor(self) -> None:
        assert estimate_duration("Hi.") == 2.0

    def test_estimate_scales_with_length(self) -> None:
        long_line = " ".join(["word"] * 50)
        assert estimate_duration(long_line) == pytest.approx(50 / 2.5)

    def test_fps_must_be_positive(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="positive"):
            plan_jobs(self._lesson(), tmp_path, fps=0)

    def test_each_job_writes_frames_under_its_own_scene(self, tmp_path: Path) -> None:
        jobs = plan_jobs(self._lesson(), tmp_path, fps=24)
        assert jobs[0].frames_dir == tmp_path / "scene-01" / "frames"
        assert len({j.frames_dir for j in jobs}) == len(jobs)

    def test_timeline_is_cumulative(self, tmp_path: Path) -> None:
        jobs = plan_jobs(self._lesson(), tmp_path, fps=24, durations={1: 2.0, 2: 3.5})
        spans = timeline(jobs)
        assert spans[0][:2] == (0.0, 2.0)
        assert spans[1][0] == 2.0 and spans[1][1] == pytest.approx(5.5)


# ---------------------------------------------------------------- assemble


class TestAssemble:
    def test_srt_timestamps_use_the_comma_millisecond_form(self) -> None:
        assert format_srt_time(0) == "00:00:00,000"
        assert format_srt_time(3723.456) == "01:02:03,456"

    def test_negative_time_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            format_srt_time(-1)

    def test_srt_numbers_and_orders_each_cue(self) -> None:
        srt = build_srt([(0.0, 2.0, "First."), (2.0, 4.5, "Second.")])
        assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\nFirst.\n")
        assert "2\n00:00:02,000 --> 00:00:04,500\nSecond.\n" in srt

    def test_scene_clip_starts_frame_numbering_at_one(self, tmp_path: Path) -> None:
        cmd = build_scene_clip_cmd(
            frames_dir=tmp_path, fps=24, audio=tmp_path / "a.wav", out_clip=tmp_path / "c.mp4"
        )
        assert cmd[cmd.index("-start_number") + 1] == "1"
        assert "-shortest" in cmd

    def test_concat_list_is_in_order(self, tmp_path: Path) -> None:
        text = build_concat_list([tmp_path / "a.mp4", tmp_path / "b.mp4"], tmp_path)
        assert text.index("a.mp4") < text.index("b.mp4")
        assert text.count("file '") == 2

    def test_a_missing_tool_is_an_assembly_error(self) -> None:
        with pytest.raises(AssemblyError, match="not installed"):
            run_tool(["definitely-not-a-real-binary-xyz"])

    def test_a_non_zero_exit_is_an_assembly_error(self) -> None:
        with pytest.raises(AssemblyError, match="exited 3"):
            run_tool([sys.executable, "-c", "import sys; sys.exit(3)"])


# ---------------------------------------------------------------- narrate


class TestNarrate:
    def test_piper_is_invoked_as_a_module_with_the_voice_path(self, tmp_path: Path) -> None:
        model = tmp_path / "en_US-lessac-medium.onnx"
        cmd = build_piper_cmd("python3", model, tmp_path / "o.wav")
        assert cmd[:3] == ["python3", "-m", "piper"]
        assert cmd[cmd.index("-m", 2) + 1] == str(model)
        assert cmd[cmd.index("-f") + 1] == str(tmp_path / "o.wav")

    def test_the_text_never_appears_on_the_command_line(self, tmp_path: Path) -> None:
        # Narration is fed on stdin, so a line that looks like an option cannot be parsed as one.
        cmd = build_piper_cmd("python3", tmp_path / "v.onnx", tmp_path / "o.wav")
        assert "--" not in cmd
        assert not any("-not a flag" in part for part in cmd)

    def test_a_multi_line_narration_is_rejected_by_the_spec(self) -> None:
        from pydantic import ValidationError

        from scripts.blender_lesson.spec import Scene

        with pytest.raises(ValidationError, match="single line"):
            Scene.model_validate(
                {
                    "id": 1,
                    "narration": "First line.\nSecond line.",
                    "visual": {"kind": "text", "headline": "Hi"},
                }
            )

    def test_a_missing_voice_model_is_a_narration_error(self, tmp_path: Path) -> None:
        from scripts.blender_lesson.narrate import synthesize

        with pytest.raises(NarrationError, match="voice model not found"):
            synthesize("hi", tmp_path / "o.wav", python_bin="python3", model=tmp_path / "x.onnx")

    def test_a_voice_without_its_json_config_is_a_narration_error(self, tmp_path: Path) -> None:
        from scripts.blender_lesson.narrate import synthesize

        model = tmp_path / "v.onnx"
        model.write_bytes(b"model")
        with pytest.raises(NarrationError, match="config not found"):
            synthesize("hi", tmp_path / "o.wav", python_bin="python3", model=model)

    def test_probing_a_missing_file_is_a_narration_error(self, tmp_path: Path) -> None:
        with pytest.raises(NarrationError):
            probe_duration(tmp_path / "missing.wav", ffprobe="definitely-not-a-real-binary-xyz")


# ---------------------------------------------------------------- render_bpy


class TestRenderBpy:
    def _job(self, primitives: list[dict[str, object]]) -> dict[str, object]:
        return {
            "scene_id": 1,
            "fps": 24,
            "frames": 10,
            "frames_dir": "unused",
            "resolution": [1280, 720],
            "primitives": primitives,
        }

    def test_each_box_becomes_a_quad_and_a_label(self, tmp_path: Path) -> None:
        bpy = MagicMock()
        job = self._job(
            [
                {"type": "box", "x": 1.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": "A"},
                {"type": "box", "x": 4.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": "B"},
            ]
        )
        job["frames_dir"] = str(tmp_path / "frames")
        primitives = build_scene(bpy, job)
        assert len(primitives) == 2
        assert bpy.data.meshes.new.call_count == 2  # two boxes, no arrows
        labels = [c.kwargs.get("type") for c in bpy.data.curves.new.call_args_list]
        assert labels == ["FONT", "FONT"]

    def test_the_camera_is_orthographic_and_set_active(self, tmp_path: Path) -> None:
        bpy = MagicMock()
        job = self._job([])
        job["frames_dir"] = str(tmp_path / "frames")
        build_scene(bpy, job)
        cam_data = bpy.data.cameras.new.return_value
        assert cam_data.type == "ORTHO"
        assert cam_data.ortho_scale == CANVAS_W

    def test_the_engine_and_frame_range_are_set(self, tmp_path: Path) -> None:
        bpy = MagicMock()
        job = self._job([])
        job["frames_dir"] = str(tmp_path / "frames")
        build_scene(bpy, job)
        scene = bpy.context.scene
        assert scene.render.engine == "BLENDER_EEVEE"
        assert scene.frame_end == 10

    def test_a_job_without_primitives_is_rejected(self) -> None:
        with pytest.raises(RenderError, match="primitives"):
            build_scene(
                MagicMock(), {"frames_dir": "x", "resolution": [1, 1], "fps": 1, "frames": 1}
            )


# ---------------------------------------------------------------- CLI


def _png(width: int, height: int) -> bytes:
    """A valid solid-white PNG, written by hand so the fake Blender needs no image library."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    raw = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


FAKE_BLENDER = """#!{python}
import json, pathlib, sys
argv = sys.argv
if "--version" in argv:
    print("Blender 4.0.2 (fake, test double)")
    sys.exit(0)
if {fail!r}:
    sys.exit(7)
job = json.loads(pathlib.Path(argv[argv.index("--") + 1]).read_text())
frames = pathlib.Path(job["frames_dir"])
frames.mkdir(parents=True, exist_ok=True)
png = {png!r}
for i in range(1, job["frames"] + 1):
    (frames / f"frame_{{i:04d}}.png").write_bytes(png)
"""

FAKE_PYTHON = """#!{python}
# Stands in for `python3` with piper-tts installed. Only `-m piper` is handled.
import sys, wave
argv = sys.argv[1:]
if argv[:2] != ["-m", "piper"]:
    sys.exit(0)
out = argv[argv.index("-f") + 1]
text = sys.stdin.read()
seconds = max(0.5, len(text.split()) / 2.5)
rate = 8000
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
    w.writeframes(b"\\x00\\x00" * int(seconds * rate))
"""


def _fake_tool(tmp: Path, name: str, body: str) -> str:
    path = tmp / name
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


@pytest.fixture
def fakes(tmp_path: Path) -> dict[str, str]:
    png = _png(2, 2)
    blender = _fake_tool(
        tmp_path, "fake-blender", FAKE_BLENDER.format(python=sys.executable, fail=False, png=png)
    )
    python = _fake_tool(tmp_path, "fake-python", FAKE_PYTHON.format(python=sys.executable))
    model = tmp_path / "en_US-test-medium.onnx"
    model.write_bytes(b"not a real model; the fake piper ignores it")
    (tmp_path / "en_US-test-medium.onnx.json").write_text("{}", encoding="utf-8")
    return {"blender": blender, "python": python, "model": str(model)}


class TestCli:
    def test_dry_run_prints_the_plan_and_runs_no_tools(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = cli.main([str(SAMPLE), "--out-dir", str(tmp_path / "out"), "--dry-run"])
        assert code == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["lesson"] == "TEST-LESSON-1"
        assert len(plan["scenes"]) == 4
        assert not (tmp_path / "out").exists()

    def test_a_draft_is_refused_without_the_override(self, tmp_path: Path) -> None:
        spec = _write(
            tmp_path,
            "draft.yaml",
            _lesson_text(
                "  - id: 1\n    narration: a\n    visual: {kind: text, headline: H}\n",
                status="draft",
            ),
        )
        code = cli.main([str(spec), "--out-dir", str(tmp_path / "out")])
        assert code == cli.EXIT_SPEC

    def test_an_invalid_spec_exits_with_the_spec_code(self, tmp_path: Path) -> None:
        spec = _write(tmp_path, "bad.yaml", "id: [oops")
        assert cli.main([str(spec), "--out-dir", str(tmp_path / "out")]) == cli.EXIT_SPEC

    def test_a_missing_piper_model_is_a_narration_failure(
        self, tmp_path: Path, fakes: dict[str, str]
    ) -> None:
        code = cli.main(
            [str(SAMPLE), "--out-dir", str(tmp_path / "out"), "--blender", fakes["blender"]]
        )
        assert code == cli.EXIT_NARRATION

    @needs_ffmpeg
    def test_a_full_run_produces_video_subtitles_and_provenance(
        self, tmp_path: Path, fakes: dict[str, str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "out"
        code = cli.main(
            [
                str(SAMPLE),
                "--out-dir",
                str(out),
                "--fps",
                "4",
                "--blender",
                fakes["blender"],
                "--python",
                fakes["python"],
                "--piper-model",
                fakes["model"],
            ]
        )
        assert code == cli.EXIT_OK, capsys.readouterr().err
        assert (out / "lesson.mp4").stat().st_size > 0
        assert "-->" in (out / "lesson.srt").read_text()
        assert (out / "transcript.txt").read_text().splitlines()[0] == "Every control has an owner."

        prov = json.loads((out / "provenance.json").read_text())
        assert prov["lesson"] == "TEST-LESSON-1"
        assert prov["blender"].startswith("Blender 4.0.2")
        assert len(prov["spec_sha256"]) == 64
        assert len(prov["video_sha256"]) == 64
        assert set(prov["scene_durations_s"]) == {"1", "2", "3", "4"}

        assert prov["version"] == "2026-01-02.1"
        assert prov["owner"] == "Tester"
        assert prov["approved_by"] == "Tester"
        assert prov["approved_on"] == "2026-01-02"
        rendered_at = datetime.fromisoformat(prov["rendered_at"])
        assert rendered_at.tzinfo is not None

    @needs_ffmpeg
    def test_a_blender_failure_exits_with_the_render_code(
        self, tmp_path: Path, fakes: dict[str, str]
    ) -> None:
        spec = _write(
            tmp_path,
            "fail.yaml",
            _lesson_text(
                "  - id: 1\n    narration: this will fail\n    visual: {kind: text, headline: H}\n"
            ),
        )
        failing = _fake_tool(
            tmp_path,
            "failing-blender",
            FAKE_BLENDER.format(python=sys.executable, fail=True, png=_png(2, 2)),
        )
        code = cli.main(
            [
                str(spec),
                "--out-dir",
                str(tmp_path / "out"),
                "--blender",
                failing,
                "--python",
                fakes["python"],
                "--piper-model",
                fakes["model"],
            ]
        )
        assert code == cli.EXIT_RENDER


# ------------------------------------------------------------ render_bpy imports


class TestRenderBpyImportsInBlender:
    """Blender's bundled Python has no pydantic or yaml, so render_bpy must not need them.

    The check runs in a child interpreter with both packages blocked, which is the
    condition inside Blender. An ordinary import in this test process would miss
    a regression, because pydantic is installed here.
    """

    def test_render_bpy_imports_with_pydantic_and_yaml_blocked(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        code = (
            "import sys\n"
            "sys.modules['pydantic'] = None\n"
            "sys.modules['yaml'] = None\n"
            f"sys.path.insert(0, {str(repo)!r})\n"
            "import scripts.blender_lesson.render_bpy as rb\n"
            "print(rb.CANVAS_W, rb.CANVAS_H)\n"
        )
        proc = subprocess.run(  # noqa: S603 - fixed interpreter and code string
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == "16.0 9.0"


class TestConcatListPaths:
    """ffmpeg resolves concat paths from the list file folder, so write them relative to it."""

    def test_a_relative_clip_path_is_written_relative_to_the_list_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The mock output tree sits under a relative root, as in the real run.
        monkeypatch.chdir(tmp_path)
        clips_dir = Path("out/us-sox-0001/clips")
        clips = [clips_dir / "scene-01.mp4", clips_dir / "scene-02.mp4"]
        text = build_concat_list(clips, clips_dir)
        assert text == "file 'scene-01.mp4'\nfile 'scene-02.mp4'\n"

    def test_the_listed_files_resolve_from_the_list_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        clips_dir = Path("out/clips")
        clips_dir.mkdir(parents=True)
        for name in ("scene-01.mp4", "scene-02.mp4"):
            (clips_dir / name).write_bytes(b"x")
        text = build_concat_list([clips_dir / "scene-01.mp4"], clips_dir)
        assert (clips_dir / text.split("'")[1]).is_file()


class TestStaleFrames:
    """Frames from an earlier run must not be counted towards this run's frame total."""

    def test_stale_frames_are_cleared_before_blender_runs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from scripts.blender_lesson import cli
        from scripts.blender_lesson.plan import plan_jobs
        from scripts.blender_lesson.spec import load_lesson

        lesson, _ = load_lesson(SAMPLE)
        job = plan_jobs(lesson, tmp_path / "work", 24, {s.id: 1.0 for s in lesson.scenes})[0]
        job.frames_dir.mkdir(parents=True)
        for index in range(1, 6):  # five frames from an earlier, longer run
            (job.frames_dir / f"frame_{index:04d}.png").write_bytes(b"old")

        seen_before_blender: list[int] = []

        def _fake_blender(cmd: list[str]) -> str:
            # Blender writes exactly the job's frame count; record what was there first.
            seen_before_blender.append(len(list(job.frames_dir.glob("frame_*.png"))))
            for index in range(1, job.frames + 1):
                (job.frames_dir / f"frame_{index:04d}.png").write_bytes(b"new")
            return ""

        monkeypatch.setattr(cli, "run_tool", _fake_blender)
        args = argparse.Namespace(blender="blender")
        cli._render_frames(job, tmp_path / "work" / "job.json", args)  # type: ignore[arg-type]

        assert seen_before_blender == [0]
        assert len(list(job.frames_dir.glob("frame_*.png"))) == job.frames


# ------------------------------------------------------------ dialogue


EXAMPLES = Path(__file__).resolve().parents[1] / "scripts" / "blender_lesson" / "examples"


def _lesson_dict(**overrides: object) -> dict[str, object]:
    """A minimal valid lesson with two cast members and one dialogue scene. Mock data."""
    base: dict[str, object] = {
        "id": "DLG-1",
        "title": "Mock dialogue",
        "clause": "docs/frameworks/mock.md#x",
        "version": "2026-01-02.1",
        "owner": "Tester",
        "cast": [
            {"id": "manager", "name": "Manager", "voice": "en_US-ryan-high"},
            {"id": "intern", "name": "Intern", "voice": "en_US-joe-medium"},
        ],
        "scenes": [
            {
                "id": 1,
                "narration": "Hello there.",
                "visual": {"kind": "dialogue", "speaker": "manager"},
            },
        ],
    }
    base.update(overrides)
    return base


class TestDialogueSpec:
    def _write(self, tmp_path: Path, data: dict[str, object]) -> Path:
        path = tmp_path / "lesson.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return path

    def test_a_valid_dialogue_lesson_loads(self, tmp_path: Path) -> None:
        lesson, _ = load_lesson(self._write(tmp_path, _lesson_dict()))
        assert [s.id for s in lesson.cast] == ["manager", "intern"]
        assert lesson.scenes[0].visual.speaker == "manager"  # type: ignore[union-attr]

    def test_a_speaker_missing_from_the_cast_is_refused(self, tmp_path: Path) -> None:
        data = _lesson_dict()
        data["scenes"] = [
            {"id": 1, "narration": "Hi.", "visual": {"kind": "dialogue", "speaker": "nobody"}}
        ]
        with pytest.raises(SpecError, match="not in the cast"):
            load_lesson(self._write(tmp_path, data))

    def test_a_dialogue_line_too_long_for_the_bubble_is_refused(self, tmp_path: Path) -> None:
        data = _lesson_dict()
        data["scenes"] = [
            {
                "id": 1,
                "narration": "word " * 40,
                "visual": {"kind": "dialogue", "speaker": "manager"},
            }
        ]
        with pytest.raises(SpecError, match="bubble holds"):
            load_lesson(self._write(tmp_path, data))

    def test_duplicate_cast_ids_are_refused(self, tmp_path: Path) -> None:
        data = _lesson_dict(
            cast=[
                {"id": "manager", "name": "A", "voice": "v1"},
                {"id": "manager", "name": "B", "voice": "v2"},
            ]
        )
        with pytest.raises(SpecError, match="cast ids must be unique"):
            load_lesson(self._write(tmp_path, data))

    def test_more_than_two_speakers_is_refused(self, tmp_path: Path) -> None:
        cast = [{"id": f"s{i}", "name": f"S{i}", "voice": "v"} for i in range(3)]
        with pytest.raises(SpecError):
            load_lesson(self._write(tmp_path, _lesson_dict(cast=cast)))

    def test_the_us_sox_0003_script_validates(self) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        # Gate 1 approved the script 2026-12-24, so the example renders
        # without --allow-draft.
        assert lesson.status == "approved"
        assert [s.id for s in lesson.cast] == ["manager", "intern"]
        assert len(lesson.scenes) == 11


class TestDialogueLayout:
    def _bubble(
        self, side: int, text: str = "A short line.", name: str = "Intern"
    ) -> tuple[Any, ...]:
        visual = DialogueVisual(kind="dialogue", speaker="intern")
        return layout_visual(visual, narration=text, speaker_name=name, side=side)

    def test_the_first_speaker_sits_left_and_the_second_right(self) -> None:
        left = next(p for p in self._bubble(0) if isinstance(p, Box))
        right = next(p for p in self._bubble(1) if isinstance(p, Box))
        assert left.x + left.w / 2 < CANVAS_W / 2
        assert right.x + right.w / 2 > CANVAS_W / 2

    def test_the_name_and_the_line_are_drawn_as_headlines(self) -> None:
        texts = [
            p.text
            for p in self._bubble(0, text="Hello there.", name="Intern")
            if isinstance(p, Headline)
        ]
        assert texts[0] == "Intern"
        assert " ".join(texts[1:]) == "Hello there."

    def test_every_wrapped_line_fits_the_bubble(self) -> None:
        long = " ".join(["needs-careful-review"] * 8)
        lines = [p.text for p in self._bubble(0, text=long) if isinstance(p, Headline)][1:]
        assert max(len(line) for line in lines) <= BUBBLE_WRAP_CHARS

    def test_a_bubble_without_text_or_name_is_a_layout_error(self) -> None:
        with pytest.raises(LayoutError, match="needs both"):
            self._bubble(0, text="")

    def test_a_side_other_than_zero_or_one_is_a_layout_error(self) -> None:
        with pytest.raises(LayoutError, match="side"):
            self._bubble(2)


class TestDialoguePlanAndVoices:
    def test_the_planned_bubble_carries_the_speaker_name(self, tmp_path: Path) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        jobs = plan_jobs(lesson, tmp_path / "work", 24)
        second = next(job for job in jobs if job.scene_id == 2)
        texts = [p.get("text") for p in second.primitives if p["type"] == "headline"]
        assert "Intern" in texts

    def test_each_speaker_uses_their_own_voice_model(self, tmp_path: Path) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        args = argparse.Namespace(
            piper_model=tmp_path / "narrator.onnx", voices_dir=tmp_path / "voices"
        )
        by_scene = {s.id: cli._voice_model(s.visual, lesson, args) for s in lesson.scenes}
        assert by_scene[3] == tmp_path / "voices" / "en_US-ryan-high.onnx"  # manager
        assert by_scene[2] == tmp_path / "voices" / "en_US-joe-medium.onnx"  # intern
        assert by_scene[1] == tmp_path / "narrator.onnx"  # text scene: narrator

    def test_a_dialogue_lesson_with_no_voices_folder_is_a_narration_error(
        self, tmp_path: Path
    ) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        args = argparse.Namespace(piper_model=None, voices_dir=None)
        with pytest.raises(NarrationError, match="voices-dir"):
            cli._voice_model(lesson.scenes[1].visual, lesson, args)

    def test_the_us_sox_0003_dry_run_exits_ok(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = cli.main(
            [str(EXAMPLES / "us-sox-0003.yaml"), "--out-dir", str(tmp_path / "out"), "--dry-run"]
        )
        assert code == cli.EXIT_OK
        assert '"lesson": "US-SOX-0003"' in capsys.readouterr().out

    def test_the_us_sox_0001_dry_run_exits_ok(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # The dry run still runs _missing_assets, so this also proves the
        # spec's background line resolves to a generated PNG on disk.
        code = cli.main(
            [str(EXAMPLES / "us-sox-0001.yaml"), "--out-dir", str(tmp_path / "out"), "--dry-run"]
        )
        assert code == cli.EXIT_OK
        assert '"lesson": "US-SOX-0001"' in capsys.readouterr().out


# ------------------------------------------------------------ pictures


class TestPictures:
    """Portraits, the office background and the picture primitive."""

    def test_a_picture_round_trips_through_the_job_file_form(self) -> None:
        from scripts.blender_lesson.primitives import Picture

        original = Picture(x=0.0, y=0.0, w=16.0, h=9.0, path="/mock/office.png")
        assert primitive_from_dict(primitive_to_dict(original)) == original
        assert primitive_to_dict(original)["type"] == "picture"

    def test_a_portrait_sits_on_the_outer_edge_of_its_side(self) -> None:
        from scripts.blender_lesson.primitives import Picture

        left = [
            p
            for p in layout_visual(
                DialogueVisual(kind="dialogue", speaker="a"),
                narration="Hi.",
                speaker_name="A",
                side=0,
                portrait="p.png",
            )
            if isinstance(p, Picture)
        ]
        right = [
            p
            for p in layout_visual(
                DialogueVisual(kind="dialogue", speaker="b"),
                narration="Hi.",
                speaker_name="B",
                side=1,
                portrait="p.png",
            )
            if isinstance(p, Picture)
        ]
        assert left[0].x < 1.0
        assert right[0].x + right[0].w > CANVAS_W - 1.0

    def test_the_bubble_floats_above_the_portrait(self) -> None:
        from scripts.blender_lesson.primitives import Picture

        visual = DialogueVisual(kind="dialogue", speaker="a")
        with_portrait = layout_visual(
            visual, narration="Hi.", speaker_name="A", side=0, portrait="p.png"
        )
        bubble = next(p for p in with_portrait if isinstance(p, Box))
        picture = next(p for p in with_portrait if isinstance(p, Picture))
        # raised clear of the portrait's top edge, and still on the canvas
        assert bubble.y >= picture.y + picture.h
        assert bubble.y + bubble.h <= CANVAS_H
        assert picture.y >= 0

    def test_a_long_bubble_stays_on_canvas_above_its_portrait(self) -> None:
        from scripts.blender_lesson.primitives import Picture

        visual = DialogueVisual(kind="dialogue", speaker="a")
        long_line = " ".join(["review"] * 26)  # 160 chars, the spec's ceiling
        prims = layout_visual(
            visual, narration=long_line, speaker_name="A", side=1, portrait="p.png"
        )
        bubble = next(p for p in prims if isinstance(p, Box))
        picture = next(p for p in prims if isinstance(p, Picture))
        assert bubble.y >= picture.y + picture.h
        assert bubble.y + bubble.h <= CANVAS_H
        assert bubble.x >= 0 and bubble.x + bubble.w <= CANVAS_W

    def test_the_background_is_the_first_primitive_of_every_scene(self, tmp_path: Path) -> None:
        from scripts.blender_lesson.primitives import Picture

        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        jobs = plan_jobs(lesson, tmp_path / "work", 24, asset_root=EXAMPLES)
        for job in jobs:
            first = job.primitives[0]
            assert first["type"] == "picture"
            assert first["path"].endswith("assets/us-sox-0003/office.png")
            assert Picture(**{k: v for k, v in first.items() if k != "type"}).w == CANVAS_W

    def test_a_speaker_portrait_is_resolved_against_the_asset_root(self, tmp_path: Path) -> None:
        lesson, _ = load_lesson(EXAMPLES / "us-sox-0003.yaml")
        jobs = plan_jobs(lesson, tmp_path / "work", 24, asset_root=EXAMPLES)
        second = next(job for job in jobs if job.scene_id == 2)
        paths = [p["path"] for p in second.primitives if p["type"] == "picture"]
        assert str(EXAMPLES / "assets/us-sox-0003/intern.png") in paths

    def test_a_portrait_path_that_escapes_the_spec_folder_is_refused(self, tmp_path: Path) -> None:
        data = _lesson_dict(
            cast=[
                {"id": "manager", "name": "M", "voice": "v", "portrait": "../secret.png"},
                {"id": "intern", "name": "I", "voice": "v"},
            ]
        )
        path = tmp_path / "lesson.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        with pytest.raises(SpecError, match="relative"):
            load_lesson(path)

    def test_an_absolute_background_path_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "lesson.yaml"
        path.write_text(
            yaml.safe_dump(_lesson_dict(background="/etc/office.png")), encoding="utf-8"
        )
        with pytest.raises(SpecError, match="relative"):
            load_lesson(path)

    def test_a_missing_picture_stops_the_run_before_rendering(self, tmp_path: Path) -> None:
        data = _lesson_dict(background="assets/not-there.png")
        spec = tmp_path / "lesson.yaml"
        spec.write_text(yaml.safe_dump(data), encoding="utf-8")
        code = cli.main([str(spec), "--out-dir", str(tmp_path / "out"), "--dry-run"])
        assert code == cli.EXIT_SPEC

    def test_the_renderer_loads_each_picture_as_an_emissive_texture(self, tmp_path: Path) -> None:
        bpy = MagicMock()
        job = {
            "scene_id": 1,
            "fps": 24,
            "frames": 10,
            "frames_dir": str(tmp_path / "frames"),
            "resolution": [1280, 720],
            "primitives": [
                {
                    "type": "picture",
                    "x": 0.0,
                    "y": 0.0,
                    "w": 16.0,
                    "h": 9.0,
                    "path": "/mock/office.png",
                }
            ],
        }
        build_scene(bpy, job)
        bpy.data.images.load.assert_called_once_with("/mock/office.png", check_existing=True)

    def test_a_bubble_gets_the_light_fill_and_a_box_keeps_its_colour(self, tmp_path: Path) -> None:
        from scripts.blender_lesson import render_bpy

        bpy = MagicMock()
        job = {
            "scene_id": 1,
            "fps": 24,
            "frames": 10,
            "frames_dir": str(tmp_path / "frames"),
            "resolution": [1280, 720],
            "primitives": [
                {"type": "box", "x": 1.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": "A"},
                {"type": "box", "x": 4.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": ""},
            ],
        }
        build_scene(bpy, job)
        names = [c.args[0] for c in bpy.data.materials.new.call_args_list]
        assert "bubble" in names
        assert render_bpy.BUBBLE_RGBA != render_bpy.BOX_RGBA

    def test_the_placeholder_generator_writes_three_pictures(self, tmp_path: Path) -> None:
        pytest.importorskip("PIL")
        from PIL import Image

        from scripts.blender_lesson.make_placeholder_assets import generate

        paths = generate(tmp_path / "assets")
        assert [p.name for p in paths] == ["manager.png", "intern.png", "office.png"]
        with Image.open(paths[2]) as office:
            assert office.size == (1920, 1080)
        with Image.open(paths[0]) as portrait:
            assert portrait.size == (512, 512)

    def test_the_shipped_assets_exist_and_are_valid_images(self) -> None:
        """Real artwork replaces the generator's output, so the bytes may differ.

        The renderer only needs each file present, decodable, and shaped for its
        slot: portraits square (the layout draws a square picture box), the
        background 16:9 (it fills the canvas).
        """
        pytest.importorskip("PIL")
        from PIL import Image

        root = EXAMPLES / "assets" / "us-sox-0003"
        for name in ("manager.png", "intern.png", "office.png"):
            path = root / name
            assert path.is_file(), f"{name} is missing from {root}"
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                width, height = image.size
            if name == "office.png":
                assert abs(width / height - 16 / 9) < 0.02, (
                    f"office.png must be 16:9, got {width}x{height}"
                )
            else:
                assert width == height, f"{name} must be square, got {width}x{height}"


class TestColourManagement:
    def test_the_render_uses_the_standard_view_transform(self, tmp_path: Path) -> None:
        bpy = MagicMock()
        job = {
            "scene_id": 1,
            "fps": 24,
            "frames": 10,
            "frames_dir": str(tmp_path / "frames"),
            "resolution": [1280, 720],
            "primitives": [],
        }
        build_scene(bpy, job)
        assert bpy.context.scene.view_settings.view_transform == "Standard"


class TestUnlitMaterials:
    """Colours must reach the frame exactly as the spec states them.

    The scene's sun (energy 3.0) and white world multiply every diffuse colour;
    a picture is emission plus that lit diffuse, so under the Standard view
    transform it clips to pure white and disappears. Keeping Base Color black
    and letting emission carry the colour/image makes the render unlit.
    """

    JOB: ClassVar[dict[str, Any]] = {
        "scene_id": 1,
        "fps": 24,
        "frames": 10,
        "frames_dir": "frames",
        "resolution": [1280, 720],
        "primitives": [
            {"type": "box", "x": 1.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": "A"},
            {"type": "picture", "x": 0.0, "y": 0.0, "w": 16.0, "h": 9.0, "path": "/mock/o.png"},
        ],
    }

    @staticmethod
    def _inputs() -> dict[str, Any]:
        """Per-key sockets: MagicMock's ``inputs[...]`` returns one shared child."""

        class Inputs(dict):
            def __missing__(self, key: str) -> MagicMock:
                self[key] = MagicMock(name=key)
                return self[key]

        return Inputs()

    @staticmethod
    def _created() -> tuple[MagicMock, dict[str, MagicMock]]:
        created: dict[str, MagicMock] = {}
        bpy = MagicMock()

        def record(name: str) -> MagicMock:
            mock = MagicMock(name=name)
            mock.node_tree.nodes.get.return_value.inputs = TestUnlitMaterials._inputs()
            created[name] = mock
            return mock

        bpy.data.materials.new.side_effect = record
        build_scene(bpy, dict(TestUnlitMaterials.JOB))
        return bpy, created

    @staticmethod
    def _bsdf(created: dict[str, MagicMock], material: str) -> MagicMock:
        return created[material].node_tree.nodes.get.return_value

    def test_a_box_is_lit_by_its_own_emission_only(self) -> None:
        _, created = self._created()
        box = self._bsdf(created, "box")
        assert box.inputs["Base Color"].default_value == (0.0, 0.0, 0.0, 1.0)
        assert box.inputs["Emission Color"].default_value == BOX_RGBA
        assert box.inputs["Emission Strength"].default_value == 1.0
        assert box.inputs["Specular IOR Level"].default_value == 0.0

    def test_a_picture_emits_its_texture_over_a_black_base(self) -> None:
        _, created = self._created()
        picture = self._bsdf(created, "p001-mat")
        assert picture.inputs["Base Color"].default_value == (0.0, 0.0, 0.0, 1.0)
        assert picture.inputs["Emission Strength"].default_value == 1.0
        assert picture.inputs["Specular IOR Level"].default_value == 0.0
        # the image feeds emission, never the light-dependent base colour
        links = created["p001-mat"].node_tree.links.new.call_args_list
        assert any(dst is picture.inputs["Emission Color"] for _, dst in (c.args for c in links))


class TestTrackedQuiz:
    """The approved quiz sits next to the spec so renders can't wipe it."""

    PATH = EXAMPLES / "us-sox-0003.quiz.json"

    def test_the_tracked_quiz_is_schema_valid(self) -> None:
        from pramana.domain.content_generation import validate_quiz

        quiz = validate_quiz(self.PATH.read_text(encoding="utf-8"))
        # The handoff rule: 5 questions, pass at 4 of 5.
        assert len(quiz.questions) == 5
        assert quiz.pass_threshold_pct == 80

    def test_every_question_cites_the_section_and_answers_in_range(self) -> None:
        from pramana.domain.content_generation import validate_quiz

        quiz = validate_quiz(self.PATH.read_text(encoding="utf-8"))
        for question in quiz.questions:
            assert question.citation == "frameworks/framework_sox.md#section-806"
            assert 0 <= question.answer_index < len(question.options)
            assert len(question.options) == 4

    def test_the_us_sox_0001_quiz_is_schema_valid(self) -> None:
        from pramana.domain.content_generation import validate_quiz

        quiz = validate_quiz((EXAMPLES / "us-sox-0001.quiz.json").read_text(encoding="utf-8"))
        assert len(quiz.questions) == 5
        assert quiz.pass_threshold_pct == 80
        for question in quiz.questions:
            assert question.citation == "frameworks/framework_sox.md#section-404"
            assert 0 <= question.answer_index < len(question.options)
            assert len(question.options) == 4


class TestRoundedBubbles:
    """Label-less boxes (speech bubbles, title plates) are rounded cards."""

    @staticmethod
    def _faces(tmp_path: Path) -> dict[str, list[list[int]]]:
        from scripts.blender_lesson import render_bpy

        bpy = MagicMock()
        faces: dict[str, list[list[int]]] = {}

        def record(name: str) -> MagicMock:
            mesh = MagicMock(name=name)
            mesh.from_pydata.side_effect = lambda _v, _e, f: faces.__setitem__(name, f)
            return mesh

        bpy.data.meshes.new.side_effect = record
        job = {
            "scene_id": 1,
            "fps": 24,
            "frames": 10,
            "frames_dir": str(tmp_path / "frames"),
            "resolution": [1280, 720],
            "primitives": [
                {"type": "box", "x": 1.0, "y": 1.0, "w": 2.0, "h": 1.0, "label": "A"},
                {"type": "box", "x": 4.0, "y": 1.0, "w": 8.4, "h": 2.75, "label": ""},
            ],
        }
        render_bpy.build_scene(bpy, job)
        return faces

    def test_a_labelled_box_stays_a_hard_edged_quad(self, tmp_path: Path) -> None:
        faces = self._faces(tmp_path)
        (face,) = faces["p000"]
        assert len(face) == 4

    def test_a_speech_bubble_is_a_rounded_ngon(self, tmp_path: Path) -> None:
        faces = self._faces(tmp_path)
        (face,) = faces["p001"]
        # four corners, six arc segments each: one vertex past every tangent
        assert len(face) == 4 * (6 + 1)
