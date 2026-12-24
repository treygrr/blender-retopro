# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen 5: choose maps and settings, bake, look at what came out."""
from __future__ import annotations

from ..core import mesh_bridge, runtime
from ..core.scene import find_low, set_stage, settings
from ..core.steps import StepDef
from ..core.ui import draw_text
from ..source import api as source_api
from ..uv import api as uv_api
from . import api, maps


def _draw_maps(layout, context, props) -> None:
    column = layout.column(heading="Maps")
    colored = maps.has_color(source_api.get_source(context))
    for kind in maps.MAP_TYPES:
        row = column.row()
        row.enabled = kind.id != 'COLOR' or colored
        row.prop(props, kind.toggle)
    if not colored:
        draw_text(layout, context, f"No colour map: {maps.NO_COLOR[0].lower()}{maps.NO_COLOR[1:]}", icon='INFO')


def _draw_settings(layout, context, props, chosen: set[str]) -> None:
    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    column.prop(props, "resolution")
    column.prop(props, "margin")
    column.prop(props, "cage_mode")
    if props.cage_mode == 'MANUAL':
        column.prop(props, "cage_extrusion")
        column.prop(props, "cage_ray_distance")
        if props.cage_extrusion == 0.0:
            draw_text(column, context, "Cage distance is 0: outer detail will be missed", icon='ERROR')
    if 'NORMAL' in chosen:
        column.prop(props, "normal_format")
        column.prop(props, "normal_convention")
    if 'HEIGHT' in chosen:
        column.prop(props, "height_format")
    if 'AO' in chosen:
        column.prop(props, "ao_samples", text="AO Samples")
    column.prop(props, "output_dir")


def _draw_result(layout, context, manifest: dict) -> None:
    column = layout.column(align=True)
    for kind, entry in manifest['maps'].items():
        size = entry.get('resolution')
        column.label(text=maps.LABELS.get(kind, kind) + (f", {size} px" if size else ""), icon='CHECKMARK')
    for entry in manifest.get('failed') or ():
        label = maps.LABELS.get(entry.get('type'), "Map")
        draw_text(layout, context, f"{label} failed: {entry.get('message', '')}", icon='CANCEL', alert=True)
    for warning in manifest.get('warnings') or ():
        draw_text(layout, context, warning.get('message', ''), icon='ERROR')


def draw(layout, context) -> None:
    props = settings(context).bake
    _draw_maps(layout, context, props)
    _draw_settings(layout, context, props, {m.id for m in maps.wanted(context)})
    layout.label(text=f"UV map: {uv_api.uv_layer(context) or 'none'}", icon='GROUP_UVS')
    reason = maps.blocker(context)
    if reason:
        draw_text(layout, context, reason, icon='INFO')
    row = layout.row()
    row.scale_y = 1.4
    row.operator("retopro.bake", icon='RENDER_STILL')
    manifest = api.last_bake(context)
    if manifest is not None:
        _draw_result(layout, context, manifest)


def blocker(context) -> str:
    return "" if api.last_bake(context) is not None else "Bake at least one map"


def enter(context) -> None:
    set_stage(context, source=True, low=True, guides=False, low_style='WIRE')
    missing = api.missing_files(context)
    if missing:
        files = "map file is" if len(missing) == 1 else "map files are"
        runtime.set_message('WARNING', f"{maps.sentence(missing)} {files} missing")


def leave(context) -> None:
    pass


def stale(context) -> str:
    manifest, low = api.last_bake(context), find_low(context)
    if manifest is None or low is None:
        return ""
    layer = manifest.get('uv_layer', '')
    # An empty key is "not known". The check of Generate, which runs before this one, has refreshed it.
    source_key = source_api.source_key(context)
    same = (uv_api.uv_layer(context) == layer
            and mesh_bridge.fingerprint(context, low, evaluated=False, uv_layer=layer) == manifest.get('low_key')
            and source_key in ('', manifest.get('source_key')))
    if not same:
        return "The retopo, its UVs or the source changed since this bake. Bake again"
    # The keys above are shapes in local space. Two more things make finished maps wrong; a manifest of an older
    # version does not record them, and then they are not compared. Where the two objects stand is not one of them:
    # finished maps live in the UV map, so an artist may move the retopo aside to compare. The next bake is another
    # matter, and Bake asks before it starts (`job_confirm`).
    source = source_api.get_source(context)
    if manifest.get('shading_key', '') and 'NORMAL' in manifest['maps'] \
            and manifest['shading_key'] != mesh_bridge.shading_key(low.data, low.modifiers):
        return "The shading of the retopo (smooth, flat or sharp edges) changed since this bake. Bake again"
    if source is not None and manifest.get('color_key', '') and 'COLOR' in manifest['maps'] \
            and manifest['color_key'] != mesh_bridge.color_key(source):
        return "The colours of the source changed since this bake. Bake again"
    return ""


STEP = StepDef(id='BAKE', label="Bake", title="Bake", hint="Bake maps from the high-res mesh onto the retopo",
               icon='RENDER_STILL', draw=draw, blocker=blocker, enter=enter, leave=leave, stale=stale)
