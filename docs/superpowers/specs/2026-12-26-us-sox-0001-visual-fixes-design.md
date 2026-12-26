# US-SOX-0001 visual fixes — design (2026-12-26)

## Intent

The user reviewed `out/us-sox-0001/lesson.mp4` (an October 19 render, predating
every contrast fix on main) and reported three problems: fonts too light to
read anywhere in the deck, labels overflowing their boxes, and a missing
office backdrop of the kind US-SOX-0003 already has.

## Goals

1. Flow-scene labels always fit inside their boxes — wrapped, never
   overflowing the box edge.
2. US-SOX-0001 gets an office backdrop generated the same way US-SOX-0003's
   was (`make_placeholder_assets.py`), as its own per-lesson asset.
3. Re-render US-SOX-0001 with current main code, with contrast verified on
   preview frames of all five scenes **before** the full render.

## Non-goals

- No palette/typography redesign: main's current colors (navy boxes + white
  labels, dark text on white plates, Standard view transform) are the fix for
  the washed-out old render — verify them, don't reinvent them.
- No changes to dialogue/roster/checklist visuals unless a preview frame
  shows the same overflow (their labels fit today: 9.0- and 3.6-unit boxes
  vs ~0.19 units/char).
- No gate-1 approval of the draft script — US-SOX-0001 stays `status: draft`;
  rendering uses `--allow-draft`.
- No quiz work (US-SOX-0001 has no quiz file).

## Constraints

- `layout.py` is pure arithmetic and unit-tested; `render_bpy.py` only draws
  what layout emits. Overflow fixes belong in layout.
- Label width heuristic already in the codebase: Bfont ≈ `0.45 * size` per
  character (`layout.py:_title`), box label size is `LABEL_SIZE = 0.42`
  (`render_bpy.py`).
- CI gates: `ruff check/format pramana tests scripts`, `mypy pramana
  scripts`, `pytest`. Renderer previews are single frames viewed by the
  human before any long render.
- Repo conventions: specs are the source of truth; design docs and plans are
  committed under `docs/superpowers/`.

## Approaches

**Label overflow (issue 2):**

- **(i) Wrap in layout, chosen.** `_flow` wraps each label to the box width
  (textwrap, same pattern as `_bubble`) and passes the multi-line label
  through the existing label draw path (Blender font curves render `\n` as
  line breaks with center alignment). Mild font shrink as fallback when a
  single word still exceeds the line. Keeps box geometry stable and matches
  the existing bubble precedent; layout stays unit-testable.
- (ii) Shrink-only font. One line always, but tiny type for long labels —
  trades the exact readability the user is asking for.
- (iii) Widen boxes / shrink gaps. Only helps to a point (4 steps already
  consume the 14-unit usable width); a longer step list overflows again.

**Backdrop (issue 3):**

- **(A) Generate a fresh office backdrop for 0001 via the existing
  generator, chosen by the user.** `make_placeholder_assets.py` writes
  `assets/us-sox-0001/office.png` (same drawing routine, own directory);
  spec gains `background: assets/us-sox-0001/office.png`. Keeps per-lesson
  assets self-contained and mirrors 0003 exactly.
- (B) Point 0001's `background:` at 0003's PNG. Zero new art, but lessons
  share an asset directory and look byte-identical.
- (C) Custom art. Nothing in the project generates custom art today; the
  placeholder generator is the established pattern.

**Contrast (issue 1):** no code change presumed — the old render used the
Filmic transform and pre-plate code. Preview frames decide: if current code
renders readable frames, issue 1 closes as "stale render, fixed upstream";
if not, that reopens as a palette finding.

## Decisions (as agreed)

- Wrap: characters per line derived from `box_w` and the label size using
  the `0.45 * size` heuristic; wrap target ≤ 3 lines within the fixed
  1.6-unit box height; shrink label size toward a floor (bubble line size
  0.26) only when a line still overflows after wrapping.
- Multi-line labels reach the renderer as `\n`-joined strings; `render_bpy`
  sets the font curve's line spacing so the block stays centered in the box
  (verified in preview).
- Backdrop: approach A; same generator style as 0003 (minor variation is
  optional, identical décor is acceptable — it is generic office scenery).
- Contrast follow-up (user, 2026-12-26, reviewing preview frames): darken
  `BOX_RGBA` from `(0.16, 0.36, 0.62)` to `(0.03, 0.09, 0.22)`. The old
  mid-blue displayed light under the Standard transform, leaving white box
  labels at ~2.8:1; the navy reads ~7.5:1. Applies to both US-SOX-0001 and
  US-SOX-0003 (shared palette).
- Verification order: unit tests for `_flow` wrapping → generate asset +
  spec edit → preview frames of all five scenes shown to the user → full
  render only after the user has seen and accepted the previews.

## What's left to the builder

Implementation and tests for the wrap behavior, the generator parameterization
and asset output, the one-line spec change, preview-frame generation and
review, then the full `--allow-draft` re-render of US-SOX-0001.
