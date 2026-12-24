# SPDX-License-Identifier: GPL-3.0-or-later
"""Scenes and measurements of the end-to-end tests (ARCHITECTURE section 12.5).

Used by test_full_path.py in the test Blender and by installed_run.py, which runs in another Blender with the addon
installed from the zip. Nothing here imports the addon: every function takes the objects, modules or arrays it needs,
and measures the result itself instead of believing a report.

The two models:

- organic: `assets.sculpt(300000)` with its colour attribute, turned and scaled unevenly, and `assets.sculpt_strokes()`;
- hard surface: the L-bracket of tests/stress/hard_surface.py, turned, whose sharp edges are known by formula.
"""
from __future__ import annotations

import os
import sys

import bpy
import numpy as np
from mathutils import Euler, Matrix, kdtree
from mathutils.bvhtree import BVHTree

import assets

STRESS = os.path.join(assets.TESTS, 'stress')

SCULPT_TRIANGLES = 300000
# Turned and scaled unevenly, without shear: the mirror plane of the model stays a plane of the world.
ORGANIC_MATRIX = Matrix.LocRotScale((3.0, -2.0, 1.5), Euler((0.3, -0.5, 0.8)), (1.3, 1.0, 0.85))
HARD_MATRIX = Matrix.LocRotScale((-2.0, 1.0, 0.5), Euler((0.2, 0.6, -0.4)), None)
HARD_SCENE = 'bracket'
# Pixel type and channels of the map files with the default formats.
MAPS = {'NORMAL': ('uint16', 3), 'HEIGHT': ('float', 1), 'AO': ('uint8', 1), 'COLOR': ('uint8', 3)}


# -- arrays ----------------------------------------------------------------------------------------------------------

def get(collection, name: str, width: int, dtype=np.float32) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width)


def apply(matrix, points) -> np.ndarray:
    """`points` moved by a 4 x 4 matrix, float64."""
    m = np.array(matrix, np.float64)
    return np.asarray(points, np.float64) @ m[:3, :3].T + m[:3, 3]


def world_co(obj) -> np.ndarray:
    bpy.context.view_layer.update()
    return apply(obj.matrix_world, get(obj.data.vertices, 'co', 3))


def world_triangles(obj) -> tuple[np.ndarray, np.ndarray]:
    """Vertices in world space and triangles of the base mesh of an object without modifiers."""
    me = obj.data
    me.calc_loop_triangles()
    return world_co(obj), get(me.loop_triangles, 'vertices', 3, np.int32)


def faces_of(me) -> tuple[np.ndarray, np.ndarray]:
    """(corners, offsets) of a mesh, as in an .rpmesh file."""
    corners = get(me.loops, 'vertex_index', 1, np.int32).ravel()
    return corners, np.append(get(me.polygons, 'loop_start', 1, np.int32).ravel(), len(corners))


def topology(me) -> dict:
    """Counted on the mesh itself: faces by size, and edges by the number of faces that use them."""
    sizes = np.diff(faces_of(me)[1])
    uses = np.bincount(get(me.loops, 'edge_index', 1, np.int32).ravel(), minlength=len(me.edges))
    return {'vertices': len(me.vertices), 'faces': len(sizes), 'quads': int((sizes == 4).sum()),
            'tris': int((sizes == 3).sum()), 'larger': int((sizes > 4).sum()),
            'boundary_edges': int((uses == 1).sum()), 'nonmanifold_edges': int((uses > 2).sum()),
            'loose_edges': int((uses == 0).sum())}


