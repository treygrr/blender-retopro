# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ..core.scene import world_diagonal
from ..source import api as source_api
from . import api


def _on_cage_mode(self, context) -> None:
    """Start manual values from something sensible: the cage of the last bake, or 2% and 4% of the size."""
    if self.cage_mode != 'MANUAL' or self.cage_extrusion or self.cage_ray_distance:
        return
    manifest = api.last_bake(context)
    # The cage of the last run, or that of a map that is older.
    for entry in (manifest, *manifest['maps'].values()) if manifest else ():
        cage = entry.get('cage') or {}
        if cage.get('extrusion'):
            self.cage_extrusion = cage['extrusion']
            self.cage_ray_distance = cage.get('ray_distance') or 0.0
            return
    source = source_api.get_source(context)
    if source is not None:
        diagonal = world_diagonal(source)
        self.cage_extrusion = 0.02 * diagonal
        self.cage_ray_distance = 0.04 * diagonal


class RETOPRO_PG_bake(bpy.types.PropertyGroup):
    use_normal: BoolProperty(name="Normal", description="Tangent-space normal map", default=True)
    use_height: BoolProperty(name="Height", description="Height map for displacement", default=True)
    use_ao: BoolProperty(name="Ambient Occlusion", description="Ambient occlusion map", default=False)
    use_color: BoolProperty(name="Colour", description="Base colour of the high-res mesh", default=False)
    resolution: EnumProperty(
        name="Resolution", default='2048', items=(
            ('1024', "1024", "1024 x 1024 pixels"), ('2048', "2048", "2048 x 2048 pixels"),
            ('4096', "4096", "4096 x 4096 pixels. Needs about 7 GB of memory"),
            ('8192', "8192", "8192 x 8192 pixels. Slow, and needs about 20 GB of memory")))
    margin: IntProperty(
        name="Margin", description="How far colours are extended beyond the UV islands", default=16, min=0, max=128,
        subtype='PIXEL')
    cage_mode: EnumProperty(
        name="Cage", default='AUTO', update=_on_cage_mode, items=(
            ('AUTO', "Automatic", "Measure the distance between the two meshes"),
            ('MANUAL', "Manual", "Set the distances yourself")))
    cage_extrusion: FloatProperty(
        name="Extrusion", description="How far outside the retopo the rays start",
        default=0.0, min=0.0, subtype='DISTANCE', unit='LENGTH', precision=4)
    cage_ray_distance: FloatProperty(
        name="Ray Distance", description="How long the rays are, from their start inwards. 0 is without limit",
        default=0.0, min=0.0, subtype='DISTANCE', unit='LENGTH', precision=4)
    output_dir: StringProperty(
        name="Folder", description="Where the maps are saved. // is the folder of the .blend file",
        default="//retopro_maps/", subtype='DIR_PATH', options={'ANIMATABLE', 'PATH_SUPPORTS_BLEND_RELATIVE'})
    normal_format: EnumProperty(
        name="Normal Format", default='PNG16', items=(
            ('PNG16', "PNG 16 bit", ""), ('PNG8', "PNG 8 bit", ""), ('EXR32', "EXR 32 bit", "")))
    normal_convention: EnumProperty(
        name="Convention", default='OPENGL', items=(
            ('OPENGL', "OpenGL", "Green points up: Blender, Unity, Maya"),
            ('DIRECTX', "DirectX", "Green points down: Unreal, 3ds Max")))
    height_format: EnumProperty(
        name="Height Format", default='EXR32', items=(
            ('EXR32', "EXR 32 bit", "Exact distances"), ('PNG16', "PNG 16 bit", "Scaled to the range 0 to 1")))
    ao_samples: IntProperty(
        name="Samples", description="More samples give less noise", default=32, min=1, max=1024)


SettingsPG = RETOPRO_PG_bake
CLASSES = (RETOPRO_PG_bake,)
