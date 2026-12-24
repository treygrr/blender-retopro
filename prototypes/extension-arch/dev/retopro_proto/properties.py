import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty)


def _is_mesh(_self, ob):
    return ob.type == 'MESH'


class RETOPRO_PG_settings(bpy.types.PropertyGroup):          # Scene: saved, undoable user choices
    source: PointerProperty(name="High-Res", type=bpy.types.Object, poll=_is_mesh)
    engine: EnumProperty(name="Engine", items=[('NATIVE', "RetoPro", "Guided field-aligned engine"),
                                               ('QUADRIFLOW', "QuadriFlow", "Blender built-in, ignores guides")])
    target_faces: IntProperty(name="Target Quads", default=4000, min=50, soft_max=50000)
    seed: IntProperty(name="Seed", default=0, min=0)
    debug_steps: IntProperty(default=10, min=1, options={'HIDDEN'})
    debug_step_ms: IntProperty(default=20, min=0, options={'HIDDEN'})
    debug_fail: EnumProperty(items=[('none', "None", ""), ('error', "Error", ""), ('crash', "Crash", "")],
                             options={'HIDDEN'})


class RETOPRO_PG_object(bpy.types.PropertyGroup):            # Object: lineage of a generated mesh
    source: PointerProperty(type=bpy.types.Object)
    is_generated: BoolProperty()


CLASSES = (RETOPRO_PG_settings, RETOPRO_PG_object)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.retopro = PointerProperty(type=RETOPRO_PG_settings)
    bpy.types.Object.retopro = PointerProperty(type=RETOPRO_PG_object)


def unregister():
    del bpy.types.Object.retopro
    del bpy.types.Scene.retopro
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
