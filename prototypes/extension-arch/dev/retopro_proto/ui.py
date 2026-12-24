import bpy
from . import runtime
from .op_remesh import find_result


class RETOPRO_PT_main(bpy.types.Panel):
    bl_idname = "RETOPRO_PT_main"
    bl_label = "RetoPro"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RetoPro"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        s = context.scene.retopro
        result = find_result(context)
        idle = runtime.job is None

        header, body = layout.panel("retopro_source", default_closed=False)
        header.label(text="1. High-Res Mesh", icon='CHECKMARK' if s.source else 'MESH_DATA')
        if body:
            body.enabled = idle
            body.prop(s, "source")

        header, body = layout.panel("retopro_remesh", default_closed=False)
        header.label(text="3. Generate", icon='CHECKMARK' if result else 'MOD_REMESH')
        if body:
            col = body.column()
            col.enabled = idle and s.source is not None
            col.prop(s, "engine")
            col.prop(s, "target_faces")
            col.prop(s, "seed")
            if idle:
                body.operator("retopro.remesh", icon='PLAY')
            else:
                row = body.row(align=True)
                row.progress(factor=runtime.job.progress, type='BAR', text=runtime.job.message)
                row.operator("retopro.cancel", text="", icon='X')
            if runtime.last_error:
                row = body.row(); row.alert = True
                row.label(text=runtime.last_error, icon='ERROR')

        header, body = layout.panel("retopro_bake", default_closed=True)
        header.active = result is not None
        header.label(text="4. Bake", icon='RENDER_STILL')
        if body:
            body.enabled = idle and result is not None
            if result is None:
                body.label(text="Generate the retopology first", icon='INFO')


def register():
    bpy.utils.register_class(RETOPRO_PT_main)


def unregister():
    bpy.utils.unregister_class(RETOPRO_PT_main)
