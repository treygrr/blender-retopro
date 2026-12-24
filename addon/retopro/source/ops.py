# SPDX-License-Identifier: GPL-3.0-or-later
"""Pick, check and fix the source."""
from __future__ import annotations

import json
import traceback

import bpy

from ..core import runtime
from ..core.constants import PREPARED_SUFFIX
from ..core.job import JobError
from ..core.scene import settings
from . import api, repair


def _count(number: int, one: str, many: str) -> str:
    return f"{number:,} {one if number == 1 else many}"


def _update_health(context, source) -> dict:
    """Check the source and store the report. Raises JobError."""
    props = settings(context).source
    key = api.source_key(context, refresh=True)
    report = repair.check(context, source)
    props.health_json, props.health_key, props.health_shape = json.dumps(report), key, api.shape_text(source)
    return report


class _SourceOperator:
    """Shared by all: blocked while a job runs, and an expected problem becomes a message."""
    bl_options = {'UNDO'}
    needs_source = True

    @classmethod
    def poll(cls, context) -> bool:
        reason = cls.locked(context)
        if reason:
            cls.poll_message_set(reason)
        return not reason

    @classmethod
    def locked(cls, context) -> str:
        """'' or the reason why this button cannot be used."""
        if runtime.active is not None:
            return "Wait for the running job, or cancel it"
        if not cls.needs_source:
            return ""
        if api.get_source(context) is None:
            return "Pick a high-res mesh first"
        return "" if context.mode == 'OBJECT' else "Switch to Object Mode first"

    def execute(self, context) -> set[str]:
        runtime.clear_message()
        try:
            text = self.run(context)
        except (JobError, ValueError, MemoryError) as ex:
            return self._fail(str(ex) or "Not enough memory")
        except Exception as ex:
            traceback.print_exc()
            return self._fail(f"Internal error: {ex}")
        finally:
            runtime.tag_redraw()
        if text:
            self.report({'INFO'}, text)
        return {'FINISHED'}

    def _fail(self, text: str) -> set[str]:
        runtime.set_message('ERROR', text)
        self.report({'ERROR'}, text)
        return {'CANCELLED'}

    def run(self, context) -> str:
        """Do the work and return a text for the user. Raises JobError."""
        raise NotImplementedError


def _selected_source(context):
    """The active object when it is selected, else another selected mesh, else the active object. Raises JobError."""
    active = context.view_layer.objects.active
    selected = list(context.selected_objects)
    candidates = [active] if active in selected else []
    candidates += [o for o in selected if o != active]
    if not candidates and active is not None:
        candidates = [active]
    meshes = [o for o in candidates if o.type == 'MESH']
    usable = [o for o in meshes if o.retopro.role == 'NONE']
    if usable:
        return usable[0]
    if meshes:
        raise JobError(f"'{meshes[0].name}' was made by RetoPro. Select the original high-res mesh")
    raise JobError("Select a mesh object first")


class RETOPRO_OT_source_use_selected(_SourceOperator, bpy.types.Operator):
    bl_idname = "retopro.source_use_selected"
    bl_label = "Use Selected"
    bl_description = "Take the selected mesh object as the high-res source"
    needs_source = False

    def run(self, context) -> str:
        source = _selected_source(context)
        props = settings(context).source
        if props.object != source:
            props.object = source                       # its update callback clears what belonged to the old source
        if context.mode == 'OBJECT':                    # so that the triangle count includes the modifiers
            api.source_key(context, refresh=True)
        return f"Source: {source.name}"


class RETOPRO_OT_source_check(_SourceOperator, bpy.types.Operator):
    bl_idname = "retopro.source_check"
    bl_label = "Check Mesh"
    bl_description = "Look for holes, non-manifold edges, flipped faces and loose pieces"

    def run(self, context) -> str:
        report = _update_health(context, api.get_source(context))
        return "No problems found" if report['ok'] else "The mesh has problems. See the Source step"


class RETOPRO_OT_source_fix(_SourceOperator, bpy.types.Operator):
    bl_idname = "retopro.source_fix"
    bl_label = "Fix"
    bl_description = "Repair a hidden copy of the mesh for the engine. The original stays as it is"

    def run(self, context) -> str:
        props = settings(context).source
        source = api.get_source(context)
        _update_health(context, source)
        copy = repair.make_copy(context, source, api.source_key(context), props.fix_method, props.voxel_resolution,
                                props.drop_small)
        repair.remove_copy(props)                       # only now, when the new one is ready
        copy.name = copy.data.name = source.name + PREPARED_SUFFIX      # the old one had the name until now
        props.prepared = copy
        props.use_prepared = True
        info = api.fix_info(context)
        text = f"Fixed copy ready: {_count(info['triangles'], 'triangle', 'triangles')}"
        if info['removed_pieces']:
            text += f", {_count(info['removed_pieces'], 'small piece', 'small pieces')} left out"
        return text


class RETOPRO_OT_source_discard_fix(_SourceOperator, bpy.types.Operator):
    bl_idname = "retopro.source_discard_fix"
    bl_label = "Discard Fix"
    bl_description = "Delete the fixed copy and use the original mesh again"

    @classmethod
    def locked(cls, context) -> str:
        return super().locked(context) or ("" if api.fixed_copy(context) is not None else "There is no fixed copy")

    def run(self, context) -> str:
        repair.remove_copy(settings(context).source)
        return "The original mesh is used again"


CLASSES = (RETOPRO_OT_source_use_selected, RETOPRO_OT_source_check, RETOPRO_OT_source_fix,
           RETOPRO_OT_source_discard_fix)
