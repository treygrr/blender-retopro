# SPDX-License-Identifier: GPL-3.0-or-later
"""The Generate screen of the wizard."""
from __future__ import annotations

from ..core import engine_client, exchange, mesh_bridge
from ..core.job import JobError
from ..core.scene import MOVED, find_low, has_moved, set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from ..guides import api as guides_api
from ..source import api as source_api
from . import api, texts

# What the loop warning needs, as numbers: (session_uid of the source, area of the engine input, loop radii).
_loops: tuple[int, float, tuple[float, ...]] = (0, 0.0, ())


# --------------------------------------------------------------------------------------------- drawing

def draw(layout, context) -> None:
    props = settings(context).generate
    _draw_settings(layout, props)
    _draw_before(layout, context, props)
    low = find_low(context)
    row = layout.row()
    row.scale_y = 1.4
    row.operator("retopro.generate", text="Generate" if low is None else "Regenerate", icon='MOD_REMESH')
    if low is not None:
        layout.prop(props, "display")
        _draw_result(layout, context, low)


def _draw_settings(layout, props) -> None:
    native = props.engine == 'NATIVE'

    def field(parent, name: str, used: bool = True) -> None:
        row = parent.row()
        row.active = used                               # greyed out, but it can still be changed
        row.prop(props, name)

    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    if native:                                          # which of the two engines runs; QuadriFlow has no such choice
        column.row().prop(props, "surface_type", expand=True)
    field(column, "target_quads")
    field(column, "adaptivity", native)
    field(column, "sharp_angle")
    field(column, "guide_strength", native)
    field(column, "symmetry_x")
    field(column, "keep_openings")
    # Not layout.panel(): Blender allows that only at the full width of the region, and the steps are drawn in a box.
    row = layout.row()
    row.alignment = 'LEFT'
    row.prop(props, "show_advanced", emboss=False, icon='TRIA_DOWN' if props.show_advanced else 'TRIA_RIGHT')
    if props.show_advanced:
        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        field(column, "engine")
        field(column, "anisotropy", native)


def _draw_before(layout, context, props) -> None:
    """Everything the user should know before starting a run."""
    if props.engine == 'NATIVE':
        _draw_engine(layout, context, props)
    elif guides_api.has_strokes(context, api.GUIDE_KINDS):
        draw_text(layout, context, "QuadriFlow ignores your guide strokes", icon='INFO')

    state = source_api.prepared_state(context)
    if state == 'STALE':
        box = layout.box()
        draw_text(box, context, texts.STALE_COPY, icon='ERROR', alert=True)
        row = box.row(align=True)
        row.operator("retopro.source_fix")
        row.operator("retopro.source_discard_fix")
    elif state == 'OK':
        draw_text(layout, context, "Uses the fixed copy of the source", icon='CHECKMARK')

    if props.engine == 'NATIVE':
        warning = _loop_warning(context, props)
        if warning:
            draw_text(layout, context, warning, icon='ERROR')
        off_centre = guides_api.off_centre_loops(context)
        if off_centre:
            draw_text(layout, context, "A loop crosses the mirror plane off-centre" if off_centre == 1 else
                      f"{off_centre} loops cross the mirror plane off-centre", icon='ERROR')
        if settings(context).guides.mirror_x and not props.symmetry_x \
                and guides_api.has_strokes(context, api.GUIDE_KINDS):
            draw_text(layout, context, "Mirror X is on for the guides, but the mesh will not be symmetric. "
                                       "Turn on Symmetry X for that", icon='INFO')


def _draw_engine(layout, context, props) -> None:
    """Why the engine for the chosen Surface Type cannot run. The other engine is never taken in its place."""
    core = api.core_of(props)
    code = engine_client.engine_status(core)[0]
    problem = texts.engine_problem(code, core, engine_client.engine_status(texts.other_core(core))[0])
    if not problem:
        return
    box = layout.box()
    draw_text(box, context, problem, icon='ERROR', alert=True)
    column = box.column(align=True)
    if code == 'BLOCKED':
        column.operator("retopro.engine_check", text="Try Again", icon='FILE_REFRESH')
    # Only sets the property: the addon never switches engines by itself.
    column.prop_enum(props, "engine", 'QUADRIFLOW', text="Use QuadriFlow (guides ignored)")


