# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import contextlib
import traceback

import bpy
import numpy as np

from ..core import runtime, steps
from ..core.constants import UV_LAYER_NAME
from ..core.exchange import ExchangeError
from ..core.job import JobError
from ..core.scene import find_low, settings
from ..guides import api as guides_api
from . import api, checker
from .unwrap import auto_unwrap


@contextlib.contextmanager
def _busy_cursor(context):
    window = None if bpy.app.background else context.window
    if window is not None:
        window.cursor_modal_set('WAIT')
    try:
        yield
    finally:
        if window is not None:
            window.cursor_modal_restore()


def _mean_edge(low) -> float:
    """Mean edge length of the low-res in world units."""
    me = low.data
    co, ends = np.empty(len(me.vertices) * 3, np.float32), np.empty(len(me.edges) * 2, np.int32)
    me.vertices.foreach_get('co', co)
    me.edges.foreach_get('vertices', ends)
    co = co.reshape(-1, 3) @ np.array(low.matrix_world.to_3x3(), np.float32).T
    ends = ends.reshape(-1, 2)
    return float(np.linalg.norm(co[ends[:, 0]] - co[ends[:, 1]], axis=1).mean()) if len(ends) else 0.0


def problems(report: dict) -> list[str]:
    """What is wrong with a map, as short sentences."""
    found = []
    for key, text in (('flipped', "mirrored"), ('collapsed', "without area"),
                      ('out_of_bounds', "outside the 0 to 1 range")):
        if report.get(key):
            found.append(f"{report[key]:,} {'face' if report[key] == 1 else 'faces'} {text}")
    if report.get('overlap_ratio'):
        found.append(f"{max(100 * report['overlap_ratio'], .1):.1f}% of the used area overlaps")
    return found


def repairs(report: dict) -> list[str]:
    """What Auto Unwrap had to do because its first map was not clean, as short sentences."""
    found = []
    if report.get('repairs'):
        found.append("Extra seams were added where faces overlapped or were mirrored")
    count = report.get('projected_islands')
    if count:
        found.append(f"{count:,} {'island' if count == 1 else 'islands'} could not be laid flat and went through Smart "
                     "UV Project")
    return found


class _UvOperator:
    # Without REGISTER: the redo panel would repeat a slow unwrap for every change.
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        if runtime.active is not None:
            reason = "Wait for the running job, or cancel it"
        elif context.mode != 'OBJECT':
            reason = "Switch to Object Mode first"
        elif find_low(context) is None:
            reason = "Generate a retopology first"
        else:
            return True
        cls.poll_message_set(reason)
        return False

    def execute(self, context) -> set[str]:
        runtime.clear_message()
        try:
            with _busy_cursor(context):
                text, clean = self.run(context, find_low(context))
        except (JobError, ExchangeError, OSError, ValueError) as ex:
            return self._fail(str(ex))
        except Exception as ex:
            traceback.print_exc()
            return self._fail(f"Internal error: {ex}")
        finally:
            runtime.tag_redraw()
        checker.apply(context)
        steps.refresh_stale(context)
        self.report({'INFO'} if clean else {'WARNING'}, text)
        return {'FINISHED'}

    def _fail(self, text: str) -> set[str]:
        runtime.set_message('ERROR', text)
        self.report({'ERROR'}, text)
        return {'CANCELLED'}


class RETOPRO_OT_uv_unwrap(_UvOperator, bpy.types.Operator):
    bl_idname = "retopro.uv_unwrap"
    bl_label = "Auto Unwrap"
    bl_description = ("Unwrap the retopo into its own UV map. Your UV maps are kept. Blender cannot be used while "
                      "this runs: about a second per 1,000 quads, so a minute or more above 50,000")

    def run(self, context, low) -> tuple[str, bool]:
        props = settings(context).uv
        wanted = {'SEAM': props.use_seam_strokes, 'LOOP': props.use_loop_seams, 'FLOW': props.orient_to_flow}
        kinds = tuple(kind for kind, use in wanted.items() if use)
        spacing = .5 * _mean_edge(low)
        strokes, off_surface = [], 0
        if kinds and spacing > 0:
            strokes = guides_api.extract(context, kinds=kinds, spacing=spacing)
            # Strokes that the extraction had to drop never reach the unwrap, so it cannot count them as missed.
            lost = guides_api.dropped(context, [kind for kind in kinds if kind != 'FLOW'])
            off_surface = sum(reason == 'off_surface' for _kind, reason in lost.values())
        key = api.seams_key(context)                    # after extract, which stamps new strokes
        # "Your UV maps are kept" also holds for our own map once the artist has straightened or moved its islands.
        kept = api.keep_edited_map(low)
        try:
            result = auto_unwrap(context, low, strokes=[s for s in strokes if s.kind in kinds], angle=props.seam_angle,
                                 margin=props.margin_px / 2048)
        except Exception:
            api.drop_needless_copy(low, kept)           # else every failed try would leave one more map
            raise
        result['off_surface_strokes'] = off_surface
        api.store(low, UV_LAYER_NAME, 'AUTO', result, seams_key=key, made_key=api.map_key(low, UV_LAYER_NAME),
                  uv_key=api.uv_data_key(low, UV_LAYER_NAME))
        low.retopro.bake_json = ''
        steps.invalidate_after(context, 'UV')
        islands = "1 island" if result['islands'] == 1 else f"{result['islands']:,} islands"
        saved = [f"Your changes to the old map are kept as '{kept}'"] if kept else []
        return ". ".join([f"Unwrapped into {islands}", *saved, *repairs(result), *problems(result)]), result['ok']


class RETOPRO_OT_uv_use_existing(_UvOperator, bpy.types.Operator):
    bl_idname = "retopro.uv_use_existing"
    bl_label = "Use My UVs"
    bl_description = "Bake with the selected UV map of the retopo"

    def run(self, context, low) -> tuple[str, bool]:
        layers = low.data.uv_layers

        edited = api.edited_by_hand(low)                # then our map is as much the artist's as any other

        def own(layer) -> bool:
            return layer is not None and not (layer.name == UV_LAYER_NAME and low.retopro.uv_origin == 'AUTO'
                                              and not edited)
        chosen = layers.active
        if not own(chosen):
            candidates = [layer for layer in layers if own(layer)]
            chosen = next((layer for layer in candidates if layer.active_render), candidates[0] if candidates else None)
        if chosen is None:
            raise JobError("This mesh has no UV map of your own")
        name = chosen.name
        changed = name != api.uv_layer(context)
        result = api.validate(low, name)
        layers.active = chosen
        chosen.active_render = True
        api.store(low, name, 'USER', result)
        if changed:
            low.retopro.bake_json = ''
            steps.invalidate_after(context, 'UV')
        found = problems(result)
        return f"Using the UV map '{name}'" + (": " + ", ".join(found) if found else ""), result['ok']


CLASSES = (RETOPRO_OT_uv_unwrap, RETOPRO_OT_uv_use_existing)
