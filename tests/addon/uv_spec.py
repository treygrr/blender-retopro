# SPDX-License-Identifier: GPL-3.0-or-later
"""Specification tests of the UV step (work package A5), written from the documents and not from the code.

Sources: PLAN.md section 3 (screen 4) and section 6; ARCHITECTURE sections 4, 5, 6.8, 7.2, 9.3, 11 and 13 (A5).
The file is not called test_*.py on purpose, so that `run-tests.sh addon` leaves it out. Run it with

    tools/run-tests.sh --own uv addon/uv_spec

Strokes are given by replacing `guides_api`, as ARCHITECTURE 12.3 describes. Everything is measured here again from the
mesh and its UVs, so the package's own `validate` is never the only witness. A comment that starts with "AMBIGUOUS:"
marks a reading of a passage that the documents leave open.
"""
from __future__ import annotations

import contextlib
import copy
import ctypes
import hashlib
import inspect
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import types
from unittest import mock

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

import assets
import harness
from harness import RetoProTest, addon_module

OURS = 'RetoProUV'                                   # ARCHITECTURE 4
CHECKER = 'RetoPro Checker'
AUTO_SEAM = 'retopro_auto_seam'                      # ARCHITECTURE 9.3, step 3
LOCKED = 'The retopo mesh needs UVs'                 # ARCHITECTURE 7.2
NO_USER_MAP = 'This mesh has no UV map of your own'  # ARCHITECTURE 9.3
STALE = 'Seams changed since the unwrap. Unwrap again to use them'       # ARCHITECTURE 6.8
REPORT_KEYS = {'islands', 'flipped', 'overlap_ratio', 'out_of_bounds', 'stretch', 'ok'}


# -- quad meshes: (co, quads) ----------------------------------------------------------------------------------------

