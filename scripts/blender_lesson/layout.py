"""Turn a visual into positioned primitives on a 16 x 9 unit canvas.

This module is pure arithmetic. It knows nothing about Blender, so the layout can
be unit-tested without it. The Blender side (``render_bpy``) only translates the
primitives into scene objects.

Coordinates are in canvas units, origin at the bottom-left, y pointing up. The
canvas is 16 units wide and 9 units high, which matches a 16:9 frame.
"""

from __future__ import annotations

import textwrap

from scripts.blender_lesson.primitives import (
    BOX_LABEL_SIZE,
    CANVAS_H,
    CANVAS_W,
    Arrow,
    Box,
    Headline,
    LayoutError,
    Picture,
    Primitive,
)
from scripts.blender_lesson.spec import (
    ChecklistVisual,
    DialogueVisual,
    FlowVisual,
    RosterVisual,
    TextVisual,
    Visual,
)

_MARGIN = 1.0
_MID_Y = CANVAS_H / 2
BUBBLE_W = 6.4
BUBBLE_EDGE = 0.9
BUBBLE_WRAP_CHARS = 28
BUBBLE_LINE_H = 0.44
BUBBLE_NAME_H = 0.5
PORTRAIT_SIZE = 2.6
PORTRAIT_EDGE = 0.4
#: Portraits sit low on the frame so the speech bubble can rise above them.
PORTRAIT_CENTER_Y = 2.7
#: Clear air between the portrait's top edge and the bubble's bottom edge.
#: The narration carries the words, so the bubble is a compact cue that floats
#: well clear of the speaker rather than hugging them.
BUBBLE_LIFT_GAP = 1.0
#: Highest the bubble's top may reach (keeps a pathological line count on canvas).
BUBBLE_TOP_LIMIT = CANVAS_H - 0.15


def layout_visual(
    visual: Visual,
    *,
    narration: str = "",
    speaker_name: str = "",
    side: int = 0,
    portrait: str | None = None,
) -> tuple[Primitive, ...]:
    """Return the primitives for one scene's visual, deterministically.

    A dialogue visual needs the line it shows (``narration``), the speaker's
    on-screen name, and ``side``: 0 for the left of the frame, 1 for the right.
    """
    if isinstance(visual, DialogueVisual):
        return _bubble(narration, speaker_name, side, portrait)
    if isinstance(visual, FlowVisual):
        return _flow(visual.steps)
    if isinstance(visual, ChecklistVisual):
        return _checklist(visual.items)
    if isinstance(visual, RosterVisual):
        return _roster(visual.groups)
    if isinstance(visual, TextVisual):
        return _title(visual.headline)
    raise LayoutError(f"no layout for visual {type(visual).__name__}")


def _title(headline: str) -> tuple[Primitive, ...]:
    """A centred title on an opaque plate, so it reads over any background.

    Long headlines shrink to fit: Bfont runs at roughly 0.45 * size per
    character, so the size is derived from the canvas width first, then the
    plate is sized around the resulting text.
    """
    size = max(0.4, min(0.9, (CANVAS_W - 1.6) / (max(len(headline), 1) * 0.45)))
    width = min(CANVAS_W - 1.0, len(headline) * 0.45 * size + 0.9)
    height = size + 0.9
    return (
        Box(x=(CANVAS_W - width) / 2, y=_MID_Y - height / 2, w=width, h=height, label=""),
        Headline(x=CANVAS_W / 2, y=_MID_Y, text=headline, size=size),
    )


