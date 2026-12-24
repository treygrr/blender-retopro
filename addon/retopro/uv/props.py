# SPDX-License-Identifier: GPL-3.0-or-later
import math

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty,
                       StringProperty)

from . import checker


class RETOPRO_PG_uv_slot(bpy.types.PropertyGroup):
    """A material slot of the retopo as it was before the checker."""
    link: StringProperty()
    material: PointerProperty(type=bpy.types.Material)      # of the object, also when the slot shows that of the mesh


class RETOPRO_PG_uv(bpy.types.PropertyGroup):
    mode: EnumProperty(
        name="UVs", default='AUTO', items=(
            ('AUTO', "Auto Unwrap", "Cut seams along your strokes and where they are needed, then unwrap"),
            ('EXISTING', "Use My UVs", "Keep a UV map that you made yourself")))
    use_seam_strokes: BoolProperty(
        name="Cut at Seam Strokes", description="Put UV seams on the Seam strokes", default=True)
    use_loop_seams: BoolProperty(
        name="Cut at Loop Strokes", description="Put UV seams on the Loop strokes", default=True)
    orient_to_flow: BoolProperty(
        name="Align to Flow Strokes", description="Turn UV islands so that Flow strokes run vertically", default=True)
    seam_angle: FloatProperty(
        name="Seam Angle", description="How far a surface may bend before an automatic seam is placed. Smaller values "
        "give more islands with less stretch; at 180 degrees only your own seams divide the surface",
        default=math.radians(65.0), min=math.radians(1.0), max=math.radians(180.0), subtype='ANGLE')
    margin_px: IntProperty(
        name="Island Gap", description="Empty border around every UV island in pixels of a 2048 map. Two islands are "
        "at least twice as far apart", default=8, min=0, max=64, subtype='PIXEL')
    show_checker: BoolProperty(
        name="Checker", description="Show a checker pattern on the retopo", default=False,
        update=lambda self, context: checker.apply(context))

    # What the checker has replaced. Saved with the file, so that it can be put back after a reload as well.
    checker_low: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    checker_slots: CollectionProperty(type=RETOPRO_PG_uv_slot, options={'HIDDEN'})
    checker_added_slot: BoolProperty(options={'HIDDEN'})


SettingsPG = RETOPRO_PG_uv
CLASSES = (RETOPRO_PG_uv_slot, RETOPRO_PG_uv)