def cube_quads(n: int = 16) -> tuple[np.ndarray, np.ndarray]:
    """Cube from -1 to 1 with n x n quads per side, counter-clockwise from outside."""
    points, faces = [], []
    a, b = (x.ravel() for x in np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij'))
    i, j = (x.ravel() for x in np.meshgrid(np.arange(n), np.arange(n), indexing='ij'))
    for axis in range(3):
        for side in (0, n):
            p = np.empty((a.size, 3), np.int64)
            p[:, axis], p[:, (axis + 1) % 3], p[:, (axis + 2) % 3] = side, a, b
            q = i * (n + 1) + j + len(points) * a.size
            quad = np.stack([q, q + n + 1, q + n + 2, q + 1], 1)
            points.append(p)
            faces.append(quad if side else quad[:, ::-1])
    p, index = np.unique(np.concatenate(points), axis=0, return_inverse=True)
    return p * 2.0 / n - 1, index.ravel()[np.concatenate(faces)]


def sphere_quads(n: int = 16) -> tuple[np.ndarray, np.ndarray]:
    """Unit sphere of 6 n^2 quads. With an even n the plane z = 0 is a ring of edges."""
    p, quads = cube_quads(n)
    p = np.tan(p * np.pi / 4)
    return p / np.linalg.norm(p, axis=1, keepdims=True), quads


def bowl_quads(n: int = 16) -> tuple[np.ndarray, np.ndarray]:
    """The sphere without its faces above z = 0.6: one opening."""
    co, quads = sphere_quads(n)
    used, index = np.unique(quads[co[quads].mean(1)[:, 2] < .6], return_inverse=True)
    return co[used], index.reshape(-1, 4)


def capsule_quads(n: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """The arm of assets.capsule: radius 0.5, straight part 3 long, along z. Even quads everywhere."""
    co, quads = sphere_quads(n)
    co = co * .5
    upper = co[quads].mean(1)[:, 2] > 0
    ring = np.flatnonzero(np.abs(co[:, 2]) < 1e-9)
    ring = ring[np.argsort(np.arctan2(co[ring, 1], co[ring, 0]))]
    rows = round(3 / (np.pi / len(ring)))
    top = np.arange(len(co)) + len(co)
    points = [co - (0, 0, 1.5), co + (0, 0, 1.5)]
    faces = [quads[~upper], top[quads[upper]]]
    below, count = ring, 2 * len(co)
    for row in range(1, rows + 1):
        above = top[ring] if row == rows else np.arange(count, count + len(ring))
        if row < rows:
            points.append(co[ring] + (0, 0, 3 * row / rows - 1.5))
            count += len(ring)
        faces.append(np.stack([below, np.roll(below, -1), np.roll(above, -1), above], 1))
        below = above
    co, quads = np.concatenate(points), np.concatenate(faces)
    used, index = np.unique(quads, return_inverse=True)      # each half of the sphere exists twice
    return co[used], index.reshape(-1, 4)


def torus_quads(nu: int = 48, nv: int = 20, big: float = 1.0, small: float = .4) -> tuple[np.ndarray, np.ndarray]:
    i, j = (x.ravel() for x in np.meshgrid(np.arange(nu), np.arange(nv), indexing='ij'))
    a, b = 2 * np.pi * i / nu, 2 * np.pi * j / nv
    r = big + small * np.cos(b)
    k, m = (i + 1) % nu, (j + 1) % nv
    return (np.stack([r * np.cos(a), r * np.sin(a), small * np.sin(b)], 1),
            np.stack([i * nv + j, k * nv + j, k * nv + m, i * nv + m], 1))


def two_quads() -> tuple[np.ndarray, np.ndarray]:
    """The two spheres of assets.two_spheres: radius 1, and radius 0.3 beside it."""
    a, f = sphere_quads(14)
    b, g = sphere_quads(8)
    return np.vstack([a, b * .3 + (2.2, 0, 0)]), np.vstack([f, g + len(a)])


def grid_quads(n: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Flat square from 0 to 1, facing +Z."""
    x, y = (v.ravel() for v in np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij'))
    i, j = (v.ravel() for v in np.meshgrid(np.arange(n), np.arange(n), indexing='ij'))
    q = i * (n + 1) + j
    return np.stack([x / n, y / n, 0 * x], 1), np.stack([q, q + n + 1, q + n + 2, q + 1], 1)


def ring_stroke(kind: str, points, *, number: int = 1, closed: bool = True):
    """A stroke with outward normals taken from the origin's axis; good enough for shapes around the z axis."""
    points = np.asarray(points, float)
    return assets.make_stroke(number, kind, points, points / np.linalg.norm(points, axis=1, keepdims=True),
                              closed=closed)


def circle(radius: float, z: float, count: int = 200) -> np.ndarray:
    t = np.linspace(0, 2 * np.pi, count, endpoint=False)
    return np.stack([radius * np.cos(t), radius * np.sin(t), np.full(count, z)], 1)


# -- measuring -------------------------------------------------------------------------------------------------------

def read(collection, name: str, width: int, dtype) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values.reshape(-1, width) if width > 1 else values


def groups(count: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Connected components: a label from 0 for each of `count` items that are joined by the pairs (a, b)."""
    label = np.arange(count)
    while True:
        low = np.minimum(label[a], label[b])
        new = label.copy()
        np.minimum.at(new, a, low)
        np.minimum.at(new, b, low)
        new = new[new]
        if np.array_equal(new, label):
            return np.unique(label, return_inverse=True)[1].ravel()
        label = new


class Layout:
    """A mesh with one of its UV maps, in world space, measured without the addon."""

    def __init__(self, obj, layer: str):
        me = obj.data
        matrix = np.array(obj.matrix_world)
        self.co = read(me.vertices, 'co', 3, np.float32).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]
        self.vert = read(me.loops, 'vertex_index', 1, np.int32)
        self.edge = read(me.loops, 'edge_index', 1, np.int32)
        self.uv = read(me.uv_layers[layer].uv, 'vector', 2, np.float32).astype(float)
        start = read(me.polygons, 'loop_start', 1, np.int32)
        size = read(me.polygons, 'loop_total', 1, np.int32)
        self.faces = len(start)
        self.face = np.repeat(np.arange(self.faces), size)
        self.next = np.arange(len(self.vert)) + 1
        self.next[start + size - 1] = start
        self.edges = read(me.edges, 'vertices', 2, np.int32)
        self.seam = read(me.edges, 'use_seam', 1, bool)
        self.edge_length = np.linalg.norm(self.co[self.edges[:, 0]] - self.co[self.edges[:, 1]], axis=1)
        self.mean_edge = float(self.edge_length.mean())
        me.calc_loop_triangles()
        self.tri = read(me.loop_triangles, 'loops', 3, np.int32)
        self.tri_face = read(me.loop_triangles, 'polygon_index', 1, np.int32)
        self.centre = np.stack([np.bincount(self.face, self.co[self.vert, k]) for k in range(3)], 1) / size[:, None]
        p, q = self.uv, self.uv[self.next]
        self.uv_area = np.bincount(self.face, p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]) / 2
        t = self.co[self.vert[self.tri]]
        self.tri_area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1) / 2
        self.area = np.bincount(self.tri_face, self.tri_area, self.faces)
        self._find_islands()

    def _find_islands(self) -> None:
        """Faces are in one island when they share an edge with the same UVs on both sides."""
        n = len(self.vert)
        order = np.argsort(self.edge, kind='stable')
        same = self.edge[order[1:]] == self.edge[order[:-1]]
        a, b = order[:-1][same], order[1:][same]
        turned = self.vert[a] != self.vert[b]                # neighbours run along their edge in opposite directions
        b0, b1 = np.where(turned, self.next[b], b), np.where(turned, b, self.next[b])
        joined = ((np.abs(self.uv[a] - self.uv[b0]) < 1e-6).all(1)
                  & (np.abs(self.uv[self.next[a]] - self.uv[b1]) < 1e-6).all(1))
        a, b, b0, b1 = (x[joined] for x in (a, b, b0, b1))
        self.island = groups(self.faces, self.face[a], self.face[b])
        self.islands = int(self.island.max()) + 1
        self.inner = np.zeros(n, bool)                       # corners whose edge continues in the same island
        self.inner[a] = self.inner[b] = True
        # corners that are one point of the UV map, for the topology of an island
        self.corner = groups(n, np.concatenate([a, self.next[a]]), np.concatenate([b0, b1]))

    def flipped(self) -> int:
        return int((self.uv_area < 0).sum())

    def overlap(self, resolution: int = 2048) -> float:
        """Texels covered more than once, as a share of the covered ones. Counted by the harness, not by the
        addon's rasteriser: the addon's own validator relies on that one, and this class judges the validator."""
        count = harness.texel_cover(self.uv[self.tri], resolution)
        return float((count > 1).sum() / max((count > 0).sum(), 1))

    def euler(self) -> np.ndarray:
        """V - E + F of each island; 1 for a disc."""
        of_corner = self.island[self.face]
        first = np.unique(self.corner, return_index=True)[1]
        points = np.bincount(of_corner[first], minlength=self.islands)
        sides = np.bincount(of_corner, np.where(self.inner, .5, 1.0), self.islands)
        return np.rint(points - sides + np.bincount(self.island, minlength=self.islands)).astype(int)

    def distance_to_seams(self, points) -> np.ndarray:
        """Distance of each world-space point to the nearest seam, in mean edge lengths."""
        ends = self.co[self.edges[self.seam]]
        points = np.asarray(points, float)
        if not len(ends):
            return np.full(len(points), np.inf)
        a, d = ends[:, 0], ends[:, 1] - ends[:, 0]
        t = np.clip(np.einsum('pek,ek->pe', points[:, None] - a, d) / np.maximum((d * d).sum(1), 1e-30), 0, 1)
        return np.linalg.norm(points[:, None] - (a + t[..., None] * d), axis=2).min(1) / self.mean_edge

    def _to_uv(self, tri: np.ndarray, direction: np.ndarray) -> np.ndarray:
        """World-space directions on the given triangles, as directions in the UV map."""
        p, u = self.co[self.vert[self.tri[tri]]], self.uv[self.tri[tri]]
        e = np.stack([p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]], 2)
        weights = np.linalg.pinv(e) @ direction[..., None]
        return (np.stack([u[:, 1] - u[:, 0], u[:, 2] - u[:, 0]], 2) @ weights)[..., 0]

    def flow_errors(self, strokes, minimum: float = 4.0) -> dict[int, float]:
        """Island -> angle in degrees between the mean stroke direction on it and the vertical. Only islands with at
        least `minimum` edge lengths of stroke. The mean is that of 9.3 step 7: double angle, weighted by length."""
        tree = BVHTree.FromPolygons(self.co.tolist(), self.vert[self.tri].tolist(), all_triangles=True)
        total: dict[int, list] = {}
        for stroke in strokes:
            points = np.asarray(stroke.points, float)
            if stroke.closed:
                points = np.vstack([points, points[:1]])
            step = np.diff(points, axis=0)
            hit = np.array([tree.find_nearest(p)[2] for p in ((points[1:] + points[:-1]) / 2).tolist()])
            uv = self._to_uv(hit, step)
            twice = 2 * np.arctan2(uv[:, 1], uv[:, 0])
            length = np.linalg.norm(step, axis=1)
            for island in np.unique(self.island[self.tri_face[hit]]):
                on = self.island[self.tri_face[hit]] == island
                entry = total.setdefault(int(island), [0.0, 0.0, 0.0])
                entry[0] += float((length * np.cos(twice))[on].sum())
                entry[1] += float((length * np.sin(twice))[on].sum())
                entry[2] += float(length[on].sum())
        out = {}
        for island, (x, y, length) in total.items():
            if length >= minimum * self.mean_edge:
                angle = math.degrees(math.atan2(y, x) / 2) % 180
                out[island] = abs(angle - 90)
        return out

    def up(self, island: int) -> float:
        """Mean V direction of world +Z on an island, -1 to 1."""
        tri = np.flatnonzero(self.island[self.tri_face] == island)
        uv = self._to_uv(tri, np.tile((0.0, 0.0, 1.0), (len(tri), 1)))
        mean = (uv * self.tri_area[tri, None]).sum(0)
        return float(mean[1] / max(np.linalg.norm(mean), 1e-30))

    def gap(self) -> float:
        """Smallest distance between the outlines of two islands, in UV units."""
        rim = np.flatnonzero(~self.inner)
        a, b, own = self.uv[rim], self.uv[self.next[rim]], self.island[self.face[rim]]
        steps = np.linspace(0, 1, 9)[:, None, None]
        points = (a + steps * (b - a)).reshape(-1, 2)
        own = np.tile(own, 9)
        best = math.inf
        for island in range(self.islands):
            others = np.flatnonzero(own != island)
            if not len(others):
                continue
            tree = KDTree(int((own == island).sum()))
            for i, p in enumerate(points[own == island]):
                tree.insert((*p, 0), i)
            tree.balance()
            low, high = points[own == island].min(0) - .1, points[own == island].max(0) + .1
            near = others[((points[others] > low) & (points[others] < high)).all(1)]
            best = min([best] + [tree.find((*p, 0))[2] for p in points[near]])
        return best

    def box_excess(self, island: int) -> float:
        """Area of the axis-parallel bounding box of an island, divided by that of its smallest bounding rectangle."""
        points = self.uv[self.island[self.face] == island]
        angle = np.radians(np.arange(0, 90, .5))
        u = points @ np.stack([np.cos(angle), np.sin(angle)])
        v = points @ np.stack([-np.sin(angle), np.cos(angle)])
        areas = np.ptp(u, axis=0) * np.ptp(v, axis=0)
        return float(areas[0] / areas.min())


def uv_bytes(obj, layer: str) -> bytes:
    return read(obj.data.uv_layers[layer].uv, 'vector', 2, np.float32).tobytes()


def set_uv(obj, layer: str, values) -> None:
    """Create the map if needed and give every corner its UV."""
    found = obj.data.uv_layers.get(layer) or obj.data.uv_layers.new(name=layer)
    found.uv.foreach_set('vector', np.ascontiguousarray(values, np.float32).ravel())


def corners(obj) -> np.ndarray:
    """Local position of every face corner."""
    return read(obj.data.vertices, 'co', 3, np.float32)[read(obj.data.loops, 'vertex_index', 1, np.int32)]


# -- guides without Grease Pencil ------------------------------------------------------------------------------------

class Guides:
    """Answers for guides_api, with any list of strokes."""

    def __init__(self, strokes=()):
        self.strokes = list(strokes)
        self.spacings: list[float] = []
        self.fail: Exception | None = None

    def extract(self, context, *, kinds=assets.KINDS, spacing, mirror=None):
        self.spacings.append(spacing)
        if self.fail is not None:
            raise self.fail
        return [copy.deepcopy(s) for s in self.strokes if s.kind in kinds]

    def fingerprint(self, context, kinds) -> str:
        digest = hashlib.sha256()
        for s in self.strokes:
            if s.kind in kinds:
                digest.update(repr((s.id, s.kind, s.closed, s.strength)).encode() + s.points.tobytes())
        return digest.hexdigest()

    def counts(self, context) -> dict:
        return {kind: sum(s.kind == kind for s in self.strokes) for kind in assets.KINDS}

    def has_strokes(self, context, kinds=assets.KINDS) -> bool:
        return any(s.kind in kinds for s in self.strokes)

    def stroke_ids(self, context) -> set:
        return {s.id for s in self.strokes}


@contextlib.contextmanager
def everything_printed():
    """Python's and Blender's own output. Blender prints operator reports in background mode through C."""
    out = types.SimpleNamespace(text='')
    python = io.StringIO()
    flush = getattr(ctypes.CDLL(None), 'fflush', None) if os.name == 'posix' else None
    sys.stdout.flush()
    sys.stderr.flush()
    if flush:
        flush(None)
    with tempfile.TemporaryFile() as fh:
        saved = os.dup(1), os.dup(2)
        try:
            os.dup2(fh.fileno(), 1)
            os.dup2(fh.fileno(), 2)
            with contextlib.redirect_stdout(python), contextlib.redirect_stderr(python):
                yield out
        finally:
            if flush:
                flush(None)
            for number, old in zip((1, 2), saved):
                os.dup2(old, number)
                os.close(old)
            fh.seek(0)
            out.text = python.getvalue() + fh.read().decode('utf-8', 'replace')


# -- tests -----------------------------------------------------------------------------------------------------------

class UvSpec(RetoProTest):
    """Helpers for all classes below."""

    def setUp(self) -> None:
        super().setUp()
        self.api = addon_module('uv.api')
        self.step = addon_module('uv.step').STEP
        self.steps = addon_module('core.steps')
        self.guides = Guides()
        module = addon_module('guides.api')
        for name in ('extract', 'fingerprint', 'counts', 'has_strokes', 'stroke_ids'):
            patch = mock.patch.object(module, name, getattr(self.guides, name))
            patch.start()
            self.addCleanup(patch.stop)

    # content

    def add_low(self, shape, *, name: str = 'Head', matrix: Matrix | None = None):
        """A source and its retopo with the same shape, linked as Generate leaves them. No UVs."""
        co, quads = shape
        bridge, scene = addon_module('core.mesh_bridge'), addon_module('core.scene')
        source = assets.to_object(name, co, np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]]))
        if matrix is not None:
            source.matrix_world = matrix
            self.ctx.view_layer.update()
        self.pick_source(source)
        rigid = bridge.rigid_matrix(source)
        world = np.asarray(co, float) @ np.array(source.matrix_world)[:3, :3].T + np.array(source.matrix_world)[:3, 3]
        me = bridge.build_mesh(name + '_retopo', world, quads.ravel(), np.arange(0, quads.size + 1, 4), rigid)
        low = bpy.data.objects.new(me.name, me)
        scene.link_beside(self.ctx, low, source)
        low.matrix_world = rigid
        low.retopro.role, low.retopro.source = 'LOW', source
        scene.set_link(self.ctx, source, low=low)
        self.ctx.view_layer.update()
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 3
        return low

    def flat_low(self, n: int = 4):
        """A flat square whose map `Good` has the exact shape of the mesh."""
        low = self.add_low(grid_quads(n), name='Plate')
        set_uv(low, 'Good', corners(low)[:, :2] * .8 + .1)
        return low

    # operators

    def call(self, name: str) -> tuple[set, str]:
        """Run `retopro.<name>` and return its result and all it said. An expected failure is never a traceback."""
        self.runtime.clear_message()
        result = {'CANCELLED'}
        with everything_printed() as printed:
            try:
                result = getattr(bpy.ops.retopro, name)()
            except RuntimeError as ex:               # an error report or a failed poll
                print(ex)
        text = ' '.join((printed.text + ' ' + self.runtime.message[1]).split())
        self.assertNotIn('Traceback', text)
        return result, text

    def unwrap(self, low) -> Layout:
        """Auto Unwrap must work. Returns the measured result."""
        result, text = self.call('uv_unwrap')
        self.assertEqual(result, {'FINISHED'}, f'Auto Unwrap failed: {text}')
        self.assertIsNotNone(low.data.uv_layers.get(OURS), f'there is no map {OURS}')
        return Layout(low, OURS)

    def use_existing(self) -> str:
        result, text = self.call('uv_use_existing')
        self.assertEqual(result, {'FINISHED'}, f'Use My UVs failed: {text}')
        return text

    def refused(self, name: str) -> str:
        result, text = self.call(name)
        self.assertNotIn('FINISHED', result, f'{name} must refuse here')
        self.assertNotIn('Not implemented', text, 'this is only the stub')
        self.assertTrue(text.strip(), f'{name} refused without a word')
        return text

    def report(self, low) -> dict:
        self.assertNotEqual(low.retopro.uv_json, '', 'no UV report was stored')
        report = json.loads(low.retopro.uv_json)
        self.assertLessEqual(REPORT_KEYS, set(report))
        return report

    def assert_clean(self, layout: Layout) -> None:
        """PLAN 6: no flipped or overlapping faces; and everything lies in the unit square."""
        self.assertEqual(layout.flipped(), 0, 'flipped faces')
        self.assertEqual(layout.overlap(), 0.0, 'overlapping faces')
        self.assertGreater(layout.uv_area.min(), 0.0, 'a face has no area in the map')
        self.assertGreaterEqual(layout.uv.min(), -1e-6, 'outside of the unit square')
        self.assertLessEqual(layout.uv.max(), 1 + 1e-6, 'outside of the unit square')

    def assert_cut_along(self, layout: Layout, stroke) -> None:
        """ARCHITECTURE 13, A5: strokes become seams within one edge."""
        self.assertLessEqual(layout.distance_to_seams(stroke.points).max(), 1.0,
                             f'part of {stroke.kind} stroke {stroke.id} has no seam within one edge')

    def share_cut(self, layout: Layout, stroke) -> float:
        return float((layout.distance_to_seams(stroke.points) <= .75).mean())

    def assert_separated(self, layout: Layout, first: np.ndarray, second: np.ndarray) -> None:
        self.assertTrue(first.any() and second.any())
        both = set(layout.island[first].tolist()) & set(layout.island[second].tolist())
        self.assertEqual(both, set(), 'an island crosses the seam')

    def drawn(self) -> tuple[list, str]:
        """The UV screen, and all its text in lower case."""
        self.settings.wizard.step = 'UV'
        self.settings.wizard.furthest = max(self.settings.wizard.furthest, 3)
        items = self.draw_wizard()
        return items, harness.screen_text(items).lower()


class Interface(UvSpec):
    def test_api_signatures(self):
        """ARCHITECTURE 9.3: names and arguments of uv/api.py."""
        for name, expected in (('uv_layer', ['context']), ('validate', ['low', 'layer']), ('has_user_work', ['low'])):
            with self.subTest(name):
                self.assertEqual(list(inspect.signature(getattr(self.api, name)).parameters), expected)

    def test_settings(self):
        """ARCHITECTURE 5.1, table .uv: names, types, defaults and ranges."""
        uv = self.settings.uv
        self.assertEqual({e.identifier for e in uv.bl_rna.properties['mode'].enum_items}, {'AUTO', 'EXISTING'})
        self.assertEqual(uv.mode, 'AUTO')
        for name in ('use_seam_strokes', 'use_loop_seams', 'orient_to_flow'):
            self.assertIs(getattr(uv, name), True, name)
        self.assertIs(uv.show_checker, False)
        self.assertAlmostEqual(uv.seam_angle, math.radians(65), places=5)
        self.assertEqual(uv.bl_rna.properties['seam_angle'].type, 'FLOAT')
        self.assertEqual(uv.margin_px, 8)
        margin = uv.bl_rna.properties['margin_px']
        self.assertEqual((margin.type, margin.hard_min, margin.hard_max), ('INT', 0, 64))

    def test_operators_exist_and_need_no_arguments(self):
        """ARCHITECTURE 7.3: uv_unwrap and uv_use_existing, both usable with EXEC_DEFAULT."""
        for name in ('uv_unwrap', 'uv_use_existing'):
            with self.subTest(name):
                rna = getattr(bpy.ops.retopro, name).get_rna_type()
                self.assertEqual([p.identifier for p in rna.properties if p.is_required], [])
                self.assertTrue(hasattr(bpy.types, 'RETOPRO_OT_' + name))

    def test_step(self):
        """ARCHITECTURE 4 and 6.8: the fourth step is UV and has all hooks."""
        self.assertIs(self.steps.steps()[3], self.step)
        self.assertEqual(self.step.id, 'UV')
        for name in ('draw', 'blocker', 'enter', 'leave', 'stale'):
            self.assertTrue(callable(getattr(self.step, name)), name)


class UvLayer(UvSpec):
    def test_nothing_to_find(self):
        """ARCHITECTURE 9.3: '' without a source, without a low-res and without a UV map."""
        self.assertEqual(self.api.uv_layer(self.ctx), '')
        self.pick_source(assets.to_object('Alone', *assets.sphere(2)))
        self.assertEqual(self.api.uv_layer(self.ctx), '')
        self.add_low(cube_quads(2), name='Box')
        self.assertEqual(self.api.uv_layer(self.ctx), '')

    def test_recorded_map_wins(self):
        """ARCHITECTURE 9.3: the recorded map while it exists, also when another one is active for rendering."""
        low = self.flat_low()
        low.data.uv_layers.new(name='Other').active_render = True
        low.retopro.uv_layer = 'Good'
        self.assertEqual(self.api.uv_layer(self.ctx), 'Good')

    def test_recorded_map_is_gone(self):
        """ARCHITECTURE 9.3: otherwise the map that is active for rendering, not the selected one."""
        low = self.flat_low()
        low.data.uv_layers.new(name='Render').active_render = True
        low.data.uv_layers.active = low.data.uv_layers['Good']
        for recorded in ('', 'Removed'):
            low.retopro.uv_layer = recorded
            self.assertEqual(self.api.uv_layer(self.ctx), 'Render')

    def test_low_deleted_like_a_user(self):
        """ARCHITECTURE 5.3 and 7.2: a deleted low-res has no map, and the step locks again."""
        low = self.flat_low()
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.delete_like_user(low)
        self.assertEqual(self.api.uv_layer(self.ctx), '')
        self.assertEqual(self.step.blocker(self.ctx), LOCKED)


class UserWork(UvSpec):
    def test_nothing_of_the_user(self):
        """ARCHITECTURE 9.3: a bare low-res and one with only our automatic map hold no user work."""
        low = self.add_low(cube_quads(4))
        self.assertFalse(self.api.has_user_work(low))
        set_uv(low, OURS, np.zeros((len(low.data.loops), 2)))
        low.retopro.uv_layer, low.retopro.uv_origin = OURS, 'AUTO'
        self.assertFalse(self.api.has_user_work(low))

    def test_each_kind_of_user_work(self):
        """ARCHITECTURE 9.3: a map that is not ours, uv_origin USER, or a hand-marked seam."""
        low = self.add_low(cube_quads(4))
        low.data.edges[3].use_seam = True
        self.assertTrue(self.api.has_user_work(low), 'hand-marked seam')
        low.data.edges[3].use_seam = False
        low.retopro.uv_origin = 'USER'
        self.assertTrue(self.api.has_user_work(low), 'uv_origin USER')
        low.retopro.uv_origin = 'NONE'
        self.assertFalse(self.api.has_user_work(low))
        low.data.uv_layers.new(name='Mine')
        self.assertTrue(self.api.has_user_work(low), 'a map of the user')

    def test_auto_unwrap_is_not_user_work(self):
        """ARCHITECTURE 9.2 and 9.3: after an untouched Auto Unwrap Regenerate need not ask; a seam marked later counts."""
        low = self.add_low(capsule_quads())
        self.guides.strokes = assets.capsule_strokes('SEAM')
        layout = self.unwrap(low)
        self.assertTrue(layout.seam.any())
        self.assertFalse(self.api.has_user_work(low), 'our own seams were taken for hand-marked ones')
        low.data.edges[int(np.flatnonzero(~layout.seam)[0])].use_seam = True
        self.assertTrue(self.api.has_user_work(low))


class Validate(UvSpec):
    def check(self, low, layer: str = 'Good') -> dict:
        report = self.api.validate(low, layer)
        self.assertLessEqual(REPORT_KEYS, set(report))
        self.assertTrue(math.isfinite(report['stretch']))
        json.dumps(report)                           # it is stored in uv_json
        return report

    def test_good_map(self):
        """ARCHITECTURE 9.3: a clean map is one island without any problem."""
        report = self.check(self.flat_low())
        self.assertEqual({k: report[k] for k in ('islands', 'flipped', 'overlap_ratio', 'out_of_bounds')},
                         {'islands': 1, 'flipped': 0, 'overlap_ratio': 0, 'out_of_bounds': 0})
        self.assertIs(bool(report['ok']), True)

    def test_islands(self):
        """ARCHITECTURE 9.3: `islands` counts the separate pieces of the map, not of the mesh."""
        low = self.flat_low()
        co = corners(low)
        right = np.repeat(co.reshape(-1, 4, 3).mean(1)[:, 0] > .5, 4)
        set_uv(low, 'Good', co[:, :2] * .4 + .05 + np.where(right[:, None], (.3, 0), 0))
        report = self.check(low)
        self.assertEqual(report['islands'], 2)
        self.assertTrue(report['ok'])

    def test_flipped_faces(self):
        """ARCHITECTURE 9.3, PLAN 6: flipped faces are counted, and the map is not ok."""
        low = self.flat_low()
        uv = corners(low)[:, :2] * .8 + .1
        set_uv(low, 'Good', uv * (-1, 1) + (1, 0))
        report = self.check(low)
        # AMBIGUOUS: the documents do not say whether `flipped` counts faces or triangles. PLAN speaks of faces.
        self.assertEqual(report['flipped'], 16)
        self.assertFalse(report['ok'])

    def test_one_flipped_face(self):
        """ARCHITECTURE 9.3: a single flipped face is found."""
        low = self.flat_low()
        uv = corners(low)[:, :2] * .8 + .1
        uv[:4] = uv[:4] * (-1, 1) + (2 * uv[:4, 0].mean(), 0)
        set_uv(low, 'Good', uv)
        report = self.check(low)
        self.assertEqual(report['flipped'], 1)
        self.assertFalse(report['ok'])

    def test_overlap(self):
        """ARCHITECTURE 9.3, PLAN 6: `overlap_ratio` is 0 without and grows with overlapping area; not ok then."""
        low = self.flat_low()
        co = corners(low)
        right = np.repeat(co.reshape(-1, 4, 3).mean(1)[:, 0] > .5, 4)
        ratios = []
        for shift in (.125, .5):                     # a quarter of each half, then all of it, lies on the other half
            set_uv(low, 'Good', co[:, :2] * .8 + .1 - np.where(right[:, None], (shift * .8, 0), 0))
            report = self.check(low)
            ratios.append(report['overlap_ratio'])
            self.assertFalse(report['ok'])
            self.assertEqual(report['flipped'], 0)
        # AMBIGUOUS: the base of the ratio is not defined (covered texels, or the area of all faces).
        self.assertGreater(ratios[0], .1)
        self.assertGreater(ratios[1], ratios[0])
        self.assertGreaterEqual(ratios[1], .49)
        self.assertLessEqual(ratios[1], 1.0)

    def test_new_map_of_blender(self):
        """ARCHITECTURE 9.3: the map that Blender's + button makes puts every face on the whole square: not ok."""
        low = self.flat_low()
        low.data.uv_layers.remove(low.data.uv_layers['Good'])        # else the new map would be a copy of it
        low.data.uv_layers.new(name='Fresh')
        report = self.check(low, 'Fresh')
        self.assertGreater(report['overlap_ratio'], .9)
        self.assertFalse(report['ok'])

    def test_collapsed_map(self):
        """PLAN 6: a map in which every face is one point cannot be baked with."""
        low = self.flat_low()
        set_uv(low, 'Good', np.zeros((len(low.data.loops), 2)))
        # AMBIGUOUS: such faces are neither flipped nor overlapping, and the documents do not mention them.
        self.assertFalse(self.check(low)['ok'])

    def test_out_of_bounds(self):
        """ARCHITECTURE 9.3: `out_of_bounds` is not 0 when faces leave the unit square."""
        low = self.flat_low()
        set_uv(low, 'Good', corners(low)[:, :2] * .8 + .6)
        report = self.check(low)
        self.assertGreater(report['out_of_bounds'], 0)
        # AMBIGUOUS: it is not said whether this alone makes the map not ok. Nothing outside the square is baked.
        self.assertFalse(report['ok'])

    def test_stretch(self):
        """ARCHITECTURE 9.3: `stretch` is worse for a stretched map than for an exact one, at any size of the map."""
        # AMBIGUOUS: neither scale nor neutral value of `stretch` is defined, so only the order is tested.
        low = self.flat_low()
        exact = self.check(low)['stretch']
        set_uv(low, 'Good', corners(low)[:, :2] * .4 + .1)
        self.assertAlmostEqual(self.check(low)['stretch'], exact, places=3)
        set_uv(low, 'Good', corners(low)[:, :2] * (.8, .2) + .1)
        self.assertGreater(self.check(low)['stretch'], exact + .01)

    def test_reads_the_named_map_and_changes_nothing(self):
        """ARCHITECTURE 9.3: the argument decides which map is judged; validate only reads."""
        low = self.flat_low()
        set_uv(low, 'Bad', corners(low)[:, :2] * (-.8, .8) + (.9, .1))
        low.data.uv_layers.active = low.data.uv_layers['Bad']
        other = assets.to_object('Other', *assets.sphere(1))
        self.ctx.view_layer.objects.active = other
        with self.assert_source_untouched(low):
            self.assertTrue(self.check(low, 'Good')['ok'])
            self.assertFalse(self.check(low, 'Bad')['ok'])
        self.assertEqual(low.data.uv_layers.active.name, 'Bad')
        self.assertEqual(self.ctx.view_layer.objects.active, other)
        self.assertEqual(self.ctx.mode, 'OBJECT')


class AutoUnwrap(UvSpec):
    """PLAN 6 and ARCHITECTURE 13, A5: the test meshes, without strokes unless said otherwise."""

    def check_shape(self, low) -> Layout:
        layout = self.unwrap(low)
        self.assert_clean(layout)
        self.assertTrue(self.api.validate(low, OURS)['ok'], 'validate must be ok on all test meshes')
        return layout

    def test_sphere(self):
        """A5 Verify: sphere. 9.3 step 4: charts under 24 faces are merged when nothing forces them."""
        layout = self.check_shape(self.add_low(sphere_quads()))
        self.assertGreaterEqual(np.bincount(layout.island).min(), 24)

    def test_capsule(self):
        """A5 Verify: capsule."""
        self.check_shape(self.add_low(capsule_quads()))

    def test_blob(self):
        """A5 Verify: blob, the head-like shape."""
        low = self.make_low(assets.to_object('Blob', *assets.blob()), 2000, uv=False)
        self.check_shape(low)

    def test_cube(self):
        """A5 Verify: cube, with sharp edges."""
        self.check_shape(self.add_low(cube_quads()))

    def test_bowl(self):
        """A5 Verify: bowl. ARCHITECTURE 11: an opening is a border."""
        self.check_shape(self.add_low(bowl_quads()))

    def test_two_islands(self):
        """A5 Verify: two islands. 9.3 step 6: all islands get the same scale."""
        layout = self.check_shape(self.add_low(two_quads()))
        scale = np.sqrt(np.bincount(layout.island, layout.uv_area) / np.bincount(layout.island, layout.area))
        self.assertLess(scale.max() / scale.min(), 1.05, 'islands have different texel densities')

    def test_torus(self):
        """A5 Verify: torus. A handle inside a chart was never tried in the study."""
        self.check_shape(self.add_low(torus_quads()))

    def test_ten_thousand_quads(self):
        """A5 Verify: 10000 quads in under 15 s, and still clean."""
        low = self.make_low(assets.to_object('Blob', *assets.blob()), 10000, uv=False)
        seconds = []
        while not seconds or (len(seconds) < 2 and seconds[0] >= 15):        # once more: the machine may be busy
            begin = time.perf_counter()
            layout = self.unwrap(low)
            seconds.append(time.perf_counter() - begin)
        self.assert_clean(layout)
        self.assertLess(min(seconds), 15.0, f'seconds of each try: {seconds}')

    def test_moved_turned_and_scaled(self):
        """ARCHITECTURE 6.4 and 8.4: strokes are in world space, the low-res has the source's place and scale 1."""
        matrix = Matrix.LocRotScale(Vector((3, -2, 1)), Matrix.Rotation(.9, 3, Vector((1, 2, .5)).normalized()),
                                    Vector((1.5, 1.5, 1.5)))
        low = self.add_low(capsule_quads(), matrix=matrix)
        stroke = assets.capsule_strokes('SEAM')[0]
        m = np.array(matrix)
        stroke.points = (stroke.points @ m[:3, :3].T + m[:3, 3]).astype(np.float32)
        self.guides.strokes = [stroke]
        layout = self.check_shape(low)
        self.assert_cut_along(layout, stroke)

    def test_what_is_recorded(self):
        """ARCHITECTURE 5.2 and 9.3: map name, origin, and the report with `seams_key`."""
        low = self.add_low(capsule_quads())
        self.guides.strokes = assets.capsule_strokes('SEAM')
        layout = self.unwrap(low)
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), (OURS, 'AUTO'))
        self.assertEqual(self.api.uv_layer(self.ctx), OURS)
        report = self.report(low)
        self.assertEqual(report['seams_key'], self.guides.fingerprint(self.ctx, ('SEAM', 'LOOP', 'FLOW')))
        self.assertEqual(report['islands'], layout.islands)
        self.assertEqual((report['flipped'], report['overlap_ratio'], bool(report['ok'])), (0, 0, True))

    def test_only_the_map_and_the_seams_change(self):
        """ARCHITECTURE 9.2 and 9.3: shape and transform of the low-res stay, so Regenerate does not ask afterwards."""
        low = self.add_low(cube_quads())
        fingerprint = addon_module('core.mesh_bridge').fingerprint
        shape = fingerprint(self.ctx, low, evaluated=False)
        place, name = low.matrix_world.copy(), low.data.name
        self.unwrap(low)
        self.assertEqual(fingerprint(self.ctx, low, evaluated=False), shape)
        self.assertEqual((low.matrix_world, low.data.name), (place, name))

    def test_unwrap_twice(self):
        """ARCHITECTURE 9.3: a second run replaces our map and leaves nothing behind."""
        low = self.add_low(cube_quads())
        self.unwrap(low)
        kinds = ('objects', 'meshes', 'materials', 'images', 'node_groups', 'texts')
        before = {kind: len(getattr(bpy.data, kind)) for kind in kinds}
        self.assert_clean(self.unwrap(low))
        self.assertEqual([layer.name for layer in low.data.uv_layers], [OURS])
        self.assertEqual({kind: len(getattr(bpy.data, kind)) for kind in kinds}, before)

    def test_seam_angle(self):
        """ARCHITECTURE 5.1: `seam_angle` is the cone angle of the automatic seams: a narrow cone cuts more islands."""
        low = self.add_low(sphere_quads())
        self.settings.uv.seam_angle = math.radians(30)
        narrow = self.unwrap(low)
        self.settings.uv.seam_angle = math.radians(80)
        wide = self.unwrap(low)
        self.assertGreater(narrow.islands, wide.islands)
        self.assert_clean(narrow)

    def test_largest_seam_angle(self):
        """ARCHITECTURE 9.3 step 9: when the seams do not suffice, the fallbacks still give a map without overlaps."""
        low = self.add_low(sphere_quads(12))
        self.settings.uv.seam_angle = self.settings.uv.bl_rna.properties['seam_angle'].hard_max
        self.assert_clean(self.unwrap(low))

    def test_margin(self):
        """ARCHITECTURE 5.1 and 9.3 step 8: `margin_px` is the gap between islands in pixels at 2048."""
        low = self.add_low(cube_quads(8))
        for pixels in (8, 32):
            with self.subTest(pixels):
                self.settings.uv.margin_px = pixels
                layout = self.unwrap(low)
                self.assertGreater(layout.islands, 1)
                self.assertGreaterEqual(layout.gap() * 2048, pixels - 1)     # one pixel for the packer's search


class Seams(UvSpec):
    def test_seam_stroke(self):
        """PLAN 1 and 3: seam strokes cut seams. A5 Verify: within one edge. 9.3: a closed stroke gives a closed seam."""
        low = self.add_low(capsule_quads())
        stroke, = self.guides.strokes = assets.capsule_strokes('SEAM')
        layout = self.unwrap(low)
        self.assert_cut_along(layout, stroke)
        z = layout.centre[:, 2]
        self.assert_separated(layout, z > .49 + 1.5 * layout.mean_edge, z < .25 - 1.5 * layout.mean_edge)
        self.assert_clean(layout)

    def test_loop_stroke(self):
        """PLAN 1 and 3: exact-loop strokes cut seams as well."""
        low = self.add_low(capsule_quads())
        stroke, = self.guides.strokes = assets.capsule_strokes('LOOP')
        layout = self.unwrap(low)
        self.assert_cut_along(layout, stroke)
        z = layout.centre[:, 2]
        self.assert_separated(layout, z > .49 + 1.5 * layout.mean_edge, z < .25 - 1.5 * layout.mean_edge)
        self.assert_clean(layout)

    def test_switches(self):
        """ARCHITECTURE 5.1 and 11: `use_seam_strokes` and `use_loop_seams` each decide about their own kind."""
        low = self.add_low(capsule_quads())
        seam = ring_stroke('SEAM', circle(.5, .7), number=1)
        loop = ring_stroke('LOOP', circle(.5, -.7), number=2)
        self.guides.strokes = [seam, loop]
        for use_seam, use_loop in ((True, False), (False, True), (False, False)):
            with self.subTest(use_seam_strokes=use_seam, use_loop_seams=use_loop):
                self.settings.uv.use_seam_strokes, self.settings.uv.use_loop_seams = use_seam, use_loop
                layout = self.unwrap(low)
                for stroke, used in ((seam, use_seam), (loop, use_loop)):
                    if used:
                        self.assert_cut_along(layout, stroke)
                    else:
                        self.assertLess(self.share_cut(layout, stroke), .5, f'{stroke.kind} was switched off')

    def test_flow_and_density_do_not_cut(self):
        """PLAN 3, ARCHITECTURE 11: flow strokes only orient islands, density is not used for UVs."""
        low = self.add_low(capsule_quads())
        for kind in ('FLOW', 'DENSITY'):
            with self.subTest(kind):
                stroke = ring_stroke(kind, circle(.5, .3))
                self.guides.strokes = [stroke]
                self.assertLess(self.share_cut(self.unwrap(low), stroke), .5)

    def test_open_stroke(self):
        """ARCHITECTURE 9.3 step 2: an open stroke becomes a seam from end to end."""
        low = self.add_low(sphere_quads())
        t = np.radians(np.linspace(-60, 60, 80))
        stroke = ring_stroke('SEAM', np.stack([np.cos(t) * .8, np.cos(t) * .6, np.sin(t)], 1), closed=False)
        self.guides.strokes = [stroke]
        layout = self.unwrap(low)
        self.assert_cut_along(layout, stroke)
        self.assert_clean(layout)

    def test_closed_stroke_with_few_points(self):
        """ARCHITECTURE 9.3 step 2: the path of a closed stroke is closed, also between its last and first point, which
        contract section 5 does not repeat. 24 points is the least that extract gives (8.4 step 4)."""
        low = self.add_low(capsule_quads())
        for start in (0, 7, 15):                     # so that an automatic seam cannot hide the gap every time
            with self.subTest(start=start):
                self.guides.strokes = [ring_stroke('SEAM', np.roll(circle(.5, .5, 24), start, axis=0))]
                layout = self.unwrap(low)
                z = layout.centre[:, 2]
                self.assert_separated(layout, z > .5 + 1.5 * layout.mean_edge, z < .5 - 1.5 * layout.mean_edge)

    def test_stroke_beside_the_surface(self):
        """ARCHITECTURE 9.3 step 2: the search widens to 6 edges, so a stroke 3 edges off the low-res still cuts."""
        low = self.add_low(sphere_quads())
        on_surface = ring_stroke('SEAM', circle(1, 0))
        self.guides.strokes = [ring_stroke('SEAM', circle(1 + 3 * math.pi / 2 / 16, 0))]
        layout = self.unwrap(low)
        self.assert_cut_along(layout, on_surface)

    def test_strokes_that_hit_nothing(self):
        """ARCHITECTURE 1, rule 8: a stroke far away and one that is a speck do not stop the unwrap."""
        low = self.add_low(sphere_quads(12))
        speck = np.array([(1, 0, 0), (1, 1e-5, 0)])
        self.guides.strokes = [ring_stroke('SEAM', circle(1, 0) + (500, 0, 0), number=1),
                               ring_stroke('SEAM', speck, number=2, closed=False),
                               ring_stroke('FLOW', speck + (0, 0, 300), number=3, closed=False)]
        self.assert_clean(self.unwrap(low))

    def test_small_ring_is_not_merged(self):
        """ARCHITECTURE 9.3 step 4: charts under 24 faces are merged, but never across a forced seam."""
        low = self.add_low(sphere_quads())
        edge = 2 * math.pi / 64
        self.guides.strokes = [ring_stroke('SEAM', circle(math.sin(2.5 * edge), math.cos(2.5 * edge), 60))]
        layout = self.unwrap(low)
        polar = np.arccos(np.clip(layout.centre[:, 2] / np.linalg.norm(layout.centre, axis=1), -1, 1)) / edge
        self.assertLess((polar < 2.5).sum(), 24)
        self.assert_separated(layout, polar < 1.2, polar > 4)

    def test_ring_inside_a_flat_side(self):
        """ARCHITECTURE 9.3 step 4: a chart with a hole has several borders and is cut, so each island is a disc."""
        low = self.add_low(cube_quads())
        stroke = ring_stroke('SEAM', circle(.5, 1))
        self.guides.strokes = [stroke]
        layout = self.unwrap(low)
        self.assert_cut_along(layout, stroke)
        self.assertEqual(set(layout.euler().tolist()), {1})
        self.assert_clean(layout)

    def test_strokes_are_fetched_fine_enough(self):
        """ARCHITECTURE 9.3 step 2: extract gets `spacing` = half the mean edge of the low-res."""
        low = self.add_low(sphere_quads())
        self.guides.strokes = assets.sphere_strokes('SEAM')
        layout = self.unwrap(low)
        self.assertTrue(self.guides.spacings, 'guides_api.extract was not called')
        for spacing in self.guides.spacings:
            self.assertAlmostEqual(spacing / layout.mean_edge, .5, delta=.03)

    def test_hand_marked_seams(self):
        """ARCHITECTURE 9.3 step 3, A5 Verify: seams marked by hand are forced, and survive every unwrap."""
        low = self.add_low(sphere_quads())
        co = read(low.data.vertices, 'co', 3, np.float32)
        ends = read(low.data.edges, 'vertices', 2, np.int32)
        mine = (np.abs(co[ends][:, :, 2]) < 1e-5).all(1)             # the equator
        self.assertEqual(mine.sum(), 64)
        low.data.edges.foreach_set('use_seam', mine)
        self.guides.strokes = [ring_stroke('SEAM', circle(math.cos(.6), math.sin(.6)))]
        for run in range(2):
            layout = self.unwrap(low)
            self.assertTrue(layout.seam[mine].all(), 'a hand-marked seam is gone')
            self.assert_separated(layout, layout.centre[:, 2] > 0, layout.centre[:, 2] < 0)
            self.assert_clean(layout)
            self.assertTrue(self.api.has_user_work(low))

    def test_hand_marked_seam_below_a_stroke(self):
        """ARCHITECTURE 9.3 step 3: a hand-marked seam is still the user's when a stroke ran along it for a while."""
        low = self.add_low(sphere_quads())
        co = read(low.data.vertices, 'co', 3, np.float32)
        mine = (np.abs(co[read(low.data.edges, 'vertices', 2, np.int32)][:, :, 2]) < 1e-5).all(1)
        low.data.edges.foreach_set('use_seam', mine)
        self.guides.strokes = [ring_stroke('SEAM', circle(1, 0))]
        self.unwrap(low)
        self.guides.strokes = []
        self.assertTrue(self.unwrap(low).seam[mine].all(), 'a hand-marked seam is gone')

    def test_old_seams_are_removed(self):
        """ARCHITECTURE 9.3 step 3: seams of an earlier run carry `retopro_auto_seam` and go before the next run."""
        low = self.add_low(capsule_quads())
        old, new = ring_stroke('SEAM', circle(.5, .8)), ring_stroke('SEAM', circle(.5, -.8))
        self.guides.strokes = [old]
        self.assert_cut_along(self.unwrap(low), old)
        marks = low.data.attributes.get(AUTO_SEAM)
        self.assertIsNotNone(marks, f'no edge attribute {AUTO_SEAM}')
        self.assertEqual(marks.domain, 'EDGE')
        self.guides.strokes = [new]
        layout = self.unwrap(low)
        self.assert_cut_along(layout, new)
        self.assertLess(self.share_cut(layout, old), .5, 'the seam of the removed stroke is still there')


class Orientation(UvSpec):
    def test_helix(self):
        """A5 Verify: a flow stroke makes its island vertical within 10 degrees. 9.3 step 7: world +Z points up."""
        low = self.add_low(capsule_quads())
        self.guides.strokes = assets.capsule_strokes('FLOW')
        layout = self.unwrap(low)
        errors = layout.flow_errors(self.guides.strokes)
        self.assertTrue(errors)
        for island, error in errors.items():
            with self.subTest(island=island):
                self.assertLessEqual(error, 10.0)
                self.assertGreater(layout.up(island), 0.0, 'the island stands on its head')
        self.assert_clean(layout)

    def test_drawing_direction_does_not_matter(self):
        """ARCHITECTURE 9.3 step 7: the stroke is an axis; +Z is up whether it was drawn upwards or downwards."""
        low = self.add_low(capsule_quads())
        line = np.stack([np.full(60, .5), np.zeros(60), np.linspace(-1.3, 1.3, 60)], 1)
        for points in (line, line[::-1]):
            self.guides.strokes = [ring_stroke('FLOW', points, closed=False)]
            layout = self.unwrap(low)
            errors = layout.flow_errors(self.guides.strokes)
            self.assertTrue(errors)
            for island, error in errors.items():
                self.assertLessEqual(error, 10.0)
                self.assertGreater(layout.up(island), .9)

    def test_switched_off(self):
        """ARCHITECTURE 5.1: without `orient_to_flow` the 45 degree helix has no influence on its islands."""
        low = self.add_low(capsule_quads())
        self.guides.strokes = assets.capsule_strokes('FLOW')
        self.settings.uv.orient_to_flow = False
        errors = self.unwrap(low).flow_errors(self.guides.strokes)
        self.assertGreater(max(errors.values()), 10.0, 'all islands follow the stroke although it was switched off')

    def test_other_islands_stay_straight(self):
        """ARCHITECTURE 9.3 steps 7 and 8: islands without a flow stroke stand in their smallest bounding rectangle, and
        packing does not turn anything when one island was oriented."""
        low = self.add_low(cube_quads())
        self.guides.strokes = assets.cube_strokes('FLOW')
        layout = self.unwrap(low)
        errors = layout.flow_errors(self.guides.strokes)
        self.assertEqual(len(errors), 1, 'the diagonal lies on one side of the cube')
        self.assertLessEqual(max(errors.values()), 10.0)
        others = [i for i in range(layout.islands) if i not in errors]
        self.assertTrue(others)
        for island in others:
            self.assertLess(layout.box_excess(island), 1.05, f'island {island} is tilted')

    def test_everything_an_artist_draws(self):
        """PLAN 3, screen 4, with all four kinds of strokes of assets.sculpt_strokes on the head."""
        low = self.make_low(assets.to_object('Blob', *assets.blob()), 3000, uv=False)
        self.guides.strokes = assets.sculpt_strokes()
        layout = self.unwrap(low)
        self.assert_clean(layout)
        for stroke in self.guides.strokes:
            if stroke.kind in ('LOOP', 'SEAM'):
                with self.subTest(kind=stroke.kind, id=stroke.id):
                    self.assert_cut_along(layout, stroke)
        errors = layout.flow_errors([s for s in self.guides.strokes if s.kind == 'FLOW'])
        self.assertTrue(errors)
        self.assertLessEqual(max(errors.values()), 10.0)


class UserMaps(UvSpec):
    def test_auto_unwrap_keeps_user_maps(self):
        """PLAN 1: existing user UVs are respected. 9.3 step 1: never change or delete the user's maps."""
        low = self.flat_low(8)
        low.data.uv_layers.new(name='Second')
        before = {name: uv_bytes(low, name) for name in ('Good', 'Second')}
        self.unwrap(low)
        self.assertEqual({layer.name for layer in low.data.uv_layers}, {'Good', 'Second', OURS})
        self.assertEqual({name: uv_bytes(low, name) for name in before}, before)
        self.assertEqual(self.api.uv_layer(self.ctx), OURS)

    def test_eight_user_maps(self):
        """ARCHITECTURE 9.3 step 1: with 8 maps and none of ours the unwrap refuses and changes nothing."""
        low = self.flat_low()
        while len(low.data.uv_layers) < 8:
            low.data.uv_layers.new(name=f'Mine {len(low.data.uv_layers)}')
        with self.assert_source_untouched(low):
            self.refused('uv_unwrap')
        self.assertEqual(low.retopro.uv_origin, 'NONE')

    def test_eight_maps_with_ours(self):
        """ARCHITECTURE 9.3 step 1: 8 maps are fine when one of them is ours."""
        low = self.flat_low()
        self.unwrap(low)
        while len(low.data.uv_layers) < 8:
            low.data.uv_layers.new(name=f'Mine {len(low.data.uv_layers)}')
        self.assert_clean(self.unwrap(low))
        self.assertEqual(len(low.data.uv_layers), 8)

    def test_auto_then_own_map(self):
        """A5 Verify: auto unwrap, add a user map, Use My UVs: uv_layer() returns the user map. And back again."""
        low = self.flat_low()
        low.data.uv_layers.remove(low.data.uv_layers['Good'])
        self.unwrap(low)
        set_uv(low, 'Mine', corners(low)[:, :2] * .5 + .2)
        low.data.uv_layers.active = low.data.uv_layers['Mine']
        mine = uv_bytes(low, 'Mine')
        self.use_existing()
        self.assertEqual(self.api.uv_layer(self.ctx), 'Mine')
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), ('Mine', 'USER'))
        self.assertTrue(self.report(low)['ok'])
        self.unwrap(low)
        self.assertEqual((self.api.uv_layer(self.ctx), low.retopro.uv_origin), (OURS, 'AUTO'))
        self.assertEqual(uv_bytes(low, 'Mine'), mine)

    def test_which_map_is_taken(self):
        """ARCHITECTURE 9.3: the selected map; if that is our automatic one, the user map active for rendering, or else
        the first user map."""
        low = self.flat_low()
        self.unwrap(low)
        low.data.uv_layers.new(name='B')
        low.data.uv_layers.new(name='C')
        layers = low.data.uv_layers
        for selected, render, expected in (('B', 'C', 'B'), (OURS, 'C', 'C'), (OURS, OURS, 'Good')):
            with self.subTest(selected=selected, render=render):
                low.retopro.uv_layer, low.retopro.uv_origin = OURS, 'AUTO'
                layers.active = layers[selected]
                layers[render].active_render = True
                self.use_existing()
                self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), (expected, 'USER'))

    def test_no_user_map(self):
        """ARCHITECTURE 9.3: without a user map the documented message, both with no map and with only ours."""
        low = self.add_low(cube_quads(8))
        self.assertIn(NO_USER_MAP, self.refused('uv_use_existing'))
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), ('', 'NONE'))
        self.unwrap(low)
        self.assertIn(NO_USER_MAP, self.refused('uv_use_existing'))
        self.assertEqual((low.retopro.uv_layer, low.retopro.uv_origin), (OURS, 'AUTO'))

    def test_mirrored_map_is_allowed(self):
        """ARCHITECTURE 9.3: overlaps and flips of a user map are shown as warnings and do not block."""
        low = self.flat_low()
        co = corners(low)
        set_uv(low, 'Good', np.stack([np.abs(co[:, 0] - .5), co[:, 1]], 1) * .8 + .1)        # one half on the other
        user = uv_bytes(low, 'Good')
        self.use_existing()
        self.assertEqual(self.step.blocker(self.ctx), '')
        report = self.report(low)
        self.assertGreater(report['flipped'], 0)
        self.assertGreater(report['overlap_ratio'], 0)
        self.assertFalse(report['ok'])
        self.assertEqual(uv_bytes(low, 'Good'), user)
        for mode in ('AUTO', 'EXISTING'):
            self.settings.uv.mode = mode
            text = self.drawn()[1]
            self.assertIn('overlap', text)
            # AMBIGUOUS: the wording is not given; 9.3 itself uses both words for the same thing.
            self.assertRegex(text, 'flip|mirror')