def _bubble(text: str, name: str, side: int, portrait: str | None) -> tuple[Primitive, ...]:
    """A speech bubble raised above the speaker's portrait.

    The portrait sits low on its side of the frame; the bubble floats above
    its top edge, edge-anchored to the same side so the pairing still reads.
    """
    if not text or not name:
        raise LayoutError("a dialogue bubble needs both a line of text and a speaker name")
    if side not in (0, 1):
        raise LayoutError(f"bubble side must be 0 (left) or 1 (right), got {side}")
    lines = textwrap.wrap(text, width=BUBBLE_WRAP_CHARS) or [text]
    box_h = BUBBLE_NAME_H + len(lines) * BUBBLE_LINE_H + 0.45
    out: list[Primitive] = []
    left = BUBBLE_EDGE if side == 0 else CANVAS_W - BUBBLE_EDGE - BUBBLE_W
    if portrait is not None:
        portrait_x = PORTRAIT_EDGE if side == 0 else CANVAS_W - PORTRAIT_EDGE - PORTRAIT_SIZE
        portrait_top = PORTRAIT_CENTER_Y + PORTRAIT_SIZE / 2
        out.append(
            Picture(
                x=portrait_x,
                y=PORTRAIT_CENTER_Y - PORTRAIT_SIZE / 2,
                w=PORTRAIT_SIZE,
                h=PORTRAIT_SIZE,
                path=portrait,
            )
        )
        top = min(portrait_top + BUBBLE_LIFT_GAP + box_h, BUBBLE_TOP_LIMIT)
    else:
        top = _MID_Y + box_h / 2
    centre_x = left + BUBBLE_W / 2
    out.append(Box(x=left, y=top - box_h, w=BUBBLE_W, h=box_h, label=""))
    out.append(Headline(x=centre_x, y=top - 0.28, text=name, size=0.32))
    first_line_y = top - BUBBLE_NAME_H - 0.2 - BUBBLE_LINE_H / 2
    for index, line in enumerate(lines):
        out.append(
            Headline(
                x=centre_x,
                y=first_line_y - index * BUBBLE_LINE_H,
                text=line,
                size=0.26,
            )
        )
    return tuple(out)


#: A flow label that still needs more than three lines at the floor size gets
#: no smaller: three lines is what the 1.6-unit box holds, and smaller type
#: would trade away the readability the wrap exists to protect.
_FLOW_LABEL_FLOOR = 0.26
_FLOW_LABEL_MAX_LINES = 3


def _wrap_flow_label(label: str, box_w: float) -> tuple[str, float]:
    """Wrap a step label to its box width, shrinking the size if it won't fit.

    Returns the (possibly multi-line) label and the size to draw it at. Bfont
    runs at roughly ``0.45 * size`` per character, so the characters per line
    follow from the box width; ``textwrap`` breaks long words so no line ever
    exceeds it.
    """
    for size in (BOX_LABEL_SIZE, _FLOW_LABEL_FLOOR):
        per_line = max(1, int(box_w / (0.45 * size)))
        lines = textwrap.wrap(label, per_line)
        if len(lines) <= _FLOW_LABEL_MAX_LINES:
            return "\n".join(lines), size
    return "\n".join(lines), _FLOW_LABEL_FLOOR


def _flow(steps: list[str]) -> tuple[Primitive, ...]:
    gap = 0.8
    usable = CANVAS_W - 2 * _MARGIN
    box_w = min(3.2, (usable - gap * (len(steps) - 1)) / len(steps))
    box_h = 1.6
    total = box_w * len(steps) + gap * (len(steps) - 1)
    start_x = (CANVAS_W - total) / 2
    out: list[Primitive] = []
    for i, label in enumerate(steps):
        x = start_x + i * (box_w + gap)
        wrapped, size = _wrap_flow_label(label, box_w)
        out.append(Box(x=x, y=_MID_Y - box_h / 2, w=box_w, h=box_h, label=wrapped, label_size=size))
        if i < len(steps) - 1:
            out.append(
                Arrow(
                    x1=x + box_w + 0.1,
                    y1=_MID_Y,
                    x2=x + box_w + gap - 0.1,
                    y2=_MID_Y,
                )
            )
    return tuple(out)


def _checklist(items: list[str]) -> tuple[Primitive, ...]:
    row_gap = 0.25
    row_h = min(0.9, (CANVAS_H - 2 * _MARGIN - row_gap * (len(items) - 1)) / len(items))
    box_w = 9.0
    top = CANVAS_H - _MARGIN
    x = (CANVAS_W - box_w) / 2
    out: list[Primitive] = []
    for i, label in enumerate(items):
        y = top - (i + 1) * row_h - i * row_gap
        out.append(Box(x=x, y=y, w=box_w, h=row_h, label=label))
    return tuple(out)


def _roster(groups: list[str]) -> tuple[Primitive, ...]:
    gap = 0.6
    usable = CANVAS_W - 2 * _MARGIN
    box_w = min(3.6, (usable - gap * (len(groups) - 1)) / len(groups))
    box_h = 2.0
    total = box_w * len(groups) + gap * (len(groups) - 1)
    start_x = (CANVAS_W - total) / 2
    return tuple(
        Box(
            x=start_x + i * (box_w + gap),
            y=_MID_Y - box_h / 2,
            w=box_w,
            h=box_h,
            label=label,
        )
        for i, label in enumerate(groups)
    )
