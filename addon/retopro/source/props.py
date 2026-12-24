# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty

from ..core import steps
from ..core.scene import alive
from ..generate import api as generate_api
from . import repair


def _is_source(_self, obj) -> bool:
    return obj.type == 'MESH' and obj.retopro.role == 'NONE' and alive(bpy.context, obj)


def _on_object(self, context) -> None:
    """Another source was picked, by the object field or by Use Selected: forget everything about the old one."""
    copy = self.prepared
    if self.object is not None and (self.settings_of == self.object
                                    or (copy is not None and copy.retopro.source == self.object)):
        if self.settings_of != self.object:
            self.settings_of = self.object
        return                                          # the same source was set again: nothing of it is forgotten
    self.settings_of = self.object
    repair.remove_copy(self)
    self.health_json = ""
    self.health_key = ""
    self.health_shape = ""
    steps.invalidate_after(context, 'SOURCE')


def _on_preset(self, context) -> None:
    generate_api.apply_preset(context, self.preset)


class RETOPRO_PG_source(bpy.types.PropertyGroup):
    object: PointerProperty(
        name="High-Res Mesh", description="The mesh to retopologise. It is never modified",
        type=bpy.types.Object, poll=_is_source, update=_on_object)
    prepared: PointerProperty(name="Fixed Copy", type=bpy.types.Object)
    # The source that health report, fixed copy and progress belong to: `object` as of its last real change.
    settings_of: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    use_prepared: BoolProperty(
        name="Use Fixed Copy", description="Give the fixed copy to the engine. Guides and maps always use the original",
        default=True)
    preset: EnumProperty(
        name="Preset", description="Starting values for the settings of the Generate step", default='CUSTOM',
        update=_on_preset, items=(
            ('CUSTOM', "Custom", "Your own settings"),
            ('ORGANIC', "Organic", "Characters and creatures: smaller quads on curved areas"),
            ('HARD_SURFACE', "Hard Surface", "Machines and props: even quads, edges stay sharp")))
    fix_method: EnumProperty(
        name="Method", description="How the fixed copy is made", default='AUTO', items=(
            ('AUTO', "Automatic", "Clean, then rebuild with voxels if that was not enough"),
            ('CLEAN', "Clean", "Merge doubles, remove bad faces, fill small holes"),
            ('VOXEL', "Voxel", "Rebuild the surface with voxels. Rounds details smaller than a voxel")))
    voxel_resolution: IntProperty(
        name="Voxels", description="Number of voxels along the longest side", default=300, min=50, max=1000)
    drop_small: BoolProperty(
        name="Remove Small Pieces",
        description="Leave loose pieces out of the fixed copy when their area is below 0.3% of the largest piece. "
                    "Switch this off to keep teeth, buttons or rivets in the fixed copy. Pieces of only a few quads "
                    "across still vanish from the retopo: retopologise them as separate objects", default=True)
    health_json: StringProperty(options={'HIDDEN'})
    health_key: StringProperty(options={'HIDDEN'})
    health_shape: StringProperty(options={'HIDDEN'})        # `api.shape_text` of the mesh that was checked


SettingsPG = RETOPRO_PG_source
CLASSES = (RETOPRO_PG_source,)
