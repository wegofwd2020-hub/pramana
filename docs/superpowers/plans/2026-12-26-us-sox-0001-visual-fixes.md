# US-SOX-0001 visual fixes — implementation plan (2026-12-26)

Design: `docs/superpowers/specs/2026-12-26-us-sox-0001-visual-fixes-design.md`
(committed `5e61cb3`). Three issues from the user's review of the stale
October render: light fonts (resolved by re-rendering with current main —
verify on frames), labels overflowing flow boxes (real bug, fix in layout),
missing office backdrop (approach A: generate 0001's own).

**Ordering note vs. design doc:** the doc says "preview frames before the
full render". The CLI has no per-scene render mode (`--only` does not
exist), and every run clears `frame_*.png` first, so a pre-render preview
would cost a double render for no saving. Instead: render once, extract one
frame per scene immediately, show them to the user, and only treat the
render as final after the user accepts. If a frame shows a problem, fix and
re-render (~4 min).

**Execution context:** create a worktree via `superpowers:using-git-worktrees`
at execution time; render inside it; copy the final `out/us-sox-0001/` back
to the main repo's `out/` when accepted (matches where 0003's artifacts
live).

Facts the builder needs (verified 2026-12-26):

- Flow boxes: `_flow` in `scripts/blender_lesson/layout.py` builds
  `Box(...)` at width `min(3.4, ...)` (2.9 for four steps), height 1.6,
  gap 0.5, `row_y` 4.2, `box_h = 1.6` — geometry stays fixed; only the
  label text/size changes.
- Box label drawn in `render_bpy._add_primitive` at module constant
  `LABEL_SIZE = 0.42` (`render_bpy.py:47`, used at `:220`), white on navy
  (`LABEL_RGBA`), `_text()` sets `align_x/align_y = "CENTER"` so a
  `\n`-joined label renders as a centered block — no renderer change
  needed beyond reading a per-box size.
- Char-width heuristic already in the codebase: Bfont ≈ `0.45 * size` per
  character (`layout.py:_title`).
- `Box` is a frozen dataclass in `scripts/blender_lesson/primitives.py`
  (`x, y, w, h, label`); `primitive_to_dict` uses `asdict` (new field
  serializes automatically), `primitive_from_dict` does `Box(**body)` so
  old job files without the new key still load via its default.
- Assets are **tracked** at `scripts/blender_lesson/examples/assets/<lesson>/`
  (0003 has `intern.png manager.png office.png` committed); spec paths are
  relative to the spec's folder: 0003 line `background: assets/us-sox-0003/office.png`.
  The root-level `assets/` directory is logos only — do not write there.
- Generator: `uv run python -m scripts.blender_lesson.make_placeholder_assets <out_dir>`
  writes `manager.png`, `intern.png`, `office.png` (`generate()`).
- The draft gate is bypassed by `--dry-run` (`cli.py:241`) but
  `_missing_assets` (`cli.py:249`) runs for every mode, so the dry-run test
  below also proves the new background file resolves.
- Existing precedent test: `test_the_us_sox_0003_dry_run_exits_ok`
  (`tests/test_blender_lesson.py:853`).
- Render command shape (from the successful 0003 run):  
  `uv run python -m scripts.blender_lesson.cli <spec> --out-dir out/<id> --blender blender --python /home/sivam/venvs/piper/bin/python --piper-model /home/sivam/voices/en_US-lessac-medium.onnx --voices-dir /home/sivam/voices --allow-draft`
- US-SOX-0001 is `status: draft` → `--allow-draft` required (no gate-1
  approval in this plan). No quiz file exists for 0001 (non-goal).
- CI gates: `ruff check pramana tests scripts`, `ruff format --check`,
  `mypy pramana scripts`, `pytest`.
- Test DB guard: any integration test needs `DATABASE_URL` pointing at a
  DB whose name contains `test` (`tests/conftest.py:62`).

## Task 1: wrap flow labels inside their boxes (TDD)

1. Write the failing tests in `tests/test_blender_lesson.py`
   (class `TestLayout`):
   - `test_flow_labels_wrap_to_the_box_width`:
     `layout_visual(FlowVisual(kind="flow", steps=["Design controls",
     "Test controls", "Report deficiencies", "Assess"]))` — for every Box:
     `"\n" in box.label` is allowed but required for "Report deficiencies";
     every line `line` satisfies `len(line) * 0.45 * box.label_size <= box.w + 1e-9`;
     line count ≤ 3; `box.label_size in (0.42, 0.26)`.
   - `test_short_flow_labels_stay_single_line`: steps `["A", "B", "C"]`
     → labels equal the steps, no `\n`, `box.label_size == 0.42`
     (overlaps the existing box-per-step test; keep both assertions
     separate).
   - Round-trip: extend/add a primitives test asserting
     `primitive_from_dict(primitive_to_dict(box)) == box` for a box with a
     non-default `label_size` (proves old job files without the key still
     load via the default).
