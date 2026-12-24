# SPDX-License-Identifier: GPL-3.0-or-later
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from ..core import runtime, steps
from ..core.scene import find_low, style_low
from . import api, texts


def _on_display(self, context) -> None:
    style_low(find_low(context), self.display)


def _on_preset_value(self, _context) -> None:
    api.preset_edited(self.id_data)


def _on_engine_choice(self, context) -> None:
    """Engine or Surface Type changed: say at once, or stop saying, that the result is from the other RetoPro engine.

    The notices of the steps are refreshed only when the user moves through the wizard or a job ends, because the full
    check may be slow. This one depends on a switch of the very screen that shows it, and its part of the check is
    cheap, so it is kept up to date here. A notice about the guides or the source comes first and is left alone."""
    scene = self.id_data
    if context.scene != scene or (runtime.stale_scene and runtime.stale_scene != scene.session_uid):
        return                                  # the notices on the screen are those of another scene
    if scene.retopro.wizard.furthest < steps.index('GENERATE'):
        return
    shown = runtime.stale.get('GENERATE', '')
    wanted = texts.SURFACE_CHANGED if api.surface_changed(context) else ''
    if shown == wanted or shown not in ('', texts.SURFACE_CHANGED):
        return
    notices = {step: text for step, text in runtime.stale.items() if step != 'GENERATE'}
    if wanted:
        notices['GENERATE'] = wanted
    runtime.stale, runtime.stale_scene = notices, scene.session_uid
    runtime.tag_redraw()


def _on_surface_type(self, context) -> None:
    api.preset_edited(self.id_data)
    _on_engine_choice(self, context)


class RETOPRO_PG_generate(bpy.types.PropertyGroup):
    engine: EnumProperty(
        name="Engine", description="Which program makes the quads", default='NATIVE', update=_on_engine_choice, items=(
            ('NATIVE', "RetoPro", "Follows your guide strokes"),
            ('QUADRIFLOW', "QuadriFlow", "Blender's own remesher. Ignores guide strokes")))
    surface_type: EnumProperty(
        name="Surface Type",
        description="What kind of shape the high-res mesh is. RetoPro has one engine for each kind",
        default='ORGANIC', update=_on_surface_type, items=(
            ('ORGANIC', "Organic", "Faces, bodies and sculpts: soft shapes with flowing edge loops"),
            ('HARD_SURFACE', "Hard Surface",
             "Machined and architectural shapes whose sharp edges must stay sharp")))
    target_quads: IntProperty(
        name="Quads", description="Wanted number of faces of the whole result",
        default=5000, min=50, max=1000000, soft_max=100000)
    adaptivity: FloatProperty(
        name="Adaptive Density", description="How much smaller quads get on curved areas",
        default=0.5, min=0.0, max=1.0, subtype='FACTOR', update=_on_preset_value)
    anisotropy: FloatProperty(
        name="Stretch", description="How much quads may stretch along flat directions",
        default=0.0, min=0.0, max=1.0, subtype='FACTOR', update=_on_preset_value)
    sharp_angle: FloatProperty(
        name="Sharp Edges", description="Edges with a larger angle than this stay sharp. 180 degrees switches it off",
        default=math.radians(80.0), min=0.0, max=math.pi, subtype='ANGLE', update=_on_preset_value)
    guide_strength: FloatProperty(
        name="Guide Strength", description="How strongly all Flow and Loop strokes pull the edges",
        default=0.8, min=0.0, max=1.0, subtype='FACTOR')
    symmetry_x: BoolProperty(
        name="Symmetry X", description="Remesh the +X half and mirror it across the local X axis of the high-res mesh",
        default=False)
    keep_openings: BoolProperty(
        name="Keep Openings", description="Leave eye sockets, sleeves and other openings open", default=True)
    display: EnumProperty(
        name="Display", description="How the result is drawn", default='WIRE', update=_on_display, items=(
            ('WIRE', "Wire", "Wireframe over the high-res mesh"),
            ('SOLID', "Solid", "Solid surface with its edges"),
            ('HIDDEN', "Hidden", "Do not show the result")))
    show_advanced: BoolProperty(name="Advanced", description="Show more settings", default=False)


SettingsPG = RETOPRO_PG_generate
CLASSES = (RETOPRO_PG_generate,)
