# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto Unwrap: seams, unwrap, orientation, packing, and what to do when the result is not clean.

Everything happens on a temporary copy of the low-res. So the artist's object never enters Edit Mode, its selection,
hidden parts and UV maps are not touched, and a run that fails half-way leaves the previous UVs as they were.
"""
from __future__ import annotations

import contextlib
import math

import bpy
import numpy as np

from ..core.constants import ATTR_AUTO_SEAM, UV_LAYER_NAME
from ..core.job import JobError
from . import layout, seams
from .topology import Topology

ATTEMPTS = 3                        # how often bad faces are cut out before Smart UV Project takes over
PACK_TRIES = 5                      # how often a margin is tried before Blender's own search takes over
DIVERGED_CHARTS = 8                 # how many charts may be unwrapped apart from the others
_WORK_NAME = "RetoPro UV Work"
_WORK_LAYER = "RetoProUVWork"


def flags(collection, name: str) -> np.ndarray:
    values = np.zeros(len(collection), bool)
    collection.foreach_get(name, values)
    return values


def automatic_seams(me) -> np.ndarray:
    """Mask of the edges that an earlier Auto Unwrap has marked."""
    ours = me.attributes.get(ATTR_AUTO_SEAM)
    if ours is None or ours.domain != 'EDGE' or ours.data_type != 'BOOLEAN' or len(ours.data) != len(me.edges):
        return np.zeros(len(me.edges), bool)
    return flags(ours.data, 'value')


class _Work:
    """The temporary object and the few Blender operators that are run on it."""

    def __init__(self, ob, topo: Topology) -> None:
        self.ob = ob
        # Each iteration takes seconds on a large mesh and Blender cannot be used meanwhile. 10 instead of 50 iterations
        # cost about 0.1% of stretch (13000 quads: 1.0045 instead of 1.0034).
        self.iterations = min(50, max(10, 500_000 // max(len(ob.data.polygons), 1)))
        self.topo = topo

    @property
    def uv(self) -> np.ndarray:
        values = np.empty(len(self.ob.data.loops) * 2, np.float32)
        self.ob.data.uv_layers[_WORK_LAYER].uv.foreach_get('vector', values)
        return values.reshape(-1, 2).astype(np.float64)

    @uv.setter
    def uv(self, values: np.ndarray) -> None:
        self.ob.data.uv_layers[_WORK_LAYER].uv.foreach_set('vector', values.astype(np.float32).ravel())

    def set_seams(self, seam: np.ndarray) -> None:
        self.chart = self.topo.charts(seam)
        self.ob.data.edges.foreach_set('use_seam', seam)

    @contextlib.contextmanager
    def _editing(self, faces: np.ndarray | None = None):
        """Edit Mode with everything selected. With `faces`, the others are hidden meanwhile and so left alone.
        Selecting only these would not do: when the UV selection follows the mesh, uv.select_all selects all that
        is visible."""
        me = self.ob.data
        shown = np.ones(len(me.polygons), bool) if faces is None else faces
        corner, edge, total = (np.empty(n, np.int32) for n in (len(me.loops), len(me.loops), len(me.polygons)))
        me.loops.foreach_get('vertex_index', corner)
        me.loops.foreach_get('edge_index', edge)
        me.polygons.foreach_get('loop_total', total)
        loops = np.repeat(shown, total)
        for collection, index in ((me.vertices, corner[loops]), (me.edges, edge[loops]), (me.polygons, shown)):
            hidden = np.ones(len(collection), bool)
            hidden[index] = False
            collection.foreach_set('hide', hidden)
            collection.foreach_set('select', ~hidden)
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            bpy.ops.mesh.select_all(action='SELECT')
            bpy.ops.uv.select_all(action='SELECT')
            yield
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')

    def unwrap(self, faces: np.ndarray | None = None) -> None:
        rest = np.ones(self.topo.face_count, bool) if faces is None else faces
        # The other methods flip faces (docs/research/bake-api.md, section 2). But this one can run away on a chart with
        # tiny edges. Blender scales all charts together, so that chart would crush the others to nothing.
        self._unwrap(rest, 'MINIMUM_STRETCH')
        for _ in range(DIVERGED_CHARTS):
            chart = layout.diverged(self.topo, self.uv, np.where(rest, self.chart, -1))
            if chart < 0:
                break
            alone = rest & (self.chart == chart)
            rest = rest & ~alone
            if rest.any():
                self._unwrap(rest, 'MINIMUM_STRETCH')
            self._unwrap(alone, 'CONFORMAL')
        with self._editing():
            self._run(bpy.ops.uv.average_islands_scale)

    def _unwrap(self, faces: np.ndarray, method: str) -> None:
        with self._editing(faces):
            self._run(bpy.ops.uv.unwrap, method=method, iterations=self.iterations, fill_holes=True,
                      correct_aspect=False, margin=0.0)

    def smart_project(self, faces: np.ndarray) -> None:
        with self._editing(faces):
            self._run(bpy.ops.uv.smart_project, angle_limit=math.radians(66), island_margin=0.0, correct_aspect=False)
        with self._editing():
            self._run(bpy.ops.uv.average_islands_scale)

    def pack(self, margin: float, rotate: bool, shape: str = 'CONCAVE') -> None:
        """Pack with `margin` around every island, as a share of the map. Blender's margin method for that, FRACTION,
        searches so long for the right scale that it took most of the time of an unwrap. The margin of ADD shrinks
        together with the islands, and the side of the packed square grows evenly with it, so two or three packings
        find the same result."""
        start = self.uv
        length = self._length(start)
        added = last = side = 0.0
        growth = 2.0 * math.sqrt(layout.islands(self.topo, start)[0].max() + 1)     # of the side, per unit of margin
        for _ in range(PACK_TRIES):
            self.uv = start
            self._pack(margin_method='ADD', margin=added, rotate=rotate, shape_method=shape)
            before, side = side, length / max(self._length(self.uv), 1e-30)
            if margin * side <= added <= 1.1 * margin * side:
                return
            if before and added > last:
                growth = max((side - before) / (added - last), 0.0)
            room = 1.0 - 1.04 * margin * growth                 # 4% more than wanted, so as not to end just below it
            if room < .1:
                break
            last, added = added, 1.04 * margin * (side - growth * added) / room
        self.uv = start
        self._pack(margin_method='FRACTION', margin=margin, rotate=rotate, shape_method=shape)

    def _pack(self, **options) -> None:
        with self._editing():
            self._run(bpy.ops.uv.pack_islands, **options)

    def _length(self, uv: np.ndarray) -> float:
        """Length of all face sides in the map, to compare the scale of two maps."""
        return float(np.linalg.norm(uv[self.topo.loop_next] - uv, axis=1).sum())

    @staticmethod
    def _run(operator, **options) -> None:
        if 'FINISHED' not in operator(**options):
            raise JobError("Blender could not unwrap this mesh")


@contextlib.contextmanager
def _work_object(context, topo: Topology, me):
    """A copy of the mesh in the normalised space of `topo`, active and alone in the selection. Undone at the end."""
    layer = context.view_layer
    selected, active = [o for o in layer.objects if o.select_get(view_layer=layer)], layer.objects.active
    copy = me.copy()
    ob = None
    try:
        copy.name = _WORK_NAME
        ob = bpy.data.objects.new(_WORK_NAME, copy)
        if copy.shape_keys is not None:
            ob.shape_key_clear()
        copy.materials.clear()
        while copy.uv_layers:
            copy.uv_layers.remove(copy.uv_layers[0])
        copy.vertices.foreach_set('co', topo.co.astype(np.float32).ravel())
        copy.uv_layers.new(name=_WORK_LAYER, do_init=False)
        copy.update()
        context.scene.collection.objects.link(ob)
        # Without an area, because the operators skip objects that the viewport hides, for example in local view.
        with context.temp_override(area=None, region=None):
            for other in selected:                      # Edit Mode would open them all
                other.select_set(False, view_layer=layer)
            ob.select_set(True, view_layer=layer)
            layer.objects.active = ob
            yield _Work(ob, topo)
    finally:
        if ob is not None:
            bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(copy)
        for other in selected:
            other.select_set(True, view_layer=layer)
        layer.objects.active = active


def _pieces(topo: Topology, faces: np.ndarray, seam: np.ndarray) -> np.ndarray:
    """`seam` plus the outlines of `faces`, so that they become islands of their own."""
    return seam | seams.borders_of(topo, faces.astype(np.int64))


def _place(work: _Work, topo: Topology, strokes, margin: float, force: bool = False) -> tuple[layout.Measured, int]:
    """Turn and pack the islands and measure the result. Packing is slow, so islands that are not clean in themselves
    are measured without it, unless `force` is set. What is measured is always the map with its triangles without
    area laid flat (`layout.straighten`), and the packed map is kept that way."""
    turned, followed = layout.orient(topo, work.uv, strokes)
    work.uv = turned
    apart = layout.measure(topo, layout.straighten(topo, _spread(topo, turned)))
    if apart.bad.any() and not force:                   # these repairs do not depend on where the islands lie
        return apart, followed
    work.pack(margin, rotate=not followed)
    work.uv = layout.straighten(topo, work.uv)
    found = layout.measure(topo, work.uv)
    if found.crossed or found.report['out_of_bounds']:
        # Boxes waste more space but are safe.
        packed = work.uv
        work.uv = turned
        work.pack(margin, rotate=False, shape='AABB')
        work.uv = layout.straighten(topo, work.uv)
        boxes = layout.measure(topo, work.uv)
        if not (boxes.crossed or boxes.report['out_of_bounds']):
            return boxes, followed
        work.uv = packed
    return found, followed


def _spread(topo: Topology, uv: np.ndarray) -> np.ndarray:
    """All islands apart from each other on a grid, to see whether one overlaps itself."""
    island, _ = layout.islands(topo, uv)
    corner = island[topo.loop_face]
    count = int(corner.max()) + 1
    low, high = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
    np.minimum.at(low, corner, uv)
    np.maximum.at(high, corner, uv)
    columns = math.ceil(math.sqrt(count))
    cell = max(float((high - low).max()), 1e-30) * 1.05
    place = np.stack([np.arange(count) % columns, np.arange(count) // columns], 1)
    return ((uv - low[corner]) / cell + place[corner] + .02) / columns


def auto_unwrap(context, low, *, strokes, angle: float, margin: float) -> dict:
    """Unwrap `low` into its map RetoProUV. `strokes` are world-space strokes; LOOP and SEAM are cut, FLOW turns the
    islands. Returns the report of `api.validate` with a few more entries."""
    me = low.data
    if not len(me.polygons):
        raise JobError(f"'{low.name}' has no faces")
    target = me.uv_layers.get(UV_LAYER_NAME)
    if target is None and len(me.uv_layers) >= 8:
        raise JobError("The retopo already has 8 UV maps, the most that Blender allows. Remove one of them")

    topo = Topology(me, low.matrix_world)
    if topo.face_area.sum() <= 0:
        raise JobError(f"The faces of '{low.name}' have no area")
    marked = flags(me.edges, 'use_seam') & ~automatic_seams(me)          # by the artist
    drawn, missed = seams.forced_seams(topo, [s for s in strokes if s.kind in ('SEAM', 'LOOP')])
    flow = [s for s in strokes if s.kind == 'FLOW']
    # Edges between more than two faces, or between faces that look opposite ways, must be cut for Blender as well.
    unusable = (topo.edge_uses > 1) & ~topo.joined
    seam = seams.auto_seams(topo, marked | drawn | unusable, angle)
    repaired = projected = 0
    with _work_object(context, topo, me) as work:
        def split(bad: np.ndarray, affected: np.ndarray) -> None:
            nonlocal seam, repaired
            repaired += 1
            seam = seams.cut_to_disks(topo, _pieces(topo, bad, seam))
            work.set_seams(seam)
            work.unwrap(affected)

        def project(_bad: np.ndarray, affected: np.ndarray) -> None:
            nonlocal projected
            projected = len(np.unique(found.island[affected]))
            work.smart_project(affected)

        def unfold(bad: np.ndarray, _affected: np.ndarray) -> None:     # single faces that are folded in themselves
            work.uv = layout.unfold(topo, work.uv, bad)

        work.set_seams(seam)
        work.unwrap()
        # Unfolding more than once, because the packed map can show overlaps that were too small to see before.
        repairs = [split] * ATTEMPTS + [project] + [unfold] * 3
        for i in range(len(repairs) + 1):
            found, followed = _place(work, topo, flow, margin, force=i == len(repairs))
            if i == len(repairs) or not found.bad.any():
                break
            repairs[i](found.bad, np.isin(found.island, np.unique(found.island[found.bad])))
        uv = work.uv

    automatic = (seam | found.split) & ~marked
    if target is None:
        target = me.uv_layers.new(name=UV_LAYER_NAME, do_init=False)
        if target is None:
            raise JobError("Blender could not add a UV map to the retopo")
    me.uv_layers[UV_LAYER_NAME].uv.foreach_set('vector', uv.astype(np.float32).ravel())
    me.edges.foreach_set('use_seam', marked | automatic)
    old = me.attributes.get(ATTR_AUTO_SEAM)
    if old is not None:
        me.attributes.remove(old)
    me.attributes.new(ATTR_AUTO_SEAM, 'BOOLEAN', 'EDGE').data.foreach_set('value', automatic)
    layer = me.uv_layers[UV_LAYER_NAME]                 # looked up again: adding an attribute moves the others
    me.uv_layers.active = layer
    layer.active_render = True
    me.update()
    return {**found.report, 'oriented': followed, 'missed_strokes': missed, 'repairs': repaired,
            'projected_islands': projected}
