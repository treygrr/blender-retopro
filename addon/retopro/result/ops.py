# SPDX-License-Identifier: GPL-3.0-or-later
import os
import traceback

import bpy
from bpy.props import BoolProperty, EnumProperty

from ..bake import api as bake_api
from ..core import runtime, steps
from ..core.constants import KEY_PREVIEW, STEP_IDS
from ..core.scene import alive, clear_links, find_low, set_stage, settings
from ..core.ui import draw_text
from ..source import api as source_api
from . import preview
from .props import MODES


def _busy(cls, context) -> bool:
    """Common part of the polls. Sets the text for the tooltip."""
    if runtime.active is not None:
        cls.poll_message_set("Wait for the running job, or cancel it")
    elif context.mode != 'OBJECT':
        cls.poll_message_set("Switch to Object Mode first")
    else:
        return False
    return True


class RETOPRO_OT_result_preview(bpy.types.Operator):
    bl_idname = "retopro.result_preview"
    bl_label = "Preview"
    bl_options = {'UNDO'}

    mode: EnumProperty(name="Mode", default='NORMAL', items=MODES)

    @classmethod
    def description(cls, _context, properties) -> str:
        return next(text for mode, _label, text in MODES if mode == properties.mode)

    @classmethod
    def poll(cls, context) -> bool:
        if _busy(cls, context):
            return False
        # On other screens the subdivided preview would hide the edge flow.
        if settings(context).wizard.step != 'DONE':
            cls.poll_message_set("Go to the Done step first")
            return False
        if find_low(context) is None:
            cls.poll_message_set("There is no retopo")
            return False
        return True

    def execute(self, context) -> set[str]:
        settings(context).result.preview_mode = self.mode
        preview.apply(context, replace=True)
        kind = {'NORMAL': 'NORMAL', 'DISPLACEMENT': 'HEIGHT'}.get(self.mode)
        label = preview.MAP_LABELS.get(kind, "")
        problem = preview.check_files(context).get(kind)
        if problem:
            self.report({'WARNING'}, f"{label} map file {problem}")
        elif kind and bake_api.map_info(context, kind) is None:
            self.report({'WARNING'}, f"There is no {label.lower()} map. Bake one to see the detail")
        runtime.tag_redraw()
        return {'FINISHED'}


class RETOPRO_OT_open_output_folder(bpy.types.Operator):
    bl_idname = "retopro.open_output_folder"
    bl_label = "Open Folder"
    bl_description = "Show the baked maps in the file browser of your system"

    @classmethod
    def poll(cls, context) -> bool:
        if bake_api.last_bake(context) is None:
            cls.poll_message_set("Bake the maps first")
            return False
        return True

    def execute(self, context) -> set[str]:
        folders = []
        for kind in bake_api.last_bake(context)['maps']:
            folder = os.path.dirname(bake_api.map_info(context, kind)['file'])
            if folder not in folders:
                folders.append(folder)
        # Maps from different bakes can be in different folders. Prefer the one that is set now.
        chosen = os.path.normpath(bpy.path.abspath(settings(context).bake.output_dir))
        folders.sort(key=lambda folder: folder != chosen)
        folder = next((f for f in folders if os.path.isdir(f)), None)
        if folder is None:
            self.report({'WARNING'}, f"The folder {folders[0]} no longer exists")
            return {'CANCELLED'}
        try:
            return bpy.ops.wm.path_open(filepath=folder)
        except RuntimeError:                            # the system has no file browser, or it refused
            self.report({'WARNING'}, f"The folder could not be opened. The maps are in {folder}")
            return {'CANCELLED'}


def _delete(obj) -> None:
    """Remove one of our objects with its data. Data that something else still uses stays."""
    data = obj.data
    materials = {slot.material for slot in obj.material_slots if slot.material and slot.material.get(KEY_PREVIEW)}
    bpy.data.objects.remove(obj)
    if data is not None and not data.users:
        bpy.data.batch_remove([data])
    for material in materials:
        if not material.users:
            bpy.data.materials.remove(material)


class RETOPRO_OT_start_over(bpy.types.Operator):
    bl_idname = "retopro.start_over"
    bl_label = "Start Over"
    bl_description = "Go back to the first step to retopologise another mesh"
    bl_options = {'UNDO'}

    delete_results: BoolProperty(
        name="Delete retopo and guides", description="Also delete the retopo and its guide strokes. Files are kept",
        default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context) -> bool:
        return not _busy(cls, context)

    def invoke(self, context, _event) -> set[str]:
        return context.window_manager.invoke_props_dialog(self, width=340, title="Start Over",
                                                          confirm_text="Start Over")

    def draw(self, context) -> None:
        draw_text(self.layout, context, "Go back to the first step and pick another mesh. The high-res mesh and the "
                                        "baked files are kept")
        self.layout.prop(self, "delete_results")

    def execute(self, context) -> set[str]:
        root = settings(context)
        try:
            steps.steps()[steps.index(root.wizard.step)].leave(context)
        except Exception as ex:                         # as in the navigation: a hook never traps the user
            traceback.print_exc()
            self.report({'WARNING'}, str(ex) or type(ex).__name__)
        # The source is hidden now, and set_stage finds it through the settings: so this comes before they are cleared.
        set_stage(context, source=True, low=True, guides=False, low_style='SOLID')
        # Its links outlive a source that the user has deleted, so here the pointer itself is wanted.
        source = source_api.get_source(context) or root.source.object
        if self.delete_results and source is not None:
            # Only what is linked. find_low could also return an object that merely looks like ours.
            linked = [obj for item in root.links if item.source == source for obj in (item.low, item.guides)]
            clear_links(context, source)
            for obj in linked:
                if alive(context, obj) and obj != source:
                    _delete(obj)
        root.source.object = None                       # its update callback deletes the fixed copy
        root.wizard.step = STEP_IDS[0]
        root.wizard.furthest = 0
        runtime.clear_message()
        runtime.stale_in(context.scene).clear()         # not the notices of another scene of this file
        runtime.tag_redraw()
        return {'FINISHED'}


CLASSES = (RETOPRO_OT_result_preview, RETOPRO_OT_open_output_folder, RETOPRO_OT_start_over)