def _loop_warning(context, props) -> str:
    source = source_api.get_source(context)
    uid, area, radii = _loops
    if source is None or source.session_uid != uid or props.guide_strength == 0.0:
        return ''
    return texts.small_loops(area, radii, props.target_quads)


def _draw_result(layout, context, low) -> None:
    report = api.report(context)
    if not report:
        return
    partial = low.retopro.is_partial
    problems = texts.surface_problems(report, partial)
    if partial or problems:
        box = layout.box()
        if partial:
            draw_text(box, context, texts.incomplete(report), icon='CANCEL', alert=True)
        for text in problems:
            draw_text(box, context, text, icon='ERROR', alert=partial)

    column = layout.column(align=True)
    for text in texts.statistics(report):
        column.label(text=text)
    made_by = texts.made_by(report)
    if made_by:
        column.label(text=made_by)
    for text in texts.missed_strokes(api.unfollowed(context)):
        draw_text(column, context, text, icon='ERROR')
    for text in texts.other_warnings(report):
        draw_text(column, context, text, icon='INFO')


# ----------------------------------------------------------------------------------------------- hooks

def blocker(context) -> str:
    return "" if find_low(context) is not None else "Generate a retopology first"


def enter(context) -> None:
    set_stage(context, source=True, low=True, guides=True, low_style=settings(context).generate.display)
    engine_client.probe_engine()                                # both engines: the screen says which one is usable
    if source_api.prepared_state(context):                      # the source may have been edited since Fix
        source_api.prepared_state(context, refresh=True)
    _remember_loops(context)


def _remember_loops(context) -> None:
    """Cache the numbers for the loop warning, because draw must not look at the mesh."""
    global _loops
    _loops = (0, 0.0, ())
    source = source_api.get_source(context)
    radii = guides_api.loop_radii(context) if source is not None else None
    if not radii:
        return
    try:
        area = exchange.surface_area(*mesh_bridge.world_triangles(context, source_api.get_engine_input(context)))
    except JobError:                                            # Generate will say what is wrong with the mesh
        return
    _loops = (source.session_uid, area, tuple(float(r) for r in radii.values()))


def leave(context) -> None:
    pass


def stale(context) -> str:
    low = find_low(context)
    if low is None:
        return ""
    # Always refreshed, because the check of the Bake step relies on it.
    input_key = source_api.input_key(context, refresh=True)
    report = api.report(context)
    stored = api.section(report, 'addon')
    if not stored:
        return ""
    # A result of QuadriFlow does not depend on the guides, and generating again would not use them.
    if (report.get('tool') != 'quadriflow-worker'
            and stored.get('guides_key') != guides_api.fingerprint(context, api.GUIDE_KINDS)):
        return "Guides changed since this result. Regenerate to use them"
    if stored.get('input_key') != input_key:
        return "The source or its fixed copy changed since this result"
    # The engine that made the result is not the one that Surface Type stands for now. The switch shows or removes
    # this notice itself when it is flipped (props.py), because nothing else runs this check then.
    if api.surface_changed(context):
        return texts.SURFACE_CHANGED
    # Source and retopo are separate objects, and the keys above are taken in local space: moving one of them
    # alone leaves them equal, but a bake would then measure the distance between two places.
    source = source_api.get_source(context)
    if source is not None and has_moved(stored.get('placement'), source, low):
        # With finished maps there is nothing to gain from a new result: they stay right wherever the retopo stands.
        return f"{MOVED} since this result. Put it back" + ("" if low.retopro.bake_json else ", or Regenerate")
    return ""


STEP = StepDef(id='GENERATE', label="Generate", title="Generate", hint="Create the quad mesh", icon='MOD_REMESH',
               draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