2. Run: `uv run pytest tests/test_blender_lesson.py -k "flow or roundtrip"`
   — confirm the new tests fail for the right reason (no wrap, no field).
3. Implement:
   - `primitives.py`: add `label_size: float = 0.42` to `Box`.
   - `layout.py::_flow`: per step, wrap with
     `textwrap.wrap(step, max(1, int(box_w / (0.45 * 0.42))))`; if the
     result exceeds 3 lines, re-wrap at the floor size
     `0.26` (`int(box_w / (0.45 * 0.26))`) and set `label_size=0.26`,
     else `0.42`. `box_label = "\n".join(lines)`.
   - `render_bpy.py`: box-label `_text(...)` call uses
     `primitive.label_size`; delete the now-unused `LABEL_SIZE` constant.
4. Re-run the targeted tests, then the full file:
   `uv run pytest tests/test_blender_lesson.py`.
5. Commit: `lesson renderer: wrap flow labels inside their boxes`.

## Task 2: office backdrop for US-SOX-0001

1. Generate: `uv run python -m scripts.blender_lesson.make_placeholder_assets scripts/blender_lesson/examples/assets/us-sox-0001`
   (writes all three PNGs; commit all three, mirroring 0003's tracked set —
   the portraits become available if 0001 later gains dialogue scenes).
2. Add to `scripts/blender_lesson/examples/us-sox-0001.yaml` (with the
   other header fields, after `clause:`):
   `background: assets/us-sox-0001/office.png`
3. Test (add beside `test_the_us_sox_0003_dry_run_exits_ok`):
   `test_the_us_sox_0001_dry_run_exits_ok` —
   `cli.main([EXAMPLES/"us-sox-0001.yaml", "--out-dir", tmp, "--dry-run"])`
   returns `EXIT_OK` and prints `"lesson": "US-SOX-0001"` (draft gate is
   dry-run-safe; `_missing_assets` proves the PNG exists).
4. Run `uv run pytest tests/test_blender_lesson.py -k "0001 or 0003"`,
   then governance test `-k governance` (spec change must not break
   metadata assertions).
5. Commit: `lesson: office backdrop for US-SOX-0001` (YAML + 3 PNGs).

## Task 3: render, frame review, ship

1. Full render in the worktree (background, ~4 min):
   the render command above against
   `scripts/blender_lesson/examples/us-sox-0001.yaml`,
   `--out-dir out/us-sox-0001`, with `--allow-draft`.
2. On completion verify `out/us-sox-0001/provenance.json`: `spec_sha256`
   equals `sha256sum scripts/blender_lesson/examples/us-sox-0001.yaml`,
   `status: draft`, `video_sha256` present.
3. Extract one mid-scene frame per scene (5 scenes) with ffmpeg
   (`select='eq(n,...)'` per scene span from `lesson.srt`/timeline, or
   sample at each scene's midpoint) into `/tmp/opencode/frames-0001-v2/`
   and **show all five to the user**. Check specifically:
   - contrast/readability on every scene (issue 1),
   - "Report deficiencies" fully inside its box (issue 2),
   - office backdrop present and behind content (issue 3).
4. If the user flags anything → fix → re-render → new frames. Only after
   acceptance: copy `out/us-sox-0001/` to the main repo's `out/`
   (overwrite the October render) and copy the three asset PNGs' working
   state is already committed.
5. Full gates: `uv run ruff check pramana tests scripts && uv run ruff
   format --check pramana tests scripts && uv run mypy pramana scripts &&
   uv run pytest` (expect the suite green as on main; integration tests
   need the local pgserver recipe if run outside CI).
6. Push branch, open PR (merge-commit convention), CI green, merge,
   delete branch; then optionally re-run `lessons sync` on the box so the
   registry's stored spec for US-SOX-0001 matches the edited YAML
   (sync is idempotent; one command, same as before).

## Out of scope (from design non-goals)

- No palette/typography redesign beyond the wrap; no dialogue/roster/
  checklist changes unless a review frame shows the same overflow.
- No gate-1 approval, no quiz, no registry evidence attach for a draft
  lesson unless the user asks.
