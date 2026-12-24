# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import EnumProperty, IntProperty

STEP_ITEMS = (
    ('SOURCE', "Source", "Pick the high-res mesh"),
    ('GUIDES', "Guides", "Draw guide strokes"),
    ('GENERATE', "Generate", "Create the quad mesh"),
    ('UV', "UVs", "Unwrap the retopo"),
    ('BAKE', "Bake", "Bake the maps"),
    ('DONE', "Done", "Look at the result"))


class RETOPRO_PG_wizard(bpy.types.PropertyGroup):
    step: EnumProperty(name="Step", items=STEP_ITEMS, default='SOURCE')
    furthest: IntProperty(name="Furthest Step", default=0, min=0, max=5, options={'HIDDEN'})


SettingsPG = RETOPRO_PG_wizard
CLASSES = (RETOPRO_PG_wizard,)
