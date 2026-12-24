# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import EnumProperty

from ..core import runtime
from ..core.constants import KIND_LABELS
from ..core.job import JobError
from ..core.scene import settings
from . import api, gpencil

_KIND_ITEMS = tuple((kind, label, "") for kind, label in KIND_LABELS.items())


class _Guides:
    """Shared by all operators of this step: expected problems become messages."""
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        reason = "Wait for the running job, or cancel it" if runtime.active is not None else cls.blocked(context)
        if reason:
            cls.poll_message_set(reason)
        return not reason

    @classmethod
    def blocked(cls, context) -> str:
        """'' or the reason why this button cannot be used."""
        from ..source import api as source_api
        if source_api.get_source(context) is None:
            return "Pick a high-res mesh first"
        return "" if gpencil.has_view3d(context) else "Open a 3D viewport to draw guides"

    def execute(self, context) -> set[str]:
        try:
            self.run(context)
        except (JobError, ValueError, RuntimeError) as ex:
            text = str(ex).strip()
            runtime.set_message('ERROR', text)
            self.report({'ERROR'}, text)
            return {'CANCELLED'}
        runtime.tag_redraw()
        return {'FINISHED'}


class RETOPRO_OT_guides_draw(_Guides, bpy.types.Operator):
    bl_idname = "retopro.guides_draw"
    bl_label = "Draw"
    bl_description = "Draw guide strokes on the high-res mesh. Hold Ctrl to erase, Shift to smooth"

    kind: EnumProperty(name="Marker", items=_KIND_ITEMS, default='FLOW')

    def run(self, context) -> None:
        settings(context).guides.active_kind = self.kind        # its callback finishes the strokes of the old marker
        api.start_drawing(context)


class RETOPRO_OT_guides_finish(_Guides, bpy.types.Operator):
    bl_idname = "retopro.guides_finish"
    bl_label = "Finish"
    bl_description = "Stop drawing and put your tool and brush settings back"

    @classmethod
    def blocked(cls, context) -> str:
        return "" if api.is_drawing(context) else "You are not drawing"

    def run(self, context) -> None:
        api.finish_drawing(context)


class RETOPRO_OT_guides_erase(_Guides, bpy.types.Operator):
    bl_idname = "retopro.guides_erase"
    bl_label = "Erase"
    bl_description = "Switch between the eraser and the marker"

    def run(self, context) -> None:
        api.start_drawing(context, erase=not api.is_erasing(context))


class RETOPRO_OT_guides_clear(_Guides, bpy.types.Operator):
    bl_idname = "retopro.guides_clear"
    bl_label = "Clear"
    bl_description = "Delete all strokes of one type, or all strokes"

    kind: EnumProperty(name="Marker", items=(*_KIND_ITEMS, ('ALL', "All", "")), default='ALL')

    @classmethod
    def blocked(cls, context) -> str:
        return "" if api.has_strokes(context) else "There are no strokes"

    def run(self, context) -> None:
        count = api.clear(context, self.kind)
        self.report({'INFO'}, f"{count} stroke{'' if count == 1 else 's'} deleted")


CLASSES = (RETOPRO_OT_guides_draw, RETOPRO_OT_guides_finish, RETOPRO_OT_guides_erase, RETOPRO_OT_guides_clear)