def uv_faults(me, layer: str, resolution: int = 1024) -> dict:
    """Counted on the UV map itself, without the addon's validator: faces that are mirrored in the map (negative area),
    faces without area, faces with a corner outside 0 to 1, and the texels of a `resolution` map whose centre lies
    inside more than one triangle. A centre exactly on an edge is inside no triangle, so neighbours never share one."""
    uv = get(me.uv_layers[layer].uv, 'vector', 2).astype(np.float64)
    start = get(me.polygons, 'loop_start', 1, np.int32).ravel()
    size = get(me.polygons, 'loop_total', 1, np.int32).ravel()
    face = np.repeat(np.arange(len(start)), size)
    following = np.arange(len(uv)) + 1
    following[start + size - 1] = start
    p, q = uv, uv[following]
    area = np.bincount(face, p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0], len(start)) / 2
    outside = np.bincount(face, ((uv < 0) | (uv > 1)).any(1), len(start)) > 0
    me.calc_loop_triangles()
    count = np.zeros((resolution, resolution), np.int32)
    for a, b, c in uv[get(me.loop_triangles, 'loops', 3, np.int32)] * resolution:
        low = np.clip(np.floor(np.minimum(np.minimum(a, b), c)).astype(int) - 1, 0, resolution - 1)
        high = np.clip(np.ceil(np.maximum(np.maximum(a, b), c)).astype(int) + 1, 0, resolution - 1)
        x, y = np.meshgrid(np.arange(low[0], high[0] + 1) + .5, np.arange(low[1], high[1] + 1) + .5)
        side = [(v[0] - u[0]) * (y - u[1]) - (v[1] - u[1]) * (x - u[0]) for u, v in ((a, b), (b, c), (c, a))]
        inside = ((side[0] > 0) & (side[1] > 0) & (side[2] > 0)) | ((side[0] < 0) & (side[1] < 0) & (side[2] < 0))
        count[low[1]:high[1] + 1, low[0]:high[0] + 1] += inside
    used = int((count > 0).sum())
    return {'flipped': int((area < 0).sum()), 'zero_area': int((area == 0).sum()), 'outside': int(outside.sum()),
            'overlapping_texels': int((count > 1).sum()), 'used_texels': used,
            'used_share': round(used / resolution ** 2, 4)}


def unmirrored(points, tolerance: float) -> int:
    """How many of the points have no partner at (-x, y, z) within `tolerance`."""
    tree = kdtree.KDTree(len(points))
    for i, p in enumerate(points):
        tree.insert(p, i)
    tree.balance()
    return sum(tree.find((-p[0], p[1], p[2]))[2] > tolerance for p in points.tolist())


def distance_to_segments(points, segments) -> np.ndarray:
    """Distance of every point to the nearest of the segments (n, 2, 3)."""
    a, d = segments[:, 0], segments[:, 1] - segments[:, 0]
    out = np.empty(len(points))
    for i, p in enumerate(points):
        t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-30), 0, 1)
        out[i] = np.linalg.norm(p - a - d * t[:, None], axis=1).min()
    return out


def seam_share(low, points_world) -> tuple[float, int, float]:
    """Share of the points of a stroke that lie within one mean edge of a seam edge of `low` (ARCHITECTURE 9.3: "within
    one edge" is the mean edge length of the low-res). Also the number of seam edges and that mean edge."""
    co, ends = world_co(low), get(low.data.edges, 'vertices', 2, np.int32)
    edge = float(np.linalg.norm(co[ends[:, 0]] - co[ends[:, 1]], axis=1).mean())
    seams = co[ends[get(low.data.edges, 'use_seam', 1, bool).ravel()]]
    if not len(seams):
        return 0.0, 0, edge
    return float((distance_to_segments(np.asarray(points_world, np.float64), seams) <= edge).mean()), len(seams), edge


# -- the two models --------------------------------------------------------------------------------------------------

def select_only(obj) -> None:
    """What the artist does before Use Selected: click the object."""
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def sculpt_source(name: str = 'Sculpt', n_tris: int = SCULPT_TRIANGLES):
    obj = assets.sculpt_object(name, n_tris)
    obj.matrix_world = ORGANIC_MATRIX
    bpy.context.view_layer.update()
    return obj


def sculpt_strokes_world(matrix=ORGANIC_MATRIX) -> list[tuple[str, bool, np.ndarray, float]]:
    """`assets.sculpt_strokes()` on the transformed object: (kind, closed, world points, density multiplier)."""
    return [(s.kind, s.closed, apply(matrix, s.points), s.size_multiplier) for s in assets.sculpt_strokes()]


def add_sculpt_strokes(guides_api, context, matrix=ORGANIC_MATRIX) -> dict[int, str]:
    """Draw the strokes through the addon's own `add_stroke`. Returns id -> kind."""
    ids = {}
    for kind, closed, points, multiplier in sculpt_strokes_world(matrix):
        ids[guides_api.add_stroke(context, kind, points, closed=closed, density=multiplier)] = kind
    return ids


def hard_surface_module():
    """tests/stress/hard_surface.py: the hard-surface scenes with their feature curves, and the metric for them."""
    if STRESS not in sys.path:
        sys.path.append(STRESS)
    import hard_surface
    return hard_surface


def hard_source(name: str = 'Bracket'):
    """(object, scene): the bracket with a rigid transform, and its description with the true sharp curves."""
    scene = hard_surface_module().scene(HARD_SCENE, 'fine')
    obj = assets.to_object(name, scene.co, scene.tris)
    obj.matrix_world = HARD_MATRIX
    bpy.context.view_layer.update()
    return obj, scene