class Checkered(UvSpec):
    def slots(self, obj) -> list:
        return [(s.link, s.material and s.material.name) for s in obj.material_slots]

    def shown(self, low) -> set:
        """Names of the materials that the faces of the low-res show."""
        used = np.unique(read(low.data.polygons, 'material_index', 1, np.int32)).tolist()
        slots = low.material_slots
        return {slots[min(i, len(slots) - 1)].material.name if len(slots) and slots[min(i, len(slots) - 1)].material
                else '' for i in used}

    def dressed_low(self):
        """A low-res with a red and an empty slot, a slot linked to the object, and faces that use all three."""
        low = self.flat_low(6)
        for name in ('Red', None):
            low.data.materials.append(bpy.data.materials.new(name) if name else None)
        low.data.materials.append(bpy.data.materials.new('In the mesh'))
        low.material_slots[2].link = 'OBJECT'
        low.material_slots[2].material = bpy.data.materials.new('In the object')
        low.data.polygons.foreach_set('material_index', np.arange(36, dtype=np.int32) % 3)
        return low

    def test_on_and_off(self):
        """PLAN 3: checker preview. A5 Verify: it leaves the material slots as they were."""
        low = self.dressed_low()
        with self.assert_source_untouched(low):
            self.settings.uv.show_checker = True
            self.assertEqual(self.shown(low), {CHECKER})
            self.settings.uv.show_checker = False
        self.assertEqual(self.slots(low), [('DATA', 'Red'), ('DATA', None), ('OBJECT', 'In the object')])
        low.material_slots[2].link = 'DATA'
        self.assertEqual(low.material_slots[2].material.name, 'In the mesh', 'the material below the object slot')

    def test_low_without_slots(self):
        """ARCHITECTURE 9.3: a fresh result has no slot, and has none afterwards."""
        low = self.flat_low()
        self.settings.uv.show_checker = True
        self.assertEqual(self.shown(low), {CHECKER})
        self.settings.uv.show_checker = False
        self.assertEqual(self.slots(low), [])

    def test_leaving_the_step(self):
        """ARCHITECTURE 7.2: `leave` switches the checker off and restores the slots and the shading."""
        low = self.dressed_low()
        spaces = [a.spaces.active for s in bpy.data.screens for a in s.areas if a.type == 'VIEW_3D']
        shading = [harness.dump(space.shading, depth=0) for space in spaces]
        slots = self.slots(low)
        self.step.enter(self.ctx)
        self.settings.uv.show_checker = True
        self.assertEqual(self.shown(low), {CHECKER})
        self.step.leave(self.ctx)
        self.assertFalse(self.settings.uv.show_checker)
        self.assertEqual(self.slots(low), slots)
        self.assertEqual([harness.dump(space.shading, depth=0) for space in spaces], shading)

    def test_unwrap_while_the_checker_is_on(self):
        """ARCHITECTURE 9.3: the stored slots are still the user's after an unwrap in between."""
        low = self.dressed_low()
        slots = self.slots(low)
        self.settings.uv.show_checker = True
        self.unwrap(low)
        self.assertEqual(self.shown(low), {CHECKER})
        self.settings.uv.show_checker = False
        self.assertEqual(self.slots(low), slots)

    def test_one_checker_for_all(self):
        """ARCHITECTURE 4: checker image and material are found by name, so there is one of each."""
        self.flat_low()
        for _ in range(5):
            self.settings.uv.show_checker = True
            self.settings.uv.show_checker = False
        self.settings.uv.show_checker = True
        self.assertEqual([m.name for m in bpy.data.materials if m.name.startswith(CHECKER)], [CHECKER])
        self.assertEqual([i.name for i in bpy.data.images if i.name.startswith(CHECKER)], [CHECKER])

    def test_without_a_low(self):
        """ARCHITECTURE 1, rule 8: switching the checker without a low-res is no error."""
        with everything_printed() as printed:
            self.settings.uv.show_checker = True
            self.settings.uv.show_checker = False
            self.step.leave(self.ctx)
        self.assertNotIn('Traceback', printed.text)

    def test_low_deleted_while_the_checker_is_on(self):
        """ARCHITECTURE 5.3: leaving the step after the low-res was deleted is no error."""
        low = self.dressed_low()
        self.settings.uv.show_checker = True
        self.assertEqual(self.shown(low), {CHECKER})
        self.delete_like_user(low)
        with everything_printed() as printed:
            self.step.leave(self.ctx)
        self.assertNotIn('Traceback', printed.text)
        self.assertFalse(self.settings.uv.show_checker)

    def test_saved_with_the_checker_on(self):
        """ARCHITECTURE 9.3: the slots come back also when the file was saved and opened again in between."""
        # AMBIGUOUS: 9.3 does not say where the slots are stored. `show_checker` is saved, session data is not, and a
        # material without users is dropped on saving, so a list of names in Python would lose the user's materials.
        low = self.dressed_low()
        name, slots = low.name, self.slots(low)
        self.settings.uv.show_checker = True
        self.assertEqual(self.shown(low), {CHECKER})
        path = self.tmp('checker.blend')
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.step.leave(self.ctx)
        self.assertEqual(self.slots(bpy.data.objects[name]), slots)


