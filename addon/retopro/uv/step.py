# SPDX-License-Identifier: GPL-3.0-or-later
from ..core import viewport
from ..core.scene import find_low, set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from . import api, checker
from .ops import problems, repairs


def draw(layout, context) -> None:
    props = settings(context).uv
    low = find_low(context)
    layout.row(align=True).prop(props, "mode", expand=True)
    if props.mode == 'AUTO':
        column = layout.column()
        for name in ("use_seam_strokes", "use_loop_seams", "orient_to_flow"):
            column.prop(props, name)
        column = layout.column(align=True)
        column.prop(props, "seam_angle")
        column.prop(props, "margin_px")
        row = layout.row()
        row.scale_y = 1.4
        made = low is not None and low.retopro.uv_origin == 'AUTO'
        row.operator("retopro.uv_unwrap", text="Unwrap Again" if made else "Auto Unwrap", icon='UV')
    else:
        if low is not None and len(low.data.uv_layers):
            layout.template_list("MESH_UL_uvmaps", "retopro", low.data, "uv_layers", low.data.uv_layers, "active_index",
                                 rows=2)
        else:
            draw_text(layout, context, "Unwrap the retopo yourself in Edit Mode, then come back", icon='INFO')
        row = layout.row()
        row.scale_y = 1.4
        row.operator("retopro.uv_use_existing", icon='UV')

    layer = api.uv_layer(context)
    row = layout.row()
    row.enabled = bool(layer)
    row.prop(props, "show_checker", toggle=True, icon='TEXTURE')
    if not layer:
        return
    draw_text(layout, context, f"UV map to bake: {layer}", icon='CHECKMARK')
    report = api.report(context)
    if not report:
        return
    islands = report.get('islands', 0)
    layout.label(text=f"{islands:,} {'island' if islands == 1 else 'islands'}, "
                      f"stretch {max(0.0, 100 * (report.get('stretch') or 0) - 100):.1f}%")
    for text in problems(report):
        draw_text(layout, context, text, icon='ERROR', alert=low.retopro.uv_origin == 'AUTO')
    for text in repairs(report):
        draw_text(layout, context, text, icon='INFO')
    missed = report.get('missed_strokes')
    if missed:
        strokes = "stroke" if missed == 1 else "strokes"
        draw_text(layout, context, f"{missed} seam or loop {strokes} could not be cut, because the retopo has no edges "
                                   "there", icon='INFO')
    lost = report.get('off_surface_strokes')
    if lost:
        what = "stroke could not be cut, because it is" if lost == 1 else "strokes could not be cut, because they are"
        draw_text(layout, context, f"{lost} seam or loop {what} too far from the surface", icon='INFO')


def blocker(context) -> str:
    return "" if api.uv_layer(context) else "The retopo mesh needs UVs"


def enter(context) -> None:
    set_stage(context, source=False, low=True, guides=False, low_style='PLAIN')
    api.refresh_report(context)


def leave(context) -> None:
    props = settings(context).uv
    if props.show_checker:
        props.show_checker = False                      # its update callback puts the materials back
    checker.apply(context)
    viewport.restore_shading(context)


def stale(context) -> str:
    low = find_low(context)
    if low is None or low.retopro.uv_origin != 'AUTO' or api.uv_layer(context) != low.retopro.uv_layer:
        return ""
    key = api.report(context).get('seams_key')
    return api.STALE if key is not None and key != api.seams_key(context) else ""


STEP = StepDef(id='UV', label="UVs", title="UVs", hint="Unwrap the retopo", icon='UV',
               draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