def sharp_edges(scene, source, low, target: int, sharp_angle: float = 60.0) -> dict:
    """The row that `hard_surface.py --check` would have for this result: its `measure` of the low-res, taken in the
    space of the source, where the feature curves of the scene are, plus the thresholds that the row misses."""
    module = hard_surface_module()
    co = apply(source.matrix_world.inverted(), world_co(low))
    row = {'scene': scene.name, 'variant': scene.variant, 'target': target,
           **module.measure(scene, co, *faces_of(low.data), sharp_angle)}
    row['misses'] = module.misses(row)
    return row


# -- baked maps ------------------------------------------------------------------------------------------------------

def read_image(path: str) -> tuple[np.ndarray, str]:
    """(h, w, channels) float32 with row 0 at v = 0, and the pixel type of the file."""
    import OpenImageIO as oiio
    source = oiio.ImageInput.open(path)
    if source is None:
        raise AssertionError(f'{path}: {oiio.geterror()}')
    pixels, depth = source.read_image('float'), str(source.spec().format)
    source.close()
    return np.flipud(pixels.reshape(pixels.shape[0], pixels.shape[1], -1)), depth


def bilinear(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    size = np.array([image.shape[1], image.shape[0]])
    p = np.clip(uv * size - .5, 0, size - 1.001)
    i = p.astype(int)
    f = p - i
    x, y, fx, fy = i[:, 0], i[:, 1], f[:, :1], f[:, 1:]
    return ((image[y, x] * (1 - fx) + image[y, x + 1] * fx) * (1 - fy)
            + (image[y + 1, x] * (1 - fx) + image[y + 1, x + 1] * fx) * fy)


def to_srgb(c) -> np.ndarray:
    c = np.asarray(c, float)
    return np.where(c <= .0031308, 12.92 * c, 1.055 * np.maximum(c, 0) ** (1 / 2.4) - .055)


class Samples:
    """Random points on the low-res, their place in the UV map, and the point of the source that a bake ray from each
    one finds: from the cage inwards along the interpolated normal, as far as the cage's ray distance."""

    def __init__(self, low, source, cage: dict, layer: str, count: int = 20000) -> None:
        me = low.data
        me.calc_loop_triangles()
        verts = get(me.loop_triangles, 'vertices', 3, np.int32)
        loops = get(me.loop_triangles, 'loops', 3, np.int32)
        co = world_co(low)[verts]
        rng = np.random.default_rng(1)
        area = np.linalg.norm(np.cross(co[:, 1] - co[:, 0], co[:, 2] - co[:, 0]), axis=1)
        tri = rng.choice(len(area), count, p=area / area.sum())
        r = rng.random((count, 2))
        r[r.sum(1) > 1] = 1 - r[r.sum(1) > 1]
        bary = np.stack([1 - r.sum(1), r[:, 0], r[:, 1]], 1)

        def lerp(corner_values):
            return np.einsum('ij,ijk->ik', bary, corner_values[tri])
        rotation = np.array(low.matrix_world, float)[:3, :3].T
        normal = lerp(get(me.corner_normals, 'vector', 3).astype(float)[loops]) @ rotation
        self.point = lerp(co)
        self.normal = normal / np.linalg.norm(normal, axis=1, keepdims=True)
        self.uv = lerp(get(me.uv_layers[layer].uv, 'vector', 2).astype(float)[loops])

        world, tris = world_triangles(source)
        tree = BVHTree.FromPolygons(world.tolist(), tris.tolist(), all_triangles=True)
        start = self.point + self.normal * cage['extrusion']
        self.height, self.hit = np.full(count, np.nan), np.zeros((count, 3))
        for i, (a, d) in enumerate(zip(start.tolist(), (-self.normal).tolist())):
            where, _normal, _index, distance = tree.ray_cast(a, d, cage['ray_distance'])
            if where is not None:
                self.height[i], self.hit[i] = cage['extrusion'] - distance, where
        self.ok = np.isfinite(self.height)
        self.local = apply(source.matrix_world.inverted(), self.hit)     # the hits in the source's own space

    def color_error(self, image: np.ndarray, color) -> np.ndarray:
        """In 1/255, per sample and channel. `color` gives linear RGB for positions in the source's own space."""
        return np.abs(bilinear(image, self.uv)[:, :3] - to_srgb(color(self.local)))[self.ok] * 255

    def height_error(self, image: np.ndarray, midlevel: float = 0.0, scale: float = 1.0) -> np.ndarray:
        return np.abs((bilinear(image, self.uv)[:, 0] - midlevel) * scale - self.height)[self.ok]

    def values(self, image: np.ndarray) -> np.ndarray:
        """The image where the surface is: one row per sample."""
        return bilinear(image, self.uv)
