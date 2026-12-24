# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from ..core import runtime
from ..core.constants import KIND_LABELS
from ..core.job import JobError
from . import api

_DESCRIPTIONS = {
    'FLOW': "Edges run along the stroke",
    'LOOP': "An edge loop lies on the stroke",
    'DENSITY': "Smaller quads where you paint",
    'SEAM': "The UV map is cut here",
}


def _on_value(name: str):
    """Blender does not tell when a stroke was drawn. So when a setting changes, the strokes drawn until now get the
    values that were in force before."""
    def update(self, context) -> None:
        api.stamp_new_strokes(context)
        setattr(self, f"shadow_{name}", getattr(self, name))
    return update


def _on_kind(self, context) -> None:
    api.stamp_new_strokes(context)
    name = f"show_{self.active_kind.lower()}"
    if not getattr(self, name):
        setattr(self, name, True)                       # Blender refuses to draw on a hidden layer
    try:
        api.change_marker(context)
    except (JobError, RuntimeError) as ex:              # an exception in a callback would only reach the console
        runtime.set_message('ERROR', str(ex))


def _on_radius(_self, context) -> None:
    api.change_marker(context, size_only=True)


def _on_ring_gap(_self, context) -> None:
    api.ring_gap_changed(context)


def _on_show(_self, context) -> None:
    api.show_kinds(context)


class RETOPRO_PG_guides(bpy.types.PropertyGroup):
    active_kind: EnumProperty(
        name="Marker", description="Type of the strokes that you draw", default='FLOW', update=_on_kind,
        items=tuple((kind, label, _DESCRIPTIONS[kind]) for kind, label in KIND_LABELS.items()))
    mirror_x: BoolProperty(
        name="Mirror X", description="Mirror the strokes across the local X axis of the high-res mesh", default=False,
        update=_on_show)
    strength: FloatProperty(
        name="Strength", description="How strongly new Flow and Loop strokes pull the edges",
        default=1.0, min=0.0, max=1.0, subtype='FACTOR', update=_on_value('strength'))
    influence: FloatProperty(
        name="Influence", description="Reach of new Flow and Loop strokes, in quads", default=5.0, min=0.5, max=10.0,
        update=_on_value('influence'))
    density: FloatProperty(
        name="Quad Size", description="Size of the quads under new Density strokes, compared with the rest. "
        "Below 1 is finer. Above 1 is coarser, which is experimental",
        default=0.5, min=0.25, max=2.0, soft_max=1.0, update=_on_value('density'))
    density_radius: FloatProperty(
        name="Brush Radius", description="Radius of the Density brush as a share of the size of the mesh",
        default=0.06, min=0.01, max=0.3, update=_on_radius)
    ring_gap: FloatProperty(
        name="Ring Close Gap", description="Widest gap that is closed when you draw a Loop or Seam ring as separate "
        "strokes from two views, as a share of the size of the mesh: 0.25 is 25%. Larger closes such rings more often, "
        "but may join strokes that you meant to keep separate. 0 never joins two strokes",
        default=0.25, min=0.0, max=1.0, soft_min=0.05, soft_max=0.5, subtype='FACTOR', update=_on_ring_gap)
    show_flow: BoolProperty(name="Flow", description="Show Flow strokes", default=True, update=_on_show)
    show_loop: BoolProperty(name="Loop", description="Show Loop strokes", default=True, update=_on_show)
    show_density: BoolProperty(name="Density", description="Show Density strokes", default=True, update=_on_show)
    show_seam: BoolProperty(name="Seam", description="Show Seam strokes", default=True, update=_on_show)
    # The values that were in force before the last change, for strokes that are not stamped yet.
    shadow_strength: FloatProperty(default=1.0, options={'HIDDEN'})
    shadow_influence: FloatProperty(default=5.0, options={'HIDDEN'})
    shadow_density: FloatProperty(default=0.5, options={'HIDDEN'})
    # What must be restored when drawing ends. Not empty means that drawing is in progress.
    session_json: StringProperty(options={'HIDDEN'})


SettingsPG = RETOPRO_PG_guides
CLASSES = (RETOPRO_PG_guides,)
