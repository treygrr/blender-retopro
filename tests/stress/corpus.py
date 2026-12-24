# SPDX-License-Identifier: GPL-3.0-or-later
"""Stress corpus: realistic, hard input meshes with the guide strokes an artist would plausibly draw on them.

    co, tris, strokes, notes = make('head')              # or make('head', size=1_000_000)

`CORPUS` maps a name to an `Entry`. Conventions are those of tests/assets.py: float32 (n, 3) and int32 (m, 3) arrays,
counter-clockwise seen from outside, symmetric in x, the face looks along -Y, strokes as `core.exchange.Stroke`.
`size` is the wanted number of triangles, met within a few percent where the shape allows it (see README.md).
Everything has a fixed seed. The module needs Blender's Python: strokes are cast onto the mesh with mathutils, and
some shapes are made by Blender's own boolean, remesh and decimate modifiers, because their artefacts are the point.

`notes` is a dict:
    about        one line: what is hard about this mesh
    symmetry     (nx, ny, nz, d) of the mirror plane, or None when symmetry makes no sense
    preset       'CUSTOM', 'ORGANIC' or 'HARD_SURFACE': the engine settings that fit (ARCHITECTURE 9.2)
    closed       True when a perfect result has no boundary edge
    openings     number of deliberate openings, large and small
    islands      number of separate parts by construction, or None when the defects make that a matter of definition
    dirty        True when the input itself is broken (non-manifold, unwelded, self-intersecting...)
"""
from __future__ import annotations

import math
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

HERE = os.path.dirname(os.path.realpath(__file__))
if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))
import assets  # noqa: E402

SEED = 7
RADIUS_IN_EDGES = 5.0                              # what the addon sends for FLOW and LOOP
_BASE_TRIS = 400_000                               # above this, a coarser mesh is subdivided and projected again
MIRROR = (1.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True)
class Entry:
    name: str
    build: Callable
    size: int
    quick: bool
    about: str


CORPUS: dict[str, Entry] = {}


def register(name: str, size: int, quick: bool = True, **fixed):
    """Decorator. The function takes `size` (and `fixed`) and returns co, tris, strokes, notes."""
    def add(function):
        about = ' '.join(function.__doc__.split())
        CORPUS[name] = Entry(name, lambda n: function(n, **fixed), size, quick, about)
        return function
    return add


def names(quick: bool = False) -> list[str]:
    return [e.name for e in CORPUS.values() if e.quick or not quick]


def make(name: str, size: int | None = None):
    """(co, tris, strokes, notes) of a registered mesh."""
    entry = CORPUS[name]
    co, tris, strokes, notes = entry.build(int(size or entry.size))
    full = dict(about=entry.about, symmetry=MIRROR, preset='CUSTOM', closed=True, openings=0, islands=1, dirty=False)
    full.update(notes)
    return (np.ascontiguousarray(co, np.float32) + 0.0, np.ascontiguousarray(tris, np.int32), strokes, full)


# -- vectors and noise -----------------------------------------------------------------------------------------------

_unit = assets._unit


def _v(*xyz) -> np.ndarray:
    return np.array(xyz, float)


def _hash(cell: np.ndarray, seed: int) -> np.ndarray:
    """(n, 3) integer cells -> (n, 3) pseudo-random numbers in 0..1."""
    c = cell.astype(np.int64)
    h = (c[:, 0] * 73856093) ^ (c[:, 1] * 19349663) ^ (c[:, 2] * 83492791) ^ (seed * 2654435761)
    out = np.empty(cell.shape)
    for k in range(3):
        q = (h + k * 0x9E3779B9).astype(np.uint32)
        for shift, factor in ((16, 0x45D9F3B), (15, 0x2C1B3C6D), (16, 0x297A2D39)):
            q = (q ^ (q >> np.uint32(shift))) * np.uint32(factor)
        out[:, k] = (q ^ (q >> np.uint32(15))) / 4294967296.0
    return out


def _noise(p: np.ndarray, wavelength, seed: int) -> np.ndarray:
    """Gradient noise, roughly -1..1. `wavelength` may be one number per axis."""
    p = p / wavelength + 100.5
    cell = np.floor(p)
    f = p - cell
    w = f * f * f * (f * (f * 6 - 15) + 10)
    total = np.zeros(len(p))
    for corner in np.ndindex(2, 2, 2):
        c = np.array(corner)
        gradient = _hash(cell + c, seed) * 2 - 1
        total += np.where(c, w, 1 - w).prod(1) * ((f - c) * gradient).sum(1)
    return total * 1.6


def _pits(p: np.ndarray, spacing: float, seed: int) -> np.ndarray:
    """Distance to the nearest of randomly scattered points, in units of their spacing."""
    p = p / spacing + 100.5
    low = np.floor(p - .5)
    best = np.full(len(p), 9.0)
    for corner in np.ndindex(2, 2, 2):
        cell = low + corner
        best = np.minimum(best, ((cell + .2 + .6 * _hash(cell, seed) - p) ** 2).sum(1))
    return np.sqrt(best)


# -- signed distance functions: negative inside. `p` is (n, 3) -------------------------------------------------------

def _smin(a, b, k):
    h = np.maximum(k - np.abs(a - b), 0) / k
    return np.minimum(a, b) - h * h * k * .25


def _smax(a, b, k):
    return -_smin(-a, -b, k)


def _cone(p, a, b, ra, rb=None):
    """Capsule whose radius runs from ra to rb."""
    a, b = np.asarray(a, p.dtype), np.asarray(b, p.dtype)
    ab = b - a
    t = np.clip((p - a) @ ab / (ab @ ab), 0, 1)
    return np.linalg.norm(p - a - t[:, None] * ab, axis=1) - (ra + t * ((ra if rb is None else rb) - ra))


def _ellipsoid(p, c, r):
    q = p - np.asarray(c, p.dtype)
    r = np.asarray(r, p.dtype)
    k0 = np.linalg.norm(q / r, axis=1)
    k1 = np.linalg.norm(q / (r * r), axis=1)
    return np.where(k0 < .3, (k0 - 1) * r.min(), k0 * (k0 - 1) / np.maximum(k1, 1e-9))


def _plate(across, outline, half, round_):
    """A sheet `2 * half` thick whose 2D outline has the distance `outline`, with rounded rims."""
    a, b = np.abs(across) - half + round_, outline + round_
    return np.minimum(np.maximum(a, b), 0) + np.hypot(np.maximum(a, 0), np.maximum(b, 0)) - round_


def _fold(p):
    """|x|: makes any function even in x."""
    return np.column_stack([np.abs(p[:, 0]), p[:, 1:]])


# -- meshing of distance functions -----------------------------------------------------------------------------------

def _gradient(f, p, h):
    g = np.zeros_like(p)
    for k in ((1, -1, -1), (-1, -1, 1), (-1, 1, -1), (1, 1, 1)):
        k = np.array(k, p.dtype)
        g += k * f(p + h * k)[:, None]
    return g / (4 * h)


def _project(f, p, h, steps=4):
    """Move points onto f = 0."""
    for _ in range(steps):
        g = _gradient(f, p, h * .05)
        move = f(p) / np.maximum((g * g).sum(1), .05)
        move *= np.minimum(1, .7 * h / np.maximum(np.abs(move) * np.linalg.norm(g, axis=1), 1e-30))
        p = p - g * move[:, None]
    return p


