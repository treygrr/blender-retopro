# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen 1 of the wizard."""
from __future__ import annotations

from collections import defaultdict

from ..core.scene import set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from . import api, repair


def _count(number: int, one: str, many: str) -> str:
    return f"{number:,} {one if number == 1 else many}"


def _problems(report: dict) -> list[str]:
    """One line for everything that Fix repairs."""
    lines = []
    if report['holes']:
        lines.append(f"{_count(report['holes'], 'hole', 'holes')} "
                     f"({_count(report['boundary_edges'], 'open edge', 'open edges')})")
    elif report['boundary_edges']:
        lines.append(_count(report['boundary_edges'], "open edge", "open edges"))
    for key, one, many in (
            ('nonmanifold_edges', "non-manifold edge", "non-manifold edges"),
            ('flipped_edges', "edge between flipped faces", "edges between flipped faces"),
            ('degenerate', "face without area", "faces without area"),
            ('small_islands', "small loose piece", "small loose pieces"),
            ('loose_vertices', "loose vertex", "loose vertices")):
        if report[key]:
            lines.append(_count(report[key], one, many))
    return lines


def _draw_health(layout, context, report: dict | None) -> None:
    box = layout.box()
    column = box.column(align=True)
    if report is None:
        draw_text(column, context, "Not checked yet, or changed since the last check", icon='QUESTION')
    elif report['ok']:
        column.label(text="No problems found", icon='CHECKMARK')
    else:
        for line in _problems(report):
            draw_text(column, context, line, icon='ERROR')
        if report['holes']:
            draw_text(column, context, f"Fix closes holes of up to {repair.MAX_HOLE_EDGES} edges. Larger openings, "
                      "such as a neck or sleeves, may stay")
    if report is not None:
        if report['islands'] > 1:
            column.label(text=f"{report['islands']:,} separate pieces", icon='INFO')
        if report['has_scale']:
            draw_text(column, context, "Uneven or mirrored scale: taken into account", icon='INFO')
        if report['has_shape_keys']:
            draw_text(column, context, "Shape keys: the shape you see is used", icon='INFO')
    box.operator("retopro.source_check", text="Check Mesh" if report is None else "Check Again", icon='VIEWZOOM')


def _draw_copy(layout, context) -> None:
    """The state of the fixed copy."""
    props = settings(context).source
    box = layout.box()
    box.prop(props, "use_prepared")
    if api.prepared_state(context) == 'STALE':
        draw_text(box, context, "The fixed copy is out of date. Fix again or discard it", icon='ERROR', alert=True)
    else:
        info = {'coverage': 1.0, **api.fix_info(context)}
        column = box.column(align=True)
        if 'triangles' in info:
            info = defaultdict(int, info)               # older files may lack a key
            method = "voxels" if info['method'] == 'VOXEL' else "cleaned"
            draw_text(column, context, f"{_count(info['triangles'], 'triangle', 'triangles')}, {method}", icon='INFO')
            if info['removed_pieces']:
                draw_text(column, context, f"{_count(info['removed_pieces'], 'small piece', 'small pieces')} left out",
                          icon='INFO')
            if info['closed_openings']:
                draw_text(column, context, "Voxels need a closed surface, so all openings were closed. To keep them, "
                          "use the Clean method", icon='ERROR')
            if info['coverage'] < 0.97:
                draw_text(column, context, f"{1 - info['coverage']:.0%} of the surface is missing: parts that are thin "
                          "or lie inside others", icon='ERROR')
            if info['nonmanifold_edges']:
                left = _count(info['nonmanifold_edges'], 'non-manifold edge is', 'non-manifold edges are')
                draw_text(column, context, f"{left} left. Try the Voxel method", icon='ERROR')
            if info['holes']:
                left = _count(info['holes'], 'opening', 'openings')
                draw_text(column, context, f"{left} left", icon='INFO')
    box.operator("retopro.source_discard_fix", icon='TRASH')


def draw(layout, context) -> None:
    props = settings(context).source
    column = layout.column()
    column.prop(props, "object", text="")
    column.operator("retopro.source_use_selected", icon='EYEDROPPER')
    source = api.get_source(context)
    if source is None:
        return
    triangles = api.triangle_count(context)
    if triangles is not None:
        column.label(text=_count(triangles, "triangle", "triangles"), icon='MESH_DATA')

    report = api.health(context)
    if report is not None:
        report = defaultdict(int, report)               # the file may come from another version of the addon
    _draw_health(layout, context, report)
    copy = api.fixed_copy(context)
    if copy is not None:
        _draw_copy(layout, context)
    column = layout.column()                            # also on a healthy mesh: voxels can merge separate pieces
    column.prop(props, "fix_method")
    if props.fix_method != 'CLEAN':
        column.prop(props, "voxel_resolution")
    if copy is not None or (report is not None and report['small_islands']):
        column.prop(props, "drop_small")
    column.operator("retopro.source_fix", text="Fix" if copy is None else "Fix Again", icon='TOOL_SETTINGS')
    layout.prop(props, "preset")


def blocker(context) -> str:
    reason = api.missing_reason(context)
    if reason:
        return reason
    if api.triangle_count(context) == 0:
        return "The mesh has no faces"
    return ""


def enter(context) -> None:
    set_stage(context, source=True, low=False, guides=False)
    copy = api.fixed_copy(context)
    if copy is not None:
        repair.hide_copy(context, copy)
    if api.get_source(context) is not None:
        api.source_key(context, refresh=True)


def leave(context) -> None:
    pass


def stale(context) -> str:
    return ""


STEP = StepDef(id='SOURCE', label="Source", title="Source", hint="Pick the high-res mesh that needs a retopology",
               icon='MESH_DATA', draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