class Screen(UvSpec):
    def test_blocker_and_next(self):
        """PLAN 3: Next unlocks once the low-res has UVs. ARCHITECTURE 7.2: the text until then."""
        low = self.add_low(cube_quads(8))
        self.assertEqual(self.step.blocker(self.ctx), LOCKED)
        self.assertFalse(bpy.ops.retopro.step_next.poll())
        self.unwrap(low)
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertEqual(bpy.ops.retopro.step_next(), {'FINISHED'})
        self.assertEqual(self.settings.wizard.step, 'BAKE')

    def test_hand_made_uvs_unlock_next(self):
        """PLAN 1 and ARCHITECTURE 9.3: UVs that the user made by hand unlock Next without a further click."""
        self.flat_low()
        self.assertEqual(self.step.blocker(self.ctx), '')
        self.assertTrue(bpy.ops.retopro.step_next.poll())

    def test_enter(self):
        """ARCHITECTURE 7.2 and 6.1: only the low-res is visible, in style PLAIN."""
        low = self.flat_low()
        source = self.settings.source.object
        guides = addon_module('guides.api').ensure(self.ctx)
        low.display_type, low.show_in_front, low.show_wire = 'WIRE', True, True
        low.hide_set(True)
        self.step.enter(self.ctx)
        self.assertEqual([o.hide_get() for o in (low, source, guides)], [False, True, True])
        self.assertEqual((low.display_type, low.show_in_front, low.show_wire), ('TEXTURED', False, False))

    def test_controls(self):
        """PLAN 3, screen 4 and ARCHITECTURE 7.2: Auto Unwrap or Use My UVs, the three switches, Checker."""
        self.flat_low()
        items, _ = self.drawn()
        shown = {i.what for i in items if i.enabled}
        self.assertLessEqual({'mode', 'retopro.uv_unwrap', 'use_seam_strokes', 'use_loop_seams', 'orient_to_flow',
                              'show_checker'}, shown)
        self.settings.uv.mode = 'EXISTING'
        shown = {i.what for i in self.drawn()[0] if i.enabled}
        self.assertLessEqual({'mode', 'retopro.uv_use_existing', 'show_checker'}, shown)

    def test_results(self):
        """ARCHITECTURE 7.2 and 9.3: islands, stretch and the name of the map that will be baked."""
        low = self.add_low(cube_quads(8))
        self.unwrap(low)
        islands = self.report(low)['islands']
        for mode in ('AUTO', 'EXISTING'):
            with self.subTest(mode):
                self.settings.uv.mode = mode
                text = self.drawn()[1]
                self.assertIn(OURS.lower(), text)
                self.assertIn('island', text)
                self.assertRegex(text, rf'\b{islands}\b')
                self.assertIn('stretch', text)

    def test_name_of_an_unrecorded_map(self):
        """ARCHITECTURE 9.3: the step always shows the name of the map that will be baked."""
        self.flat_low().data.uv_layers['Good'].name = 'HandMade'
        for mode in ('AUTO', 'EXISTING'):
            self.settings.uv.mode = mode
            self.assertIn('handmade', self.drawn()[1])

    def test_draw_in_every_state(self):
        """ARCHITECTURE 7.1 and 1, rule 8: the screen draws without a source, a low-res or UVs, and with a damaged report."""
        self.drawn()
        low = self.add_low(cube_quads(4))
        self.drawn()
        self.assertEqual(self.step.stale(self.ctx), '')
        low.data.uv_layers.new(name='Mine')
        low.retopro.uv_json = '{"islands": '
        self.assertIn('mine', self.drawn()[1])
        self.delete_like_user(low)
        self.drawn()
        self.delete_like_user(self.settings.source.object)
        self.drawn()

    def test_draw_and_blocker_are_light(self):
        """ARCHITECTURE 7.1: no fingerprints, no strokes, no writes in draw and blocker; blocker stays under 2 ms."""
        low = self.add_low(sphere_quads(40))
        set_uv(low, 'Mine', np.random.default_rng(1).random((len(low.data.loops), 2)))
        heavy = AssertionError('draw and blocker may not read whole meshes or strokes')
        with self.assert_source_untouched(low), \
                mock.patch.object(addon_module('core.mesh_bridge'), 'fingerprint', side_effect=heavy), \
                mock.patch.object(addon_module('guides.api'), 'fingerprint', side_effect=heavy), \
                mock.patch.object(addon_module('guides.api'), 'extract', side_effect=heavy), \
                mock.patch.object(self.api, 'validate', side_effect=heavy):
            self.assertIn('mine', self.drawn()[1])
            times = []
            for _ in range(20):
                begin = time.perf_counter()
                self.assertEqual(self.step.blocker(self.ctx), '')
                times.append(time.perf_counter() - begin)
        self.assertLess(sorted(times)[10], .002)