def _nets(f, lo, hi, h):
    """Naive surface nets of f = 0 on a grid with spacing h, projected onto the surface."""
    block = 12
    lo = np.asarray(lo, float) - 2.5 * h
    count = np.ceil((np.asarray(hi, float) + 2.5 * h - lo) / (h * block)).astype(int)
    where = np.stack(np.meshgrid(*[np.arange(c) for c in count], indexing='ij'), -1).reshape(-1, 3)
    centre = f((lo + (where + .5 - .5 / block) * block * h).astype(np.float32))
    active = np.abs(centre) < 1.5 * block * h                     # the half diagonal is 0.87 blocks
    grid = np.where(centre < 0, -1, 1).astype(np.float32).reshape(count)
    for axis in range(3):
        grid = grid.repeat(block, axis)
    inner = np.stack(np.meshgrid(*[np.arange(block)] * 3, indexing='ij'), -1).reshape(-1, 3)
    for part in np.array_split(where[active], max(1, active.sum() // 400)):
        index = (part[:, None] * block + inner).reshape(-1, 3)
        grid[tuple(index.T)] = f((lo + index * h).astype(np.float32))
    inside = grid < 0
    shape = np.array(grid.shape)
    stride = np.array([shape[1] * shape[2], shape[2], 1])
    keys, points, faces = [], [], []
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        first = [slice(None)] * 3
        second = list(first)
        first[a], second[a] = slice(None, -1), slice(1, None)
        at = np.argwhere(inside[tuple(first)] != inside[tuple(second)])
        x0 = grid[tuple(at.T)].astype(float)
        x1 = grid[tuple((at + np.eye(3, dtype=int)[a]).T)].astype(float)
        cross = at.astype(float)
        cross[:, a] += x0 / (x0 - x1)
        ring = np.array([(-1, -1), (0, -1), (0, 0), (-1, 0)])
        quad = np.repeat((at @ stride)[:, None], 4, 1) + ring[:, 0] * stride[b] + ring[:, 1] * stride[c]
        quad = np.where((x0 < 0)[:, None], quad, quad[:, ::-1])
        faces.append(quad)
        keys.append(quad.ravel())
        points.append(np.repeat(cross, 4, 0))
    cells, index = np.unique(np.concatenate(keys), return_inverse=True)
    points = np.concatenate(points)
    hits = np.bincount(index)
    v = np.stack([np.bincount(index, points[:, k]) / hits for k in range(3)], 1)
    v = _project(f, lo + v * h, h)
    q = index.reshape(-1, 4)
    short = np.linalg.norm(v[q[:, 0]] - v[q[:, 2]], axis=1) <= np.linalg.norm(v[q[:, 1]] - v[q[:, 3]], axis=1)
    t = np.where(short[:, None], q[:, [0, 1, 2, 0, 2, 3]], q[:, [1, 2, 3, 1, 3, 0]])
    return v, t.reshape(-1, 3)


def _split(v, f, n):
    """Every triangle becomes n * n triangles."""
    if n == 1:
        return v, f
    nv, corners = len(v), f
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    keys, edge = np.unique(edges.min(1).astype(np.int64) * nv + edges.max(1), return_inverse=True)
    a, b = v[keys // nv], v[keys % nv]
    s = np.arange(1, n) / n
    on_edges = (a[:, None] * (1 - s)[:, None] + b[:, None] * s[:, None]).reshape(-1, 3)
    edge = edge.reshape(3, -1)
    number = np.full((n + 1, n + 1, len(f)), -1, np.int64)             # vertex at (i, j): corner 0 + i * e01 + j * e02
    number[0, 0], number[n, 0], number[0, n] = corners.T
    for k in range(1, n):
        for e, (i, j), start in ((0, (k, 0), 0), (1, (n - k, k), 1), (2, (0, n - k), 2)):
            forward = f[:, start] < f[:, (start + 1) % 3]
            number[i, j] = nv + edge[e] * (n - 1) + np.where(forward, k, n - k) - 1
    new, at = [v, on_edges], nv + len(on_edges)
    p0, p1, p2 = (v[f[:, k]] for k in range(3))
    for i in range(1, n):
        for j in range(1, n - i):
            new.append(p0 + (p1 - p0) * (i / n) + (p2 - p0) * (j / n))
            number[i, j] = at + np.arange(len(f))
            at += len(f)
    out = []
    for i in range(n):
        for j in range(n - i):
            out.append(np.stack([number[i, j], number[i + 1, j], number[i, j + 1]], 1))
            if i + j < n - 1:
                out.append(np.stack([number[i + 1, j], number[i + 1, j + 1], number[i, j + 1]], 1))
    return np.vstack(new), np.concatenate(out)


def _sdf_mesh(f, lo, hi, size, base=_BASE_TRIS):
    """f = 0 with about `size` triangles. Returns vertices, triangles and unit normals."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    area = assets._area(*_nets(f, lo, hi, float((hi - lo).max()) / 90))
    n = max(1, math.ceil(math.sqrt(size / base)))
    h = math.sqrt(3 * area / (size / n ** 2))                      # a grid cuts 1.5 A / h^2 cells on average
    for _ in range(12):                                            # surface nets join two sheets in ambiguous cells
        v, t = _nets(f, lo, hi, h)
        e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
        if np.unique(e.min(1) * len(v) + e.max(1), return_counts=True)[1].max() == 2:
            break
        h *= .996                                                  # another grid does not have them
    if n > 1:
        v, t = _split(v, t, n)
        v = _project(f, v, h / n, 2)
    normals = _unit(np.concatenate([_gradient(f, part, h / n * .2) for part in np.array_split(v, len(v) // 500000 + 1)]))
    return v, t, normals


# -- mesh editing ----------------------------------------------------------------------------------------------------

def _compact(v, f):
    used, index = np.unique(f, return_inverse=True)
    return v[used], index.reshape(-1, 3)


def _join(*parts):
    """One mesh of several (vertices, triangles)."""
    start = np.cumsum([0] + [len(v) for v, _ in parts])
    return np.vstack([v for v, _ in parts]), np.vstack([f + s for (_, f), s in zip(parts, start)])


def _clip(v, f, value):
    """Keep the part where the linear interpolation of `value` is positive, with clean cut edges."""
    value = np.where(np.abs(value) < 1e-9, 1e-9, value)
    keep = value > 0
    count = keep[f].sum(1)
    out, new, nv = [f[count == 3]], [v], len(v)
    cut_keys = []
    for inside in (1, 2):
        t = f[count == inside]
        odd = (keep[t] if inside == 1 else ~keep[t]).argmax(1)         # the corner that is alone on its side
        row = np.arange(len(t))
        a, b, c = t[row, odd], t[row, (odd + 1) % 3], t[row, (odd + 2) % 3]
        ab, ca = (np.minimum(p, q).astype(np.int64) * nv + np.maximum(p, q) for p, q in ((a, b), (c, a)))
        cut_keys.append((inside, a, b, c, ab, ca))
    keys = np.unique(np.concatenate([k for item in cut_keys for k in item[4:]])) if cut_keys else np.empty(0, int)
    p, q = keys // nv, keys % nv
    s = value[p] / (value[p] - value[q])
    new.append(v[p] + (v[q] - v[p]) * s[:, None])
    for inside, a, b, c, ab, ca in cut_keys:
        x, y = nv + np.searchsorted(keys, ab), nv + np.searchsorted(keys, ca)
        if inside == 1:
            out.append(np.stack([a, x, y], 1))
        else:
            out += [np.stack([x, b, c], 1), np.stack([x, c, y], 1)]
    return _compact(np.vstack(new), np.vstack(out))


def _refine(v, f, limit):
    """Halve every edge longer than limit(midpoints), without T-junctions, until none is left."""
    for _ in range(40):
        nv = len(v)
        edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
        keys, index = np.unique(edges.min(1).astype(np.int64) * nv + edges.max(1), return_inverse=True)
        a, b = v[keys // nv], v[keys % nv]
        middle = (a + b) / 2
        long = np.linalg.norm(a - b, axis=1) > limit(middle)
        if not long.any():
            break
        number = np.where(long, nv + np.cumsum(long) - 1, -1)[index.reshape(3, -1)].T
        v = np.vstack([v, middle[long]])
        marked = number >= 0
        count = marked.sum(1)
        turn = np.where(count == 1, marked.argmax(1), np.where(count == 2, ((~marked).argmax(1) + 1) % 3, 0))
        row = np.arange(len(f))[:, None]
        order = (turn[:, None] + np.arange(3)) % 3
        (a, b, c), (x, y, z) = f[row, order].T, number[row, order].T
        out = [f[count == 0]]
        for n, triangles in ((1, ((a, x, c), (x, b, c))), (2, ((x, b, y), (a, x, y), (a, y, c))),
                             (3, ((a, x, z), (b, y, x), (c, z, y), (x, y, z)))):
            out += [np.stack(t, 1)[count == n] for t in triangles]
        f = np.vstack(out)
    return v, f


def _neighbour_mean(v, f):
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    a, b = np.concatenate([edges, edges[:, ::-1]]).T
    n = np.maximum(np.bincount(a, minlength=len(v)), 1)
    return np.stack([np.bincount(a, v[b, k], len(v)) / n for k in range(3)], 1)


def _modified(v, f, build):
    """The mesh after Blender modifiers. `build(object)` adds them. Triangulated."""
    import bpy
    ob = assets.to_object('corpus_source', v, f)
    before = set(bpy.data.objects)
    try:
        build(ob)
        ob.modifiers.new('Triangulate', 'TRIANGULATE')
        graph = bpy.context.evaluated_depsgraph_get()
        evaluated = ob.evaluated_get(graph)
        me = evaluated.to_mesh()
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get('co', co)
        corners = np.empty(len(me.loops), np.int32)
        me.loops.foreach_get('vertex_index', corners)
        evaluated.to_mesh_clear()
    finally:
        for other in [o for o in bpy.data.objects if o is ob or o not in before]:
            me = other.data
            bpy.data.objects.remove(other)
            bpy.data.meshes.remove(me)
    return co.reshape(-1, 3).astype(float), corners.reshape(-1, 3)


# -- strokes ---------------------------------------------------------------------------------------------------------

class Pen:
    """Draws strokes on a mesh by casting rays, as surface drawing in the viewport does.

    Every stroke gets a slight, slow wobble of 0.6% of its own size: nobody draws a perfect ellipse. Points and
    normals come from the triangle that was hit, so they follow pores and wrinkles as well."""

    def __init__(self, co, tris):
        import bpy
        from mathutils.bvhtree import BVHTree
        co = np.ascontiguousarray(co, np.float32)
        self.diagonal = float(np.linalg.norm(np.ptp(co, axis=0)))
        ob = assets.to_object('corpus_canvas', co, tris)
        me = ob.data
        self.tree = BVHTree.FromObject(ob, bpy.context.evaluated_depsgraph_get())
        bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(me)
        self.strokes = []

    def _cast(self, origins, directions, outward):
        points, normals = [], []
        for o, d in zip(origins, directions):
            hit, n, _, _ = self.tree.ray_cast(o, d)
            if hit is not None:
                facing = n.dot(d) > 0
                points.append(hit)
                normals.append(n if facing == outward else -n)
        return np.array(points, float).reshape(-1, 3), np.array(normals, float).reshape(-1, 3)

    def draw(self, kind, origins, directions, *, closed=False, outward=False, radius=0.0, size=.5, wobble=.006,
             strength=1.0):
        """`outward`: the rays start inside the body and leave it. `radius` and `size` are for DENSITY."""
        directions = _unit(np.broadcast_to(np.asarray(directions, float), np.shape(origins)))
        origins = np.asarray(origins, float)
        label = f'stroke {len(self.strokes) + 1} ({kind})'
        first, _ = self._cast(origins, directions, outward)
        if len(first) < .9 * len(origins):
            raise ValueError(f'{label}: only {len(first)} of {len(origins)} rays hit the mesh')
        rng = np.random.default_rng(SEED + len(self.strokes))
        t = np.linspace(0, 2 * np.pi, len(origins), endpoint=not closed)[:, None]
        phase = rng.uniform(0, 2 * np.pi, (4, 3))
        shake = sum(np.sin((k + 2) * t + phase[k]) / (k + 2) for k in range(4))
        points, normals = self._cast(origins + shake * wobble * np.linalg.norm(np.ptp(first, axis=0)), directions, outward)
        step = np.linalg.norm(np.diff(points, axis=0, append=points[:1] if closed else points[-1:]), axis=1)
        if len(points) < .9 * len(origins) or step.max() > .03 * self.diagonal:
            raise ValueError(f'{label}: {len(points)} of {len(origins)} rays hit, largest gap {step.max():.3g}')
        keep = np.linalg.norm(np.diff(points, axis=0, prepend=points[:1] - 1), axis=1) > 0
        self.strokes.append(assets.make_stroke(
            len(self.strokes) + 1, kind, points[keep], normals[keep], closed=closed, radius=radius,
            radius_in_edges=RADIUS_IN_EDGES, size_multiplier=size, strength=strength))

    def front(self, kind, x, z, **options):
        """Drawn in front view: a curve in x and z, seen from -Y."""
        x, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(z, float))
        self.draw(kind, np.stack([x, np.full(len(x), -10.0), z], 1), (0, 1, 0), **options)

    def ellipse(self, kind, centre, rx, rz, n=240, **options):
        """A closed ring in front view."""
        t = np.linspace(0, 2 * np.pi, n, endpoint=False)
        self.front(kind, centre[0] + rx * np.cos(t), centre[1] + rz * np.sin(t), closed=True, **options)

    def ring(self, kind, centre, axis, n=240, reach=None, **options):
        """A closed ring around a limb with this axis: rays from the bone outwards, or from `reach` inwards."""
        axis = _unit(np.asarray(axis, float))
        u = _unit(np.cross(axis, np.eye(3)[np.abs(axis).argmin()]))
        t = np.linspace(0, 2 * np.pi, n, endpoint=False)[:, None]
        d = np.cos(t) * u + np.sin(t) * np.cross(axis, u)
        centre = np.asarray(centre, float)
        if reach is None:
            self.draw(kind, np.repeat(centre[None], n, 0), d, closed=True, outward=True, **options)
        else:
            self.draw(kind, centre + reach * d, -d, closed=True, **options)

    def along(self, kind, path, direction, n=240, reach=None, **options):
        """A line along a bone, on the side of `direction`: rays from the bone outwards, or from `reach` inwards."""
        path = np.asarray(path, float)
        at = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
        s = np.linspace(0, at[-1], n)
        o = np.stack([np.interp(s, at, path[:, k]) for k in range(3)], 1)
        d = np.asarray(direction, float)
        if d.ndim == 2:                                            # turns evenly from the first to the last
            w = np.linspace(0, len(d) - 1, n)
            d = np.stack([np.interp(w, np.arange(len(d)), d[:, k]) for k in range(3)], 1)
        d = _unit(d)
        if reach is None:
            self.draw(kind, o, d, outward=True, **options)
        else:
            self.draw(kind, o + reach * d, -d, **options)


# -- the head: base of several meshes --------------------------------------------------------------------------------

_HEAD_BOX = ((-1.25, -1.35, -1.4), (1.25, 1.15, 1.25))
_EYE = _v(.31, -.76, .2)                                            # centre of the socket's opening


def _head_sdf(p):
    p = _fold(p)
    x, y, z = p.T
    d = _smin(_ellipsoid(p, (0, .1, .25), (.78, .95, .9)), _ellipsoid(p, (0, -.25, -.45), (.55, .62, .62)), .3)
    d = _smin(d, _cone(p, (0, -.86, .3), (0, -1.08, -.08), .06, .12), .17)                      # nose
    d = _smin(d, _cone(p, (.08, -.86, .42), (.5, -.68, .4), .07, .055), .2)                     # brow
    d = _smin(d, _ellipsoid(p, (.42, -.6, -.12), (.17, .15, .13)), .12)                         # cheek
    # lips: a rounded elliptic ring in front view
    lip = np.hypot(np.hypot(x / .27, (z + .5) / .15) * .15 - .15, y + .8 - .5 * x * x) - .055
    d = _smin(d, lip, .07)
    d = _smin(d, _cone(p, (0, .15, -.6), (0, .22, -1.6), .37), .15)                              # neck
    # ear: a thin cup that stands off the skull
    u, v = np.cos(.5) * (x - .87) + np.sin(.5) * (y - .16) * -1, np.sin(.5) * (x - .87) + np.cos(.5) * (y - .16)
    outline = (np.hypot(v / .21, (z - .12) / .3) - 1) * .21
    d = _smin(d, _plate(u + .9 * v * v + .25 * (z - .12) ** 2, outline, .022, .018), .035)
    # eye socket: wider inside than at its opening
    socket = _smin(np.linalg.norm(p - _EYE.astype(p.dtype), axis=1) - .165,
                   np.linalg.norm(p - np.array((.3, -.58, .2), p.dtype), axis=1) - .2, .05)
    d = _smax(d, -socket, .04)
    mouth = _smin(_ellipsoid(p, (0, -.8, -.5), (.2, .3, .085)), _ellipsoid(p, (0, -.42, -.5), (.33, .36, .19)), .05)
    d = _smax(d, -mouth, .03)
    return np.maximum(d, -1.35 - z)                                                             # flat cut, sharp


def _head_strokes(co, tris, seam=True):
    pen = Pen(co, tris)
    for side in (1, -1):
        pen.ellipse('LOOP', (.31 * side, .2), .205, .2)                      # both lids, drawn by hand on both sides
    t = np.linspace(0, 2 * np.pi, 240, endpoint=False)[:, None]              # a second, nested one on one side only,
    look, right = _unit(_v(-.45, 1, 0)), _unit(_v(1, .45, 0))                # drawn in a view turned to that eye
    pen.draw('LOOP', _v(.345, -.8, .2) + .305 * np.cos(t) * right + .265 * np.sin(t) * _v(0, 0, 1) - 5 * look, look,
             closed=True)
    pen.ellipse('LOOP', (0, -.5), .33, .215)                                 # around the mouth, across the mirror plane
    pen.ring('LOOP', (0, .2, -1.12), (0, 0, 1))                              # around the neck, across the plane
    a = np.radians(np.linspace(-62, 62, 240))
    jaw = np.stack([np.sin(a), -np.cos(a), np.full(240, -.62)], 1)
    pen.draw('FLOW', _v(0, -.1, -.25) + 4 * _unit(jaw), -jaw)                # jaw line, across the plane
    pen.along('FLOW', [(.45, 0, .55), (.62, 0, .1), (.5, 0, -.45)], (.55, -1, 0), reach=3)      # temple to jaw
    pen.front('FLOW', np.zeros(160), np.linspace(1.0, .5, 160))              # centre line of the forehead
    s = np.linspace(-.5, .5, 200)
    pen.front('FLOW', s, .72 - .35 * s * s)                                  # across the forehead
    pen.ellipse('DENSITY', (.32, .2), .22, .215, radius=.16, size=.5)        # paint around one eye
    pen.ellipse('DENSITY', (0, -.5), .3, .19, radius=.14, size=.6)           # and around the mouth
    if seam:
        pen.along('SEAM', [(0, .2, .9), (0, .2, -1.2)], [(0, .3, 1), (0, 1, .2), (0, 1, 0)], reach=3)
    return pen.strokes


@register('head', 300_000)
def _head(size):
    """Head with undercut eye sockets, an open mouth cavity, thin ear flaps and a flat cut neck."""
    v, f, _ = _sdf_mesh(_head_sdf, *_HEAD_BOX, size)
    return v, f, _head_strokes(v, f), {'preset': 'ORGANIC'}


@register('sculpt_1m', 1_000_000)
@register('sculpt_3m', 3_000_000, quick=False)
def _sculpt(size):
    """The head as a sculpt: lumps, forehead wrinkles, creases, pores and grain, all finer than a quad and not
    symmetric."""
    v, f, n = _sdf_mesh(_head_sdf, *_HEAD_BOX, size)
    out = []
    for p in np.array_split(v, len(v) // 400000 + 1):
        warp = p + .05 * np.stack([_noise(p, .3, SEED + k) for k in range(3)], 1)
        brow = np.exp(-((p[:, 2] - .75) / .22) ** 2) * np.clip(-p[:, 1] - .2, 0, .4) / .4
        groove = np.clip(1 - 7 * np.abs(_noise(warp, (.9, .9, .11), SEED + 3)), 0, 1)
        crease = np.clip(1 - 9 * np.abs(_noise(warp, .13, SEED + 4)), 0, 1)
        out.append(.014 * _noise(p, .4, SEED + 5) + .006 * _noise(p, .12, SEED + 6) - .016 * brow * groove
                   - .004 * crease - .005 * np.exp(-(_pits(p, .024, SEED + 7) / .22) ** 2))
    edge = math.sqrt(assets._area(v, f) / len(f))
    grain = np.random.default_rng(SEED).normal(0, .12 * edge, len(v))
    v = v + n * (np.concatenate(out) + grain)[:, None]
    return v, f, _head_strokes(v, f), {'preset': 'ORGANIC'}


@register('head_tiny', 100_000, scale=1e-4)
@register('head_huge', 100_000, scale=1e4)
@register('head_far', 100_000, offset=(1000.0, -2000.0, 500.0))
def _head_elsewhere(size, scale=1.0, offset=(0.0, 0.0, 0.0)):
    """The same head at a scale of 1e-4 or 1e4, or 2300 units from the origin, where float32 is coarse."""
    v, f, strokes, notes = _head(size)
    for s in strokes:
        s.points = (s.points.astype(float) * scale + offset).astype(np.float32)
        if s.kind == 'DENSITY':
            s.radius *= scale
    return v * scale + offset, f, strokes, notes | {'symmetry': (1.0, 0.0, 0.0, offset[0])}


# -- full figure -----------------------------------------------------------------------------------------------------

_ARM = np.array([(.17, 0, 1.42), (.38, .012, 1.21), (.57, -.012, 1.02)])
_LEG = np.array([(.095, 0, .9), (.112, -.012, .5), (.12, .02, .09)])
_HAND = _unit(_v(1, 0, -1))


def _fingers():
    """(base, middle, tip, radius) of the four fingers and the thumb."""
    out = []
    palm = _ARM[2] + .085 * _HAND
    for k, length in enumerate((.072, .084, .08, .064)):
        s = k - 1.5
        base = palm + _v(0, .0215 * s, 0)
        d = _unit(_HAND + _v(0, .13 * s, 0))
        middle = base + .55 * length * d
        out.append((base, middle, middle + .5 * length * _unit(d + _v(-.3, 0, -.1)), .0085))
    base = _ARM[2] + .025 * _HAND + _v(0, -.022, 0)
    middle = base + .036 * _unit(_HAND * .6 + _v(0, -.8, 0))
    out.append((base, middle, middle + .03 * _unit(_HAND + _v(0, -.55, 0)), .0098))
    return out


def _figure_sdf(p):
    p = _fold(p)
    d = _smin(_ellipsoid(p, (0, 0, .95), (.165, .115, .13)), _cone(p, (0, .005, 1.0), (0, 0, 1.2), .115, .12), .08)
    d = _smin(d, _ellipsoid(p, (0, 0, 1.3), (.185, .12, .19)), .07)
    d = _smin(d, _cone(p, (.04, 0, 1.425), _ARM[0], .07, .055), .06)
    d = _smin(d, _cone(p, (0, .012, 1.45), (0, -.005, 1.58), .055, .05), .05)
    d = _smin(d, _ellipsoid(p, (0, -.012, 1.68), (.077, .098, .118)), .03)
    d = _smin(d, _cone(p, (0, -.1, 1.69), (0, -.122, 1.655), .01, .015), .015)
    leg = _smin(_cone(p, _LEG[0], _LEG[1], .087, .054), _cone(p, _LEG[1], _LEG[2], .054, .034), .03)
    leg = _smin(leg, _cone(p, (.12, .035, .045), (.137, -.15, .03), .042, .028), .03)
    d = _smin(d, leg, .035)
    arm = _smin(_cone(p, _ARM[0], _ARM[1], .05, .037), _cone(p, _ARM[1], _ARM[2], .038, .024), .02)
    palm = _ARM[2] + .045 * _HAND
    far = np.linalg.norm(p - (palm + .03 * _HAND).astype(p.dtype), axis=1) - .14
    near = far < .06                                               # a hand costs more than all the rest
    hand = far.copy()
    hand[near] = _hand_sdf(p[near], palm)
    return _smin(d, _smin(arm, hand, .02), .04)


def _hand_sdf(p, palm):
    q = p - palm.astype(p.dtype)
    along, across = q @ _HAND.astype(p.dtype), q @ _v(1, 0, 1).astype(p.dtype) / math.sqrt(2)
    hand = _ellipsoid(np.stack([along, q[:, 1], across], 1), (0, 0, 0), (.06, .043, .017))
    for base, middle, tip, r in _fingers():
        hand = _smin(hand, np.minimum(_cone(p, base, middle, r, r * .92), _cone(p, middle, tip, r * .92, r * .75)), .012)
    return hand


@register('figure', 400_000)
def _figure(size):
    """Standing figure, 1.8 units high: long thin limbs and separate fingers about two quads around at 5000 quads."""
    v, f, _ = _sdf_mesh(_figure_sdf, (-.76, -.22, -.03), (.76, .16, 1.82), size)
    pen = Pen(v, f)
    front = _v(0, -1, 0)
    for a, b, s in ((_ARM[0], _ARM[1], .45), (_ARM[1], _ARM[2], .1), (_ARM[1], _ARM[2], .93)):
        pen.ring('LOOP', a + (b - a) * s, b - a)                              # upper arm, elbow, wrist
    for a, b, s in ((_LEG[0], _LEG[1], .5), (_LEG[0], _LEG[1], .97), (_LEG[1], _LEG[2], .92)):
        pen.ring('LOOP', a + (b - a) * s, b - a)                              # thigh, knee, ankle
    base, middle, _, _ = _fingers()[1]
    pen.ring('LOOP', (base + middle) / 2, middle - base, n=80)               # around a finger
    pen.ring('LOOP', (0, 0, 1.08), (0, 0, 1))                                # waist, across the mirror plane
    pen.ring('LOOP', (0, .005, 1.52), (0, -.1, 1))                           # neck, across the plane
    pen.along('FLOW', [_LEG[0], _LEG[1], _LEG[2]], front)                     # down the leg
    pen.along('FLOW', [_ARM[0], _ARM[1], _ARM[2]], front)                     # down the arm
    pen.along('FLOW', [(-.1, 0, 1.38), (.1, 0, 1.0)], front)                  # a sash: diagonal, across the plane
    pen.along('FLOW', [(0, 0, 1.4), (0, 0, .95)], (0, 1, 0))                  # the spine: centre line
    pen.along('DENSITY', [(-.045, 0, 1.68), (.045, 0, 1.68)], front, radius=.09, size=.4)       # the face
    pen.along('DENSITY', [_ARM[2], _ARM[2] + .08 * _HAND], _v(1, 0, 1), radius=.09, size=.4)    # the back of a hand
    pen.along('SEAM', [(.1, 0, .72), _LEG[1], _LEG[2]], (-1, .2, 0))           # inside of the leg
    return v, f, pen.strokes, {'preset': 'ORGANIC'}


# -- thin walls ------------------------------------------------------------------------------------------------------

@register('cape', 240_000)
def _cape(size, thickness=.006):
    """Hanging cloth with folds, a closed shell 0.006 thick: at 5000 quads the two sides are a quarter quad apart."""
    nv = max(8, round(math.sqrt(size / 4 / 2.4)))
    nu = 2 * round(1.2 * nv)

    def sheet(a, b):
        fold = np.maximum(b, 0) ** 1.3 * (.05 * np.cos(11 * a) + .02 * np.cos(23 * a) * b)
        r = .24 + .3 * b + fold
        return np.stack([r * np.sin(a), .8 * r * np.cos(a), 1.5 - 1.25 * b + .05 * np.cos(2 * a) * b], -1)
    a, b = np.meshgrid(np.linspace(-1, 1, nu + 1) * 2.2, np.linspace(0, 1, nv + 1), indexing='ij')
    e = 1e-5
    n = _unit(np.cross(sheet(a, b + e) - sheet(a, b - e), sheet(a + e, b) - sheet(a - e, b)))
    middle = sheet(a, np.maximum(b, 0))
    # the folds begin at b = 0, where the difference is one-sided: the first row takes the normals of the second
    n[:, 0] = n[:, 1]
    n = n * np.sign((n * middle * (1, 1, 0)).sum(-1).mean())
    count = a.size
    v = np.concatenate([(middle + n * thickness / 2).reshape(-1, 3), (middle - n * thickness / 2).reshape(-1, 3)])
    i, j = np.meshgrid(np.arange(nu), np.arange(nv), indexing='ij')
    k = (i * (nv + 1) + j).ravel()
    q = np.stack([k, k + 1, k + nv + 2, k + nv + 1], 1)
    p = v[q[:, :3]]
    outer = q if (np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]) * n[:-1, :-1].reshape(-1, 3)).sum() > 0 else q[:, ::-1]
    grid = np.arange(count).reshape(nu + 1, nv + 1)
    rim = np.concatenate([grid[:-1, 0], grid[-1, :-1], grid[:0:-1, -1], grid[0, :0:-1]])
    after = np.roll(rim, -1)
    wall = np.stack([rim, after, after + count, rim + count], 1)
    edges = set(map(tuple, np.stack([outer, np.roll(outer, -1, 1)], -1).reshape(-1, 2).tolist()))
    if (int(rim[0]), int(after[0])) in edges:                                 # must run against the outer sheet
        wall = wall[:, ::-1]
    quads = np.vstack([outer, outer[:, ::-1] + count, wall])
    f = np.vstack([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
    pen = Pen(v, f)

    def outside(kind, angle, height, **options):
        angle, height = np.broadcast_arrays(np.asarray(angle, float), np.asarray(height, float))
        d = np.stack([np.sin(angle), .8 * np.cos(angle), 0 * angle], 1)
        pen.draw(kind, 3 * d + np.stack([0 * angle, 0 * angle, height], 1), -d, **options)
    s = np.linspace(0, 1, 240)
    outside('FLOW', 2 * np.pi / 11 + 0 * s, 1.42 - 1.05 * s)                  # down a fold
    outside('FLOW', -4 * np.pi / 11 + 0 * s, 1.42 - 1.05 * s)
    outside('FLOW', -1.2 + 1.5 * s, 1.35 - .8 * s)                            # against the folds, across the plane
    outside('LOOP', 1.9 * (2 * s - 1), 1.4 + 0 * s)                           # along the collar, open
    outside('LOOP', 1.9 * (2 * s - 1), .42 + 0 * s)                           # along the hem, over all folds
    outside('DENSITY', 1.6 * (2 * s - 1), 1.44 + 0 * s, radius=.08, size=.5)
    return v, f, pen.strokes, {}


def _fins_sdf(p):
    p = _fold(p)
    x, y, z = p.T
    d = _smin(_ellipsoid(p, (0, 0, 0), (.3, .95, .34)), _cone(p, (0, .7, .05), (0, 1.25, .15), .12, .05), .15)
    crest = (np.hypot((y - .05) / .62, (z - .2) / .5) - 1) * .5
    for k in range(3):                                                        # five plates, 0.07 apart
        d = _smin(d, _plate(x - .07 * k, crest + .05 * k, .009, .007), .02)
    wing = (np.hypot((x - .3) / .62, (y + .1 + .3 * x) / .24) - 1) * .24
    d = _smin(d, _plate(z + .05 - .25 * x * x, wing, .009, .007), .03)
    tail = (np.hypot((y - 1.25) / .22, (z - .15) / .42) - 1) * .22
    return _smin(d, _plate(x, tail, .01, .008), .03)


@register('fins', 600_000)
def _fins(size):
    """A finned creature: plates 0.018 thick, five of them side by side 0.05 apart, wings and a tail."""
    v, f, _ = _sdf_mesh(_fins_sdf, (-.98, -1.0, -.42), (.98, 1.52, .75), size, base=700_000)
    pen = Pen(v, f)
    pen.ring('LOOP', (0, -.72, 0), (0, 1, 0))                                 # around the snout, across the plane
    pen.ring('LOOP', (0, .85, .07), (0, 1, .15))                              # around the tail root
    s = np.linspace(0, 1, 240)
    side = np.stack([0 * s + 3, -.35 + .8 * s, .42 + .12 * np.sin(np.pi * s)], 1)
    pen.draw('FLOW', side, (-1, 0, 0))                                        # along the outermost plate
    up = np.stack([.35 + .45 * s, -.2 - .3 * s, 0 * s + 3], 1)
    pen.draw('FLOW', up, (0, 0, -1))                                          # along a wing
    pen.draw('LOOP', np.stack([0 * s + .45, -.42 + .36 * s, 0 * s + 3], 1), (0, 0, -1))         # across a wing, open
    pen.draw('FLOW', np.stack([0 * s, -.85 + 1.4 * s, 0 * s - 3], 1), (0, 0, 1))                # belly, centre line
    pen.draw('DENSITY', side[::4], (-1, 0, 0), radius=.12, size=.5)
    return v, f, pen.strokes, {}


# -- open garment ----------------------------------------------------------------------------------------------------

_SLEEVE = _unit(_v(1, 0, -.75))


def _shirt_sdf(p):
    p = _fold(p)
    q = p * np.array((1, 1.6, 1), p.dtype)
    body = (_cone(q, (0, 0, -1.1), (0, 0, .32), .5, .47)) / 1.6
    body = _smin(body, _cone(p, (0, 0, .5), (0, 0, 1.1), .19), .12)
    return _smin(body, _cone(p, (.3, 0, .42), _v(.3, 0, .42) + 1.2 * _SLEEVE, .2, .16), .14)


@register('shirt', 300_000)
def _shirt(size):
    """An open garment, one sheet: neck, two sleeves and hem are open, seven button holes are smaller than a quad."""
    lo, hi = (-1.0, -.45, -.95), (1.0, .45, .85)
    # The surface runs out of the box at every opening; the clip below removes what is there.
    v, f, n = _sdf_mesh(lambda p: np.maximum(_shirt_sdf(p), np.abs(p[:, 2] + .05) - .87), lo, hi, int(size * 1.25))
    fold = .012 * _noise(_fold(v), (.5, .3, .16), SEED) + .006 * _noise(_fold(v), .12, SEED + 1)
    v = v + n * fold[:, None]
    q = _fold(v)
    planes = np.minimum(.72 - .25 * np.clip(-v[:, 1], -.2, .3) - v[:, 2], v[:, 2] + .8 + .05 * np.cos(4 * v[:, 0]))
    q = q - _v(.3, 0, .42)
    beside = np.linalg.norm(q - (q @ _SLEEVE)[:, None] * _SLEEVE, axis=1)
    planes = np.minimum(planes, np.where(beside < .34, .64 - q @ _SLEEVE, 9))     # the plane also crosses the body
    holes = [(0, .3 - .22 * k, .011, .022) for k in range(3)] + [(s * .26, z, .016, .016) for s in (1, -1) for z in (.1, -.5)]
    for x, z, rx, rz in holes:
        away = np.where(v[:, 1] < 0, np.hypot((v[:, 0] - x) / rx, (v[:, 2] - z) / rz) - 1, 9) * min(rx, rz)
        planes = np.minimum(planes, away)
    v, f = _clip(v, f, planes)
    pen = Pen(v, f)
    pen.ring('LOOP', (0, 0, -.62), (0, 0, 1), reach=2)                        # above the hem, across the plane
    t = np.linspace(0, 2 * np.pi, 240, endpoint=False)
    d = _unit(np.stack([np.cos(t), np.sin(t), .75 + .1 * np.cos(2 * t)], 1))
    pen.draw('LOOP', _v(0, 0, .35) + 2 * d, -d, closed=True)                  # around the collar, over the shoulders
    cuff = _v(.3, 0, .42) + .54 * _SLEEVE
    pen.ring('LOOP', cuff, _SLEEVE, reach=.35)                                # cuff
    pen.along('FLOW', [(.3, 0, .45), (.3, 0, .42) + .5 * _SLEEVE], (.3, 0, 1), reach=2)         # along the sleeve
    pen.along('FLOW', [(.3, 0, .15), (.36, 0, -.7)], (.3, -1, 0), reach=2)     # down the side of the front
    pen.along('FLOW', [(-.25, 0, .25), (.25, 0, -.35)], (0, 1, 0), reach=2)    # a drag fold on the back
    pen.along('DENSITY', [(.06, 0, .33), (.06, 0, -.2)], (0, -1, 0), reach=2, radius=.09, size=.4)   # button row
    return v, f, pen.strokes, {'closed': False, 'openings': 11}


# -- several parts ---------------------------------------------------------------------------------------------------

def _ball(centre, r, level=3, scale=(1, 1, 1)):
    d, f = assets._ico(level)
    return np.asarray(centre, float) + r * d * scale, f


def _tooth(centre, half, level=3):
    d, f = assets._ico(level)
    p = np.sign(d) * np.abs(d) ** .5                                          # a rounded box
    return np.asarray(centre, float) + p * half, f


def _tube(path, r, nu):
    """Closed tube around a closed plane-ish path, with a fixed second axis found from the path's plane."""
    path = np.asarray(path, float)
    t = _unit(np.roll(path, -1, 0) - np.roll(path, 1, 0))
    b = _unit(np.cross(path[0] - path.mean(0), path[len(path) // 4] - path.mean(0)))
    n = np.cross(b, t)
    a = 2 * np.pi * np.arange(nu) / nu
    v = path[:, None] + r * (np.cos(a)[:, None] * n[:, None] + np.sin(a)[:, None] * b)
    f = assets._grid(nu, len(path), True)
    f = f % (nu * len(path))
    p = v.reshape(-1, 3)[f]
    outward = (np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]) * (p.mean(1) - np.repeat(path, 2 * nu, 0))).sum() > 0
    return v.reshape(-1, 3), f if outward else f[:, ::-1]


def _circle(centre, r, u, w, n):
    a = 2 * np.pi * np.arange(n)[:, None] / n
    return np.asarray(centre, float) + r * (np.cos(a) * _unit(_v(*u)) + np.sin(a) * _unit(_v(*w)))


@register('parts', 300_000)
def _parts(size):
    """Head with eyeballs in the sockets, 16 teeth in the mouth, four buttons and a nose ring: 24 parts, area ratio
    up to 1 to 3000."""
    v, f, _ = _sdf_mesh(_head_sdf, *_HEAD_BOX, int(size * .85))
    parts = [(v, f)]
    parts += [_ball((s * .31, -.69, .2), .15, 5) for s in (1, -1)]
    for s in (1, -1):
        for k in range(4):
            x = .035 + .062 * k
            y = -.7 + 1.6 * x * x
            parts += [_tooth((s * x, y, z), (.027, .02, .038)) for z in (-.405, -.595)]
    for x, z in ((.13, -1.05), (-.13, -1.05), (.13, -1.22), (-.13, -1.22)):
        parts.append(_tube(_circle((x, -.19, z), .035, (1, 0, 0), (0, 0, 1), 40), .013, 16))
    parts.append(_tube(_circle((0, -1.16, -.2), .05, (1, 0, 0), (0, 0, 1), 48), .008, 12))
    v, f = _join(*parts)
    strokes = _head_strokes(v, f, seam=False)
    pen = Pen(v, f)
    pen.strokes = strokes
    pen.ellipse('LOOP', (.31, .2), .06, .06)                                  # iris, on an eyeball
    return v, f, pen.strokes, {'preset': 'ORGANIC', 'islands': 24}


# -- high genus ------------------------------------------------------------------------------------------------------

@register('chain', 160_000)
def _chain(size, links=9):
    """Nine interlocked links that do not touch: as many separate parts, each with a hole through it."""
    pitch, half, bend, r = .42, .17, .13, .045
    nu = max(8, round(math.sqrt(size / links / 2 / 5)))
    n = 4 * round(nu * 5 / 4)
    s = np.arange(n) / n * (4 * half + 2 * np.pi * bend)

    def link(centre, flat):
        x, w = np.empty(n), np.empty(n)
        arc = np.pi * bend
        for i, d in enumerate(s):
            if d < 2 * half:
                x[i], w[i] = d - half, bend
            elif d < 2 * half + arc:
                a = (d - 2 * half) / bend
                x[i], w[i] = half + bend * np.sin(a), bend * np.cos(a)
            elif d < 4 * half + arc:
                x[i], w[i] = half - (d - 2 * half - arc), -bend
            else:
                a = (d - 4 * half - arc) / bend
                x[i], w[i] = -half - bend * np.sin(a), -bend * np.cos(a)
        zero = np.zeros(n)
        return _tube(np.stack([centre + x, w if flat else zero, zero if flat else w], 1), r, nu)
    middle = (links - 1) / 2
    v, f = _join(*[link(pitch * (k - middle), k % 2 == 1) for k in range(links)])
    pen = Pen(v, f)
    c = pitch * 2
    pen.ring('LOOP', (c, 0, bend), (1, 0, 0))                                 # around the bar of an upright link
    pen.ring('LOOP', (0, 0, bend), (1, 0, 0))                                 # the same on the middle link, on the plane
    a = np.linspace(-half, half, 120)
    pen.along('FLOW', np.stack([c + a, 0 * a, 0 * a + bend], 1), (0, -1, 0))  # along a bar
    pen.along('FLOW', np.stack([pitch + a, 0 * a - bend, 0 * a], 1), [(0, -1, -1), (0, -1, 1)])  # twisted along a flat link
    pen.along('DENSITY', np.stack([-c + a, 0 * a, 0 * a + bend], 1), (0, 0, 1), radius=.1, size=.5)
    return v, f, pen.strokes, {'islands': links}


def _lattice_sdf(p):
    q = np.abs(p)
    near = np.abs(q - .5 * np.clip(np.rint(q / .5), 0, 1))                    # to the nearest of the planes -.5, 0, .5
    out = np.maximum(q - .5, 0)
    a, b, c = near.T
    oa, ob, oc = out.T
    bars = [np.sqrt(b * b + c * c + oa * oa), np.sqrt(a * a + c * c + ob * ob), np.sqrt(a * a + b * b + oc * oc)]
    return _smin(_smin(bars[0], bars[1], .05), bars[2], .05) - .06


@register('lattice', 250_000)
def _lattice(size):
    """A 3 x 3 x 3 lattice of round struts in one piece: genus 28."""
    v, f, _ = _sdf_mesh(_lattice_sdf, (-.6,) * 3, (.6,) * 3, size)
    pen = Pen(v, f)
    pen.ring('LOOP', (.25, -.5, .5), (1, 0, 0))                               # around struts
    pen.ring('LOOP', (.5, -.5, .25), (0, 0, 1))
    pen.ring('LOOP', (0, -.5, .25), (0, 0, 1))                                # on the mirror plane
    pen.along('FLOW', [(-.5, -.5, .5), (.5, -.5, .5)], (0, -1, .3))           # along an edge, across the plane
    pen.along('FLOW', [(.5, -.5, -.45), (.5, -.5, .45)], [(1, -.2, 0), (-.2, -1, 0)])           # a twist down a post
    pen.along('DENSITY', [(.4, -.5, .5), (.5, -.5, .5), (.5, -.5, .4)], (0, -1, 0), radius=.12, size=.5)
    return v, f, pen.strokes, {}


def _mug_sdf(p):
    x, y, z = p.T
    r = np.hypot(x, z)                                                        # the mug lies along Y, handle upwards
    wall = _plate(r - .5, np.abs(y) - .6, .02, .015)
    base = _plate(y - .57, r - .5, .03, .015)
    d = _smin(wall, base, .03)
    t = np.clip(np.arctan2(z - .5, y), -.15, np.pi + .15)
    handle = np.sqrt((y - .32 * np.cos(t)) ** 2 + (z - .5 - .32 * np.sin(t)) ** 2 + (x * .6) ** 2) - .045
    return _smax(_smin(d, handle, .06), -np.maximum(r - .48, y - .54), .01)       # nothing of the handle inside


@register('mug', 250_000)
def _mug(size):
    """A thin-walled mug with a handle: genus 1, both sides of the wall closer than a quad, a deep inside."""
    v, f, _ = _sdf_mesh(_mug_sdf, (-.55, -.65, -.55), (.55, .65, .92), size)
    pen = Pen(v, f)
    pen.ring('LOOP', (0, -.5, 0), (0, 1, 0), reach=2)                         # below the rim, across the plane
    pen.ring('LOOP', (0, .45, 0), (0, 1, 0), reach=2)                         # near the bottom
    pen.ring('LOOP', (0, 0, .82), (0, 1, 0))                                  # around the handle, across the plane
    a = np.linspace(.5, np.pi - .5, 160)
    path = np.stack([0 * a, .32 * np.cos(a), .5 + .32 * np.sin(a)], 1)
    pen.along('FLOW', path, (1, 0, 0))                                        # along the side of the handle
    s = np.linspace(0, 1, 200)
    d = np.stack([np.cos(1.8 * s - 1.2), 0 * s, np.sin(1.8 * s - 1.2)], 1)
    pen.draw('FLOW', 2 * d + np.stack([0 * s, -.45 + .85 * s, 0 * s], 1), -d)   # a spiral on the outside
    d = np.stack([np.sin(.5 * (2 * s - 1)), 0 * s, np.cos(.5 * (2 * s - 1))], 1)
    pen.draw('DENSITY', 0 * d + np.stack([0 * s, 0 * s - .42, 0 * s], 1), d, outward=True, radius=.1, size=.5)   # inside
    return v, f, pen.strokes, {}


# -- hard surface ----------------------------------------------------------------------------------------------------

def _prism(outline, y0, y1):
    """Closed prism over a convex outline (x, z) given counter-clockwise when seen from -Y."""
    outline = np.asarray(outline, float)
    n = len(outline)
    v = np.vstack([np.column_stack([outline[:, 0], np.full(n, y), outline[:, 1]]) for y in (y0, y1)])
    i = np.arange(n)
    k = (i + 1) % n
    side = np.vstack([np.stack([i, i + n, k + n], 1), np.stack([i, k + n, k], 1)])
    cap = np.stack([np.zeros(n - 2, int), i[1:-1], i[2:]], 1)
    return v, np.vstack([side, cap, cap[:, ::-1] + n])


def _box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    return _prism([(x0, z0), (x1, z0), (x1, z1), (x0, z1)], y0, y1)


def _rod(centre, axis, r, half, n=64):
    a = 2 * np.pi * (np.arange(n) + .5) / n
    v, f = _prism(np.stack([r * np.cos(a), r * np.sin(a)], 1), -half, half)
    order = {'y': (0, 1, 2), 'z': (0, 2, 1), 'x': (1, 0, 2)}[axis]
    return v[:, order] + centre, f if axis == 'y' else f[:, ::-1]


@register('bracket_raw', 3_000)
@register('bracket', 250_000)
def _bracket(size):
    """A machined bracket by bevel and boolean: flat panels, sharp creases, small bevels, through holes, a counterbore
    and a boss. The raw version keeps the boolean's needle triangles."""
    def build(ob):
        def cutter(name, part, operation):
            other = assets.to_object(name, *part)
            modifier = ob.modifiers.new(name, 'BOOLEAN')
            modifier.operation, modifier.solver, modifier.object = operation, 'EXACT', other
        cutter('web', _box((-.9, .22, -.1), (.9, .5, 1.0)), 'UNION')
        bevel = ob.modifiers.new('bevel', 'BEVEL')
        bevel.width, bevel.segments, bevel.limit_method, bevel.angle_limit = .03, 3, 'ANGLE', math.radians(40)
        cutter('boss', _rod((0, .1, .55), 'y', .3, .3), 'UNION')
        cutter('bore', _rod((0, .1, .55), 'y', .17, .9), 'DIFFERENCE')
        for s in (1, -1):
            cutter('hole', _rod((s * .75, -.15, -.2), 'z', .1, .5, 48), 'DIFFERENCE')
            cutter('counterbore', _rod((s * .75, -.15, .0), 'z', .16, .09, 48), 'DIFFERENCE')
            cutter('slot', _box((s * .62 - .12, .1, .45), (s * .62 + .12, .8, .7)), 'DIFFERENCE')
        cutter('pocket', _box((-.45, -.4, -.06), (.45, .05, .2)), 'DIFFERENCE')
    v, f = _modified(*_box((-1.1, -.55, -.35), (1.1, .5, 0.0)), build)
    if size > len(f) * 1.5:
        area = assets._area(v, f)
        limit = 3.8 * math.sqrt(2.31 * area / size)
        v, f = _refine(v, f, lambda p: np.full(len(p), limit))
    pen = Pen(v, f)
    s = np.linspace(0, 2 * np.pi, 240, endpoint=False)
    pen.draw('LOOP', np.stack([.75 + .205 * np.cos(s), -.15 + .205 * np.sin(s), 0 * s + 3], 1), (0, 0, -1), closed=True)
    pen.ellipse('LOOP', (0, .55), .235, .235)                                 # on the boss around the bore, on the plane
    s = np.linspace(-.8, .8, 240)
    pen.front('FLOW', s, -.17 + .1 * s)                                       # slanted along the front face
    pen.front('FLOW', np.linspace(.42, .85, 120), .87 + 0 * s[:120])
    pen.front('LOOP', s, -.27 + 0 * s)                                        # a holding edge beside the lower bevel, open
    pen.draw('DENSITY', np.stack([.75 + .19 * np.cos(s * 3.9), -.15 + .19 * np.sin(s * 3.9), 0 * s + 3], 1), (0, 0, -1),
             radius=.12, size=.5)
    return v, f, pen.strokes, {'preset': 'HARD_SURFACE'}


# -- damaged meshes --------------------------------------------------------------------------------------------------

@register('stairs', 200_000)
def _stairs(size):
    """The head after a blocky remesh and too little smoothing: terraces on every slope. Then one ear was pushed
    through the skull and the nose folded into the mouth, so the surface cuts itself."""
    v, f, _ = _sdf_mesh(_head_sdf, *_HEAD_BOX, 120_000)
    area = assets._area(v, f)
    cells = 2.65 / math.sqrt(3 * area / size)                                 # along the head's height
    depth = min(10, max(4, math.ceil(math.log2(cells / .95))))

    def blocks(ob):
        m = ob.modifiers.new('blocks', 'REMESH')
        m.mode, m.octree_depth, m.scale, m.use_remove_disconnected = 'BLOCKS', depth, min(.98, cells / 2 ** depth), False
    v, f = _modified(v, f, blocks)
    for _ in range(2):
        v += .35 * (_neighbour_mean(v, f) - v)
    ear = np.exp(-(np.maximum(np.linalg.norm(v - _v(1.0, .25, .12), axis=1) - .22, 0) / .1) ** 2)
    nose = np.exp(-(np.maximum(np.linalg.norm(v - _v(0, -1.12, -.12), axis=1) - .1, 0) / .07) ** 2)
    v = v + ear[:, None] * _v(-.5, .05, .05) + nose[:, None] * _v(0, .25, -.28)
    pen = Pen(v, f)
    pen.ellipse('LOOP', (.31, .2), .205, .2)
    pen.ellipse('LOOP', (-.31, .2), .205, .2)
    pen.ring('LOOP', (0, .2, -1.12), (0, 0, 1))
    s = np.linspace(-.5, .5, 200)
    pen.front('FLOW', s, .72 - .35 * s * s)
    pen.along('FLOW', [(-.45, 0, .55), (-.62, 0, .1), (-.5, 0, -.45)], (-.55, -1, 0), reach=3)
    pen.ellipse('DENSITY', (.32, .2), .22, .215, radius=.16, size=.5)
    return v, f, pen.strokes, {'symmetry': None, 'dirty': True}


@register('monkey_voxel', 60_000)
def _monkey(size):
    """Suzanne through Blender's voxel remesh, coarse for her ears and lids: holes in thin places, shells inside the
    eyes, stepped slopes."""
    import bpy
    me = bpy.data.meshes.new('corpus_monkey')
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_monkey(bm)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    v = np.array([x.co for x in me.vertices], float)
    f = np.array([p.vertices[:] for p in me.polygons], np.int32)
    bpy.data.meshes.remove(me)
    if v[np.abs(v[:, 0]).argsort()[:20], 1].min() > -.3 and np.ptp(v[:, 2]) < np.ptp(v[:, 1]) * 1.01:
        v = np.stack([v[:, 0], -v[:, 2], v[:, 1]], 1)                          # some versions build her lying down

    def voxels(ob):
        ob.modifiers.new('smooth', 'SUBSURF').levels = 2
        m = ob.modifiers.new('voxels', 'REMESH')
        m.mode, m.voxel_size, m.adaptivity = 'VOXEL', math.sqrt(3 * 10.5 / size), 0.0
    v, f = _modified(v, f, voxels)
    pen = Pen(v, f)
    pen.ellipse('LOOP', (.35, .25), .3, .3)
    pen.ellipse('LOOP', (-.35, .25), .3, .3)
    pen.ellipse('LOOP', (0, -.79), .2, .12)
    s = np.linspace(-.3, .3, 160)
    pen.front('FLOW', s, .84 - .3 * s * s)
    pen.front('DENSITY', .7 * s, -.62 + 0 * s, radius=.2, size=.5)
    return v, f, pen.strokes, {'islands': None, 'dirty': True}


@register('scan', 60_000)
def _scan(size):
    """A decimated scan: triangle areas over six decades, needles, an open base, four small holes, floating debris."""
    rng = np.random.default_rng(SEED)
    v, f, n = _sdf_mesh(_head_sdf, *_HEAD_BOX, 400_000)
    v = v + n * (.006 * _noise(v, .09, SEED) + .0025 * _noise(v, .03, SEED + 1) + rng.normal(0, .0007, len(v)))[:, None]
    away = v[:, 2] + 1.3                                                        # the base was never scanned
    for centre, r in (((.5, .75, .6), .05), ((-.3, .9, .3), .035), ((-.62, -.3, .5), .03), ((.2, .55, -1.0), .04)):
        away = np.minimum(away, np.linalg.norm(v - v[np.linalg.norm(v - centre, axis=1).argmin()], axis=1) - r)
    v, f = _clip(v, f, away)

    def decimate(ob):
        ob.modifiers.new('decimate', 'DECIMATE').ratio = min(1.0, .5 * size / len(f))
    v, f = _modified(v, f, decimate)
    fine = np.array([(.31, -.8, .2), (-.9, .2, .1)])                            # two places were scanned closer
    edge = math.sqrt(assets._area(v, f) / len(f))
    v, f = _refine(v, f, lambda p: np.where(
        np.linalg.norm(p[:, None] - fine, axis=2).min(1) < .22, .55 * edge, 1e9))
    # needles: a new vertex close to one end of an edge, for edges that share no triangle
    order = rng.permutation(len(f))[:len(f) // 8]
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    owner = {}
    for k, (a, b) in enumerate(edges.tolist()):
        owner.setdefault((min(a, b), max(a, b)), []).append(k % len(f))
    taken, points, extra, removed = set(), [], [], []
    for t in order.tolist():
        a, b, _ = f[t].tolist()
        pair = owner[min(a, b), max(a, b)]
        if len(pair) != 2 or taken & set(pair):
            continue
        taken.update(pair)
        m = len(v) + len(points)
        points.append(v[a] + (v[b] - v[a]) * 10 ** rng.uniform(-3.5, -1.5))
        for q in pair:
            corners = f[q].tolist()
            for k in range(3):
                p0, p1, p2 = corners[k], corners[(k + 1) % 3], corners[(k + 2) % 3]
                if {p0, p1} == {a, b}:
                    extra += [(p0, m, p2), (m, p1, p2)]
            removed.append(q)
    v, f = np.vstack([v, points]), np.vstack([np.delete(f, removed, 0), extra])
    debris = [_ball(_unit(rng.normal(size=3)) * rng.uniform(1.4, 1.6), rng.uniform(.004, .02), 1) for _ in range(6)]
    v, f = _join((v, f), *debris)
    return v, f, _head_strokes(v, f), {'preset': 'ORGANIC', 'closed': False, 'openings': 5, 'islands': 7}


@register('broken', 80_000)
def _broken(size):
    """The head with every topological fault at once: seams unwelded exactly and with a gap, fins, a double wall that
    shares its rim, doubled, reversed and zero-area triangles, flipped patches, parts that touch in one vertex."""
    rng = np.random.default_rng(SEED)
    v, f, _ = _sdf_mesh(_head_sdf, *_HEAD_BOX, size)
    normals = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    centre = v[f].mean(1)

    def patch(direction, count):
        seed = (centre @ _unit(_v(*direction))).argmax()
        return np.argsort(np.linalg.norm(centre - centre[seed], axis=1), kind='stable')[:count]

    def own_vertices(chosen, shift):
        nonlocal v
        used, index = np.unique(f[chosen], return_inverse=True)
        f[chosen] = index.reshape(-1, 3) + len(v)
        v = np.vstack([v, v[used] + shift])
    share = len(f) // 40
    own_vertices(patch((1, .6, .9), share), 0.0)                                # doubled vertices
    own_vertices(patch((-1, .8, .4), share), 0.0)
    wide = patch((.2, 1, .1), 2 * share)
    own_vertices(wide, 4e-4 * _unit(normals[wide].sum(0)))                      # a step too wide to weld
    for direction in ((-.3, .4, 1), (.4, 1, -.6), (-.8, 0, -.4)):
        flipped = patch(direction, share // 3)
        f[flipped] = f[flipped][:, ::-1]
    extra = []
    double = f[patch((.6, .2, 1), share)]                                       # a second wall just below the first
    edges = np.sort(np.concatenate([double[:, [0, 1]], double[:, [1, 2]], double[:, [2, 0]]]), 1)
    unique, times = np.unique(edges, axis=0, return_counts=True)
    inner = np.setdiff1d(double, unique[times == 1])
    index = np.arange(len(v))
    index[inner] = len(v) + np.arange(len(inner))
    v = np.vstack([v, v[inner] * .985])
    extra.append(index[double][:, ::-1])
    pick = rng.choice(len(f), 460, replace=False)
    extra.append(f[pick[:200]])                                                 # doubled
    extra.append(f[pick[200:300]][:, ::-1])                                     # doubled the other way round
    a, b, c = f[pick[300:340]].T                                                # fins
    tip = v[a] * 1.06
    extra.append(np.stack([a, b, len(v) + np.arange(40)], 1))
    v = np.vstack([v, tip])
    a, b, c = f[pick[340:440]].T                                                # zero area: two equal corners, or a line
    extra.append(np.stack([a[:50], b[:50], b[:50]], 1))
    extra.append(np.stack([a[50:], b[50:], len(v) + np.arange(50)], 1))
    v = np.vstack([v, (v[a[50:]] + v[b[50:]]) / 2])
    for touch in f[pick[440:460], 0]:                                           # tetrahedra that hang on one vertex
        n = len(v)
        d = _unit(v[touch])
        u, w = assets._frame(d[None])
        v = np.vstack([v, v[touch] + .05 * d + .02 * np.vstack([u, -.5 * u + .87 * w, -.5 * u - .87 * w])])
        extra.append(np.array([(n, n + 1, n + 2), (touch, n + 1, n), (touch, n + 2, n + 1), (touch, n, n + 2)]))
    v = np.vstack([v, rng.uniform(-1, 1, (25, 3))])                             # loose vertices
    f = np.vstack([f, *extra])
    return v, f, _head_strokes(v, f), {'closed': False, 'islands': None, 'dirty': True}


# -- check -----------------------------------------------------------------------------------------------------------

def _point_triangle(p, a, b, c):
    """Distance from each point to each of its own triangles, float64, arrays (n, 3)."""
    ab, ac, ap = b - a, c - a, p - a
    n = np.cross(ab, ac)
    nn = np.maximum((n * n).sum(1), 1e-300)
    w = (np.cross(ab, ap) * n).sum(1) / nn
    u = (np.cross(ap, ac) * n).sum(1) / nn
    plane = np.where((u >= 0) & (w >= 0) & (u + w <= 1), np.abs((ap * n).sum(1)) / np.sqrt(nn), np.inf)
    for s, e in ((a, b), (b, c), (c, a)):
        d = e - s
        t = np.clip(((p - s) * d).sum(1) / np.maximum((d * d).sum(1), 1e-300), 0, 1)
        plane = np.minimum(plane, np.linalg.norm(p - s - t[:, None] * d, axis=1))
    return plane


def surface_distance(co, tris, points, cell=None) -> np.ndarray:
    """Distance of each point to the mesh, by brute force over nearby triangles; inf when it is farther than a cell.
    Independent of the ray casts that made the strokes."""
    co, points = np.asarray(co, float), np.asarray(points, float)
    base = co[tris[0, 0]]
    corner = (co - base)[tris]
    points = points - base
    cell = cell or float(np.linalg.norm(np.ptp(co, axis=0))) / 200
    low, high = corner.min(1), corner.max(1)
    out = np.full(len(points), np.inf)
    keys = np.floor(points / (8 * cell)).astype(int)
    for key in np.unique(keys, axis=0):
        mine = np.flatnonzero((keys == key).all(1))
        lo, hi = key * 8 * cell - cell, (key + 1) * 8 * cell + cell
        near = np.flatnonzero(((high >= lo) & (low <= hi)).all(1))
        for i in mine:
            t = near[((high[near] >= points[i] - cell) & (low[near] <= points[i] + cell)).all(1)]
            if len(t):
                out[i] = _point_triangle(np.broadcast_to(points[i], (len(t), 3)), *corner[t].transpose(1, 0, 2)).min()
    return out


def check(co, tris, strokes, notes) -> list[str]:
    """Problems of a generated mesh and its strokes; empty when all is well."""
    bad = []
    if co.dtype != np.float32 or tris.dtype != np.int32 or co.shape[1:] != (3,) or tris.shape[1:] != (3,):
        bad.append('wrong array types')
    if not np.isfinite(co).all():
        bad.append('a coordinate is not finite')
    if tris.min() < 0 or tris.max() >= len(co):
        bad.append('an index is out of range')
        return bad
    diagonal = float(np.linalg.norm(np.ptp(co.astype(float), axis=0)))
    tolerance = 2e-6 * diagonal + 4 * float(np.spacing(np.abs(co).max()))
    kinds = {s.kind for s in strokes}
    if not {'FLOW', 'LOOP', 'DENSITY'} <= kinds:
        bad.append(f'only {sorted(kinds)} strokes')
    if len({s.id for s in strokes}) != len(strokes):
        bad.append('stroke ids repeat')
    plane = notes['symmetry']
    if plane and not any((s.points @ np.float32(plane[:3]) > plane[3]).any()
                         and (s.points @ np.float32(plane[:3]) < plane[3]).any() for s in strokes if s.kind != 'SEAM'):
        bad.append('no stroke crosses the mirror plane')
    for s in strokes:
        name = f'stroke {s.id} {s.kind}'
        if len(s.points) < 24 or len(s.points) != len(s.normals) or s.points.dtype != np.float32:
            bad.append(f'{name}: {len(s.points)} points')
        if np.abs(np.linalg.norm(s.normals, axis=1) - 1).max() > 1e-4:
            bad.append(f'{name}: normals are not unit length')
        distance = surface_distance(co, tris, s.points)
        if distance.max() > tolerance:
            bad.append(f'{name}: up to {distance.max() / diagonal:.2g} diagonals off the surface')
    p = co.astype(float)[tris] - co[tris[0, 0]]
    if notes['closed'] and (np.cross(p[:, 0], p[:, 1]) * p[:, 2]).sum() <= 0:
        bad.append('inside out')
    return bad
