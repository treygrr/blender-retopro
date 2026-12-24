# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty

from . import preview

MODES = (
    ('NORMAL', "Normal Map", "Show the detail with the normal map"),
    ('DISPLACEMENT', "Displacement", "Show the detail with real displacement of a subdivided mesh"),
    ('PLAIN', "Plain", "Show the retopo without detail"))


class RETOPRO_PG_result(bpy.types.PropertyGroup):
    preview_mode: EnumProperty(name="Preview", default='NORMAL', items=MODES, update=preview.on_change)
    use_color: BoolProperty(name="Colour", description="Use the colour map when it exists", default=True,
                            update=preview.on_change)
    use_ao: BoolProperty(name="Ambient Occlusion", description="Use the ambient occlusion map when it exists",
                         default=True, update=preview.on_change)
    displacement_levels: IntProperty(
        name="Levels", description="Wanted subdivision levels for the displacement preview. Dense meshes get fewer",
        default=4, min=0, max=6, update=preview.on_change)


SettingsPG = RETOPRO_PG_result
CLASSES = (RETOPRO_PG_result,)