class Staleness(UvSpec):
    def test_changed_seams(self):
        """ARCHITECTURE 6.8 and A5 Verify: a changed seam stroke gives the notice, a new unwrap clears it."""
        low = self.add_low(capsule_quads())
        self.guides.strokes = [ring_stroke('SEAM', circle(.5, .4))]
        self.unwrap(low)
        self.assertEqual(self.step.stale(self.ctx), '')
        self.guides.strokes = [ring_stroke('SEAM', circle(.5, -.4))]
        self.assertEqual(self.step.stale(self.ctx), STALE)
        self.steps.refresh_stale(self.ctx)
        self.assertEqual(self.runtime.stale.get('UV'), STALE)
        self.unwrap(low)
        self.assertNotIn('UV', self.runtime.stale, 'the unwrap has to call refresh_stale')
        self.assertEqual(self.step.stale(self.ctx), '')

    def test_which_strokes_count(self):
        """ARCHITECTURE 9.3: the key covers SEAM, LOOP and FLOW. Density has nothing to do with UVs."""
        low = self.add_low(capsule_quads())
        self.unwrap(low)
        for kind, expected in (('SEAM', STALE), ('LOOP', STALE), ('FLOW', STALE), ('DENSITY', '')):
            with self.subTest(kind):
                self.guides.strokes = [ring_stroke(kind, circle(.5, .4))]
                self.assertEqual(self.step.stale(self.ctx), expected)

    def test_only_for_automatic_maps(self):
        """ARCHITECTURE 6.8: the notice is only for `uv_origin` AUTO, and '' when there is no result."""
        low = self.flat_low()
        self.guides.strokes = [ring_stroke('SEAM', circle(.5, .4))]
        self.assertEqual(self.step.stale(self.ctx), '')
        self.unwrap(low)
        low.data.uv_layers.active = low.data.uv_layers['Good']
        self.use_existing()
        self.guides.strokes = []
        self.assertEqual(self.step.stale(self.ctx), '')

    def test_later_steps(self):
        """ARCHITECTURE 6.8 and 9.5: new UVs set `furthest` back to UV and empty the bake manifest."""
        low = self.make_low(assets.to_object('Ball', *assets.sphere(3)), 600)
        self.make_bake(low)
        self.assertIsNotNone(addon_module('bake.api').last_bake(self.ctx))
        self.settings.wizard.step, self.settings.wizard.furthest = 'UV', 5
        self.unwrap(low)
        self.assertEqual(self.settings.wizard.furthest, 3)
        self.assertIsNone(addon_module('bake.api').last_bake(self.ctx))
        self.assertEqual(low.retopro.bake_json, '')

    def test_later_steps_after_another_map(self):
        """ARCHITECTURE 6.8: `invalidate_after` is called after new UVs."""
        # AMBIGUOUS: 6.8 does not say whether choosing another map with Use My UVs counts as new UVs. The finished bake
        # belongs to the other map, so the bake step has to be reached again. The manifest is left open here.
        low = self.flat_low()
        self.unwrap(low)
        low.data.uv_layers.active = low.data.uv_layers['Good']
        self.settings.wizard.furthest = 5
        self.use_existing()
        self.assertEqual(self.settings.wizard.furthest, 3)


