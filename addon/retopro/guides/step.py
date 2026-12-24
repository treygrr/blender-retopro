# SPDX-License-Identifier: GPL-3.0-or-later
from ..core.constants import KIND_LABELS
from ..core.scene import set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from . import api

_TIP = "Few strokes work best: rings at eyes and mouth, one line down each limb"
_RING_TIP = "Rings around limbs: draw the front half, turn the view, draw the back half. The halves join by themselves"
_ERASE_NOTE = "The eraser also cuts strokes that are hidden behind the mesh"        # Blender's occlusion option does nothing
_OFF_CENTRE = "A loop crosses the mirror plane off-centre"


def draw(layout, context) -> None:
    props = settings(context).guides
    present = api.counts(context)
    kind = props.active_kind
    drawing = api.is_drawing(context)

    row = layout.row(align=True)
    row.scale_y = 1.3
    row.prop(props, "active_kind", expand=True)
    interrupted = drawing and not api.ready_to_draw(context)
    if interrupted:
        draw_text(layout, context, "Drawing was interrupted. Continue, or finish to get your settings back", icon='INFO')
    row = layout.row(align=True)
    row.scale_y = 1.3
    if not drawing or interrupted:
        row.operator("retopro.guides_draw", text="Continue" if interrupted else "Draw", icon='GREASEPENCIL').kind = kind
    if drawing:
        row.operator("retopro.guides_finish", icon='CHECKMARK')
    row.operator("retopro.guides_erase", icon='TRASH', depress=api.is_erasing(context))

    if api.is_erasing(context):
        draw_text(layout, context, _ERASE_NOTE, icon='INFO')

    column = layout.column()
    column.prop(props, "mirror_x")
    if kind in {'FLOW', 'LOOP'}:
        column.prop(props, "strength")
        column.prop(props, "influence")
    elif kind == 'DENSITY':
        column.prop(props, "density")
        if props.density > 1.0:
            draw_text(column, context, "Coarser quads are experimental", icon='ERROR')
        column.prop(props, "density_radius")
    if kind in {'LOOP', 'SEAM'}:
        column.prop(props, "ring_gap")
    off_centre = api.off_centre_loops(context)
    if off_centre:
        text = _OFF_CENTRE if off_centre == 1 else f"{off_centre} loops cross the mirror plane off-centre"
        draw_text(layout, context, text, icon='ERROR')

    column = layout.column(align=True)
    for each, label in KIND_LABELS.items():
        name = f"show_{each.lower()}"
        column.prop(props, name, text=f"{label}: {present[each]}",
                    icon='HIDE_OFF' if getattr(props, name) else 'HIDE_ON')
    row = layout.row(align=True)
    part = row.row(align=True)
    part.enabled = present[kind] > 0
    part.operator("retopro.guides_clear", text=f"Clear {KIND_LABELS[kind]}").kind = kind
    row.operator("retopro.guides_clear", text="Clear All").kind = 'ALL'

    draw_text(layout, context, _TIP, icon='INFO')
    if kind in {'LOOP', 'SEAM'}:
        draw_text(layout, context, _RING_TIP, icon='INFO')


def blocker(context) -> str:
    return ""                                           # the step can be skipped


def enter(context) -> None:
    set_stage(context, source=True, low=False, guides=True)
    api.show_kinds(context)
    api.update_off_centre(context)                      # the count is not saved with the file


def leave(context) -> None:
    api.finish_drawing(context)


def stale(context) -> str:
    return ""


STEP = StepDef(id='GUIDES', label="Guides", title="Guides", hint="Draw where edges should run. You can skip this step",
               icon='GREASEPENCIL', draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