class StandingRules(UvSpec):
    def test_source_and_preferences(self):
        """PLAN 6: the original mesh and the preferences are never modified, by any action of this step."""
        low = self.flat_low()
        source = self.settings.source.object
        source.data.materials.append(bpy.data.materials.new('Skin'))
        source.data.uv_layers.new(name='Source UV')
        low.data.materials.append(source.data.materials[0])                  # shared with the source
        source.select_set(True)
        self.ctx.view_layer.objects.active = source
        with self.assert_source_untouched(source), self.assert_preferences_untouched():
            self.step.enter(self.ctx)
            self.unwrap(low)
            self.settings.uv.show_checker = True
            low.data.uv_layers.active = low.data.uv_layers['Good']
            self.use_existing()
            self.drawn()
            self.step.leave(self.ctx)

    def test_state_is_restored(self):
        """ARCHITECTURE 9.3, requirements: mode, selection, active object and tool settings; Edit Mode only on the low."""
        low = self.add_low(cube_quads(8))
        other = assets.to_object('Other', *assets.cube(4))
        other.data.uv_layers.new(name='Other UV')
        source = self.settings.source.object
        for obj, state in ((low, False), (source, True), (other, True)):
            obj.select_set(state)
        self.ctx.view_layer.objects.active = other
        tools = self.ctx.scene.tool_settings
        tools.mesh_select_mode = (False, False, True)
        before = harness.dump(tools, depth=2)
        with self.assert_source_untouched(other):
            self.unwrap(low)
        self.assertEqual(self.ctx.mode, 'OBJECT')
        self.assertEqual({o.name for o in self.ctx.selected_objects}, {source.name, other.name})
        self.assertEqual(self.ctx.view_layer.objects.active, other)
        self.assertEqual(harness.dump(tools, depth=2), before)

    def test_state_is_restored_after_a_failure(self):
        """ARCHITECTURE 1, rule 8 and 9.3: an expected failure shows its text and leaves everything as it was."""
        low = self.flat_low()
        other = assets.to_object('Other', *assets.cube(2))
        other.select_set(True)
        self.ctx.view_layer.objects.active = other
        self.guides.strokes = [ring_stroke('SEAM', circle(.3, 0))]
        self.guides.fail = addon_module('core.job').JobError('The guide strokes cannot be read')
        text = self.refused('uv_unwrap')
        self.assertIn('The guide strokes cannot be read', text)
        self.assertEqual(self.ctx.mode, 'OBJECT')
        self.assertEqual((self.ctx.view_layer.objects.active, list(self.ctx.selected_objects)), (other, [other]))
        self.assertEqual(self.api.uv_layer(self.ctx), 'Good')
        self.assertEqual(low.retopro.uv_origin, 'NONE')

    def test_nothing_to_work_on(self):
        """ARCHITECTURE 1, rule 8 and 5.3: no source, no low-res, or a deleted one is refused with a message."""
        for name in ('uv_unwrap', 'uv_use_existing'):
            with self.subTest(name, state='no source'):
                self.refused(name)
        low = self.flat_low()
        self.delete_like_user(low)
        for name in ('uv_unwrap', 'uv_use_existing'):
            with self.subTest(name, state='deleted low-res'):
                self.refused(name)
        self.flat_low()
        self.delete_like_user(self.settings.source.object)
        for name in ('uv_unwrap', 'uv_use_existing'):
            with self.subTest(name, state='deleted source'):
                self.refused(name)

    def test_edit_mode(self):
        """ARCHITECTURE 9.3, requirements: Object mode at entry. Elsewhere the unwrap refuses and stays there."""
        low = self.flat_low()
        self.ctx.view_layer.objects.active = low
        bpy.ops.object.mode_set(mode='EDIT')
        self.refused('uv_unwrap')
        self.assertEqual(self.ctx.mode, 'EDIT_MESH')
        bpy.ops.object.mode_set(mode='OBJECT')
        self.assertEqual([layer.name for layer in low.data.uv_layers], ['Good'])

    def test_backup_copy(self):
        """ARCHITECTURE 4: a duplicate of the low-res is not linked, belongs to the user and is never written to."""
        low = self.flat_low()
        backup = low.copy()
        backup.data = low.data.copy()
        self.ctx.scene.collection.objects.link(backup)
        self.ctx.view_layer.update()
        with self.assert_source_untouched(backup):
            self.unwrap(low)
            self.settings.uv.show_checker = True
            self.use_existing()
        self.assertEqual((backup.retopro.uv_layer, backup.retopro.uv_origin), ('', 'NONE'))


