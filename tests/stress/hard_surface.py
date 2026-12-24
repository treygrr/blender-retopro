# SPDX-License-Identifier: GPL-3.0-or-later
"""Hard-surface scenes and metrics: does a quad mesh keep the sharp edges, flat panels and holes of a CAD-like part?

Run it in Blender's Python, always through the isolated launcher:

    tools/blender-isolated.sh --python tests/stress/hard_surface.py -- --engine PATH
        [--preset-args --sharp-angle 60 ...]   engine options that replace or extend the HARD_SURFACE preset
        [--json OUT]                           everything that was measured, per run and per feature
        [--scenes cube,gear] [--variants fine,sliver] [--quads 500,2000,8000]
        [--keep DIR]                           keep the input and output meshes (.rpmesh)
        [--check]                              compare with THRESHOLDS; exit code 1 when a run misses one
        [--timeout 300] [--memory-limit 16]    seconds and GB for one run; a run that passes one is stopped and fails
    tools/blender-isolated.sh --python tests/stress/hard_surface.py -- --selftest

The engine runs under the crash guard of run_corpus.py (its class `Engine`), so an engine that crashes here fails its
run and writes no crash report into the user's Library. Without a working guard nothing is started on macOS, unless
--allow-crash-reports is given.

From Python: `scene(name, variant)` builds a `Scene`, `arrays(name, variant)` gives only `(co, tris, feature_edges)`,
and `measure(scene, co, corners, offsets)` returns the metrics of an output mesh as a dict.

Scenes are solids about 2 units long. Their sharp feature curves are known by formula, never detected on a mesh.
Variants: `fine` is an even triangulation of about 50000 triangles. `sliver` is what a CAD exporter writes: no points
inside flat faces, straight edges cut only along X, curves cut into short chords, so most triangles are long needles.

All lengths in the metrics are divided by `e`, the median edge length of the output mesh, unless stated otherwise.
Coverage uses the tolerances of a guide loop in ENGINE_CONTRACT 7.3: 0.15 e and 20 degrees.
"""
from __future__ import annotations

import argparse
import functools
import json
import math
import os
import platform
import shlex
import shutil
import sys
import tempfile
from dataclasses import dataclass, field

import numpy as np
from mathutils import Vector, geometry, kdtree

sys.dont_write_bytecode = True
TESTS = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)

import assets  # noqa: E402 - needs the path above

exchange = assets.core_module('exchange')

PRESET = {'--adaptivity': '0.2', '--anisotropy': '0', '--sharp-angle': '60'}     # HARD_SURFACE, ARCHITECTURE 9.2
QUADS = (500, 2000, 8000)
VARIANTS = ('fine', 'sliver')
FINE_TRIANGLES = 50000

CAP = 2.0                       # distances are cut off here, so "no such edge at all" is a finite number
CHAIN_DEG = 30.0                # an output edge belongs to a chain along the feature up to this angle
COVER_DIST, COVER_DEG = 0.15, 20.0
NEAR = 1.0                      # "near a feature" for the angular deviation
INSIDE = 0.75                   # a face or vertex this far from the border of a panel is inside it
RING_DIST = 0.3                 # vertices this close to a hole's rim can be part of its ring


# -- scenes ----------------------------------------------------------------------------------------------------------

@dataclass
class Feature:
    """One true sharp curve. `points` is a dense polyline on it; a closed one does not repeat its first point."""
    name: str
    points: np.ndarray
    closed: bool
    dihedral: float             # degrees between the normals of the two sides, 0 = flat
    concave: bool


@dataclass
class Panel:
    """One flat face: plane, and border loops in plane coordinates with the material on their left."""
    name: str
    origin: np.ndarray
    axes: np.ndarray            # rows u, v, n; n points outward
    loops: list
    min_poles: int | None       # fewest irregular vertices a border-aligned quad mesh needs; None = not bounded


@dataclass
class Hole:
    """One cylindrical through hole."""
    name: str
    start: np.ndarray           # centre of one rim
    axis: np.ndarray            # unit vector to the other rim
    length: float
    radius: float


@dataclass
class Scene:
    name: str
    variant: str
    co: np.ndarray
    tris: np.ndarray
    features: list
    panels: list = field(default_factory=list)
    holes: list = field(default_factory=list)

    @property
    def area(self) -> float:
        return exchange.surface_area(self.co, self.tris)


def _cross2(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _segment_distance(points, a, b) -> np.ndarray:
    """Distance of every point to every segment: (points, segments). Any dimension."""
    d = b - a
    s = np.einsum('psk,sk->ps', points[:, None] - a, d) / np.maximum(np.einsum('sk,sk->s', d, d), 1e-30)
    return np.linalg.norm(points[:, None] - (a + np.clip(s, 0, 1)[..., None] * d), axis=2)


def _inside_and_distance(points, loops) -> tuple[np.ndarray, np.ndarray]:
    """Even-odd test and distance to the border for 2D points in a polygon with holes."""
    a = np.concatenate(loops)
    b = np.concatenate([np.roll(loop, -1, axis=0) for loop in loops])
    inside, distance = np.zeros(len(points), bool), np.zeros(len(points))
    for i in range(0, len(points), 2000):
        p = points[i:i + 2000]
        above = (a[:, 1] > p[:, None, 1]) != (b[:, 1] > p[:, None, 1])
        with np.errstate(divide='ignore', invalid='ignore'):
            x = a[:, 0] + (p[:, None, 1] - a[:, 1]) / (b[:, 1] - a[:, 1]) * (b[:, 0] - a[:, 0])
        inside[i:i + 2000] = (above & (p[:, None, 0] < x)).sum(1) % 2 == 1
        distance[i:i + 2000] = _segment_distance(p, a, b).min(1)
    return inside, distance


class _Builder:
    """Collects patches that share their border points, and welds them into one closed mesh."""

    def __init__(self, variant: str, area: float) -> None:
        self.fine = variant == 'fine'
        self.h = math.sqrt(area / (FINE_TRIANGLES * math.sqrt(3) / 4))
        self.co, self.tris, self.count = [], [], 0
        self.features, self.panels, self.holes = [], [], []

    # Border curves. Neighbouring patches call these with the same arguments (or reverse the result).

    def line(self, p, q) -> np.ndarray:
        """Points from p to q, both included."""
        p, q = np.asarray(p, float), np.asarray(q, float)
        length = np.linalg.norm(q - p)
        if self.fine:
            n = max(1, math.ceil(length / self.h - 1e-6))
        else:
            n = max(1, math.ceil(length / 0.05 - 1e-6)) if abs(q - p)[0] > 0.9 * length else 1
        return p + (q - p) * np.linspace(0, 1, n + 1)[:, None]

    def arc_steps(self, radius: float, angle: float) -> int:
        full = max(24, math.ceil(2 * math.pi * radius / self.h)) if self.fine else 96 if radius > 0.5 else 48
        return max(1, math.ceil(full * abs(angle) / (2 * math.pi) - 1e-6))

    def patch(self, loops3, loops2, lift, outward, interior=None) -> None:
        """Triangulate a 2D region with holes. `lift` maps plane points to 3D; border points use `loops3` as given."""
        border = np.concatenate(loops2)
        edges, at = [], 0
        for loop in loops2:
            n = len(loop)
            edges += [(at + i, at + (i + 1) % n) for i in range(n)]
            at += n
        if interior is None:
            interior = np.empty((0, 2))
            if self.fine:                              # an even triangular lattice, turned so that it favours no axis
                c, r = (border.min(0) + border.max(0)) / 2, np.linalg.norm(np.ptp(border, axis=0)) / 2 + self.h
                n = math.ceil(r / self.h) + 1
                i, j = np.meshgrid(np.arange(-2 * n, 2 * n + 1), np.arange(-2 * n, 2 * n + 1))
                x, y = self.h * (i + 0.5 * j).ravel(), self.h * math.sqrt(0.75) * j.ravel()
                interior = c + np.stack([x * math.cos(.3) - y * math.sin(.3), x * math.sin(.3) + y * math.cos(.3)], 1)
                interior = interior[(abs(interior - c) < np.ptp(border, axis=0) / 2).all(1)]
        if len(interior):
            inside, distance = _inside_and_distance(interior, loops2)
            interior = interior[inside & (distance > 0.6 * self.h)]
        flat = np.concatenate([border, interior])
        co = np.concatenate([np.concatenate(loops3), lift(interior)])
        verts, _, faces, ids, _, _ = geometry.delaunay_2d_cdt([Vector(p) for p in flat], edges, [], 0, 1e-7)
        index = np.array([i[0] for i in ids])
        if len(verts) != len(flat) or any(len(i) != 1 for i in ids):
            raise AssertionError('the triangulation merged or added points')
        tris = index[np.array(faces)]
        a, b, c = (flat[tris[:, k]] for k in range(3))
        double_area = _cross2(b - a, c - a)
        longest = np.max([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)], 0)
        keep = _inside_and_distance((a + b + c) / 3, loops2)[0] & (abs(double_area) > 1e-5 * longest)
        tris, double_area = tris[keep], double_area[keep]
        tris[double_area < 0] = tris[double_area < 0][:, ::-1]
        a, b, c = (co[tris[:, k]] for k in range(3))
        if (np.cross(b - a, c - a) * outward((a + b + c) / 3)).sum() < 0:
            tris = tris[:, ::-1]
        self.co.append(co)
        self.tris.append(tris + self.count)
        self.count += len(co)

    def planar(self, name: str, loops3, normal, panel: bool = True) -> None:
        """A flat face from its 3D border loops, material on the left seen from outside."""
        n = np.asarray(normal, float)
        n = n / np.linalg.norm(n)
        u = np.cross([0, 0, 1.0], n) if abs(n[2]) < 0.9 else np.cross([0, 1.0, 0], n)
        u /= np.linalg.norm(u)
        axes, origin = np.stack([u, np.cross(n, u), n]), loops3[0][0]
        loops2 = [(loop - origin) @ axes[:2].T for loop in loops3]
        self.patch(loops3, loops2, lambda p: origin + p @ axes[:2], lambda p: n)
        if panel:
            corners = 0
            for loop in loops2:
                d = np.roll(loop, -1, axis=0) - loop
                back = np.roll(d, 1, axis=0)
                turn = np.degrees(np.arctan2(_cross2(back, d), (back * d).sum(1)))
                corners += int(np.rint(turn[abs(turn) > 30] / 90).sum())
            self.panels.append(Panel(name, origin, axes, loops2, abs(4 * (2 - len(loops2)) - corners)))

    def feature(self, name: str, points, dihedral: float, concave: bool = False, closed: bool = False) -> None:
        self.features.append(Feature(name, np.asarray(points, float), closed, float(dihedral), concave))

    def extrude(self, loops, z0: float, z1: float) -> None:
        """A profile with holes, extruded along z. A loop is a list of pieces with the material on the left:
        ('line', p, q) or ('arc', centre, radius, start angle, end angle). Holes therefore run clockwise."""
        def at(xy, z):
            return np.column_stack([xy, np.full(len(xy), z)])

        def sampled(piece, dense=False):
            if piece[0] == 'line':
                return self.line((*piece[1], 0), (*piece[2], 0))[:, :2]
            _, c, r, t0, t1 = piece
            t = np.linspace(t0, t1, (720 if dense else self.arc_steps(r, t1 - t0)) + 1)
            if abs(abs(t1 - t0) - 2 * math.pi) < 1e-9:
                t[-1] = t0                             # the seam closes exactly
            return np.asarray(c) + r * np.stack([np.cos(t), np.sin(t)], 1)

        caps = []
        for li, loop in enumerate(loops):
            parts = [sampled(piece) for piece in loop]
            caps.append(np.concatenate([part[:-1] for part in parts]))
            rim = np.concatenate([sampled(piece, True)[:-1] for piece in loop])
            whole = len(loop) == 1
            for pi, (piece, xy) in enumerate(zip(loop, parts)):
                name = f'{"outer" if li == 0 else f"hole{li}"}.{pi}'
                bottom, top = at(xy, z0), at(xy, z1)
                up0, up1 = self.line(bottom[0], top[0]), self.line(bottom[-1], top[-1])
                loop3 = np.concatenate([bottom[:-1], up1[:-1], top[:0:-1], up0[:0:-1]])
                if piece[0] == 'line':
                    d = xy[-1] - xy[0]
                    self.planar(f'wall {name}', [loop3], (d[1], -d[0], 0))
                else:
                    _, c, r, t0, t1 = piece
                    s = r * abs(t1 - t0) * np.linspace(0, 1, len(xy))
                    side = np.sign(t1 - t0)
                    loop2 = np.concatenate([np.stack([s[:-1], 0 * s[:-1] + z0], 1), np.stack([0 * up1[:-1, 2] + s[-1], up1[:-1, 2]], 1),
                                            np.stack([s[:0:-1], 0 * s[:0:-1] + z1], 1), np.stack([0 * up0[:0:-1, 2], up0[:0:-1, 2]], 1)])

                    def lift(p, c=np.asarray(c), r=r, t0=t0, side=side):
                        t = t0 + side * p[:, 0] / r
                        return np.stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t), p[:, 1]], 1)

                    def outward(p, c=np.asarray(c), side=side):
                        return np.column_stack([side * (p[:, :2] - c), 0 * p[:, 2]])
                    self.patch([loop3], [loop2], lift, outward)
                if not whole:
                    for z, label in ((z0, 'bottom'), (z1, 'top')):
                        self.feature(f'{label} {name}', at(sampled(piece, True), z), 90)
                    following = parts[(pi + 1) % len(parts)]
                    a, b = xy[-1] - xy[-2], following[1] - following[0]
                    turn = math.degrees(math.atan2(_cross2(a, b), a @ b))
                    if abs(turn) > 1:
                        self.feature(f'side {name}', np.stack([bottom[-1], top[-1]]), abs(turn), turn < 0)
            if whole:
                for z, label in ((z0, 'bottom'), (z1, 'top')):
                    self.feature(f'{label} rim {li}', at(rim, z), 90, closed=True)
                if li:
                    self.holes.append(Hole(f'hole{li}', np.array([*loop[0][1], z0]), np.array([0, 0, 1.0]), z1 - z0,
                                           loop[0][2]))
        self.planar('top', [at(xy, z1) for xy in caps], (0, 0, 1))
        self.planar('bottom', [at(xy[::-1], z0) for xy in caps], (0, 0, -1))

    def finish(self, name: str) -> Scene:
        co, tris = np.concatenate(self.co), np.concatenate(self.tris)
        _, first, inverse = np.unique(np.floor(co / 1e-6 + 0.3137).astype(np.int64), axis=0, return_index=True,
                                      return_inverse=True)
        co, tris = co[first], inverse.ravel()[tris]
        edges = tris[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
        key = edges[:, 0] * len(co) + edges[:, 1]
        twin = edges[:, 1] * len(co) + edges[:, 0]
        if len(np.unique(key)) != len(key) or not np.array_equal(np.sort(key), np.sort(twin)):
            raise AssertionError(f'{name}: the generated mesh is not closed')
        return Scene(name, 'fine' if self.fine else 'sliver', co.astype(np.float32), tris.astype(np.int32),
                     self.features, self.panels, self.holes)


def _polygon(points) -> list:
    return [('line', p, q) for p, q in zip(points, points[1:] + points[:1])]


def _circle(centre, radius: float, hole: bool = False) -> list:
    return [('arc', centre, radius, 0.0, -2 * math.pi if hole else 2 * math.pi)]


def _box_profile(x: float, y: float) -> list:
    return _polygon([(-x, -y), (x, -y), (x, y), (-x, y)])


def cube(variant: str = 'fine') -> Scene:
    """Side 2: 12 straight convex features of 90 degrees."""
    b = _Builder(variant, 24)
    b.extrude([_box_profile(1, 1)], -1, 1)
    return b.finish('cube')


def _bevel_box(name: str, variant: str, w: float) -> Scene:
    """Box 2.0 x 1.4 x 0.9 whose edges are cut by flat chamfers with legs of length w.

    Each box edge becomes two parallel features of only 45 degrees, 1.41 w apart; each corner becomes a small triangle
    with three features of 35.3 degrees. The preset's 60 degrees therefore sees none of them as sharp."""
    half = np.array([1.0, 0.7, 0.45])
    b = _Builder(variant, 11.7)

    def corner(signs, axis):                           # the corner's vertex on the face across `axis`
        p = np.array(signs) * (half - w)
        p[axis] = signs[axis] * half[axis]
        return p

    def face(name, points, normal):
        n, c = np.array(normal, float), np.mean(points, 0)
        if np.cross(points[1] - points[0], points[2] - points[0]) @ n < 0:
            points = points[::-1]
        b.planar(name, [np.concatenate([edge(p, q)[:-1] for p, q in zip(points, points[1:] + points[:1])])], n)
        return c

    def edge(p, q):                                    # same points from both sides
        return b.line(p, q) if tuple(p) < tuple(q) else b.line(q, p)[::-1]

    signs = (-1, 1)
    for a in range(3):
        u, v = (a + 1) % 3, (a + 2) % 3
        for s in signs:                                # the six faces
            ring = []
            for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                t = [0, 0, 0]
                t[a], t[u], t[v] = s, su, sv
                ring.append(corner(t, a))
            n = np.zeros(3)
            n[a] = s
            face(f'face {"xyz"[a]}{s:+d}', ring, n)
        for su in signs:                               # the four chamfers along axis a
            for sv in signs:
                lo, hi = [0, 0, 0], [0, 0, 0]
                lo[a], lo[u], lo[v] = -1, su, sv
                hi[a], hi[u], hi[v] = 1, su, sv
                n = np.zeros(3)
                n[u], n[v] = su, sv
                label = f'{"xyz"[a]}{su:+d}{sv:+d}'
                face(f'chamfer {label}', [corner(lo, u), corner(hi, u), corner(hi, v), corner(lo, v)], n)
                for side in (u, v):
                    b.feature(f'chamfer {label} on {"xyz"[side]}', [corner(lo, side), corner(hi, side)], 45)
    for sx in signs:
        for sy in signs:
            for sz in signs:
                s = (sx, sy, sz)
                points = [corner(s, k) for k in range(3)]
                face(f'corner {s}', points, s)
                for k in range(3):
                    b.feature(f'corner {s} {k}', [points[k], points[(k + 1) % 3]], math.degrees(math.acos(math.sqrt(2 / 3))))
    return b.finish(name)


def bevel_narrow(variant: str = 'fine') -> Scene:
    """Chamfer 0.057 wide: under one quad at 500 and 2000, about 1.5 quads at 8000."""
    return _bevel_box('bevel_narrow', variant, 0.04)


def bevel_wide(variant: str = 'fine') -> Scene:
    """Chamfer 0.21 wide: about 1.4, 2.8 and 5.5 quads."""
    return _bevel_box('bevel_wide', variant, 0.15)


def cylinder(variant: str = 'fine') -> Scene:
    """Radius 0.7, length 2, flat caps: two closed circular features."""
    b = _Builder(variant, 2 * math.pi * 0.7 * 2.7)
    b.extrude([_circle((0, 0), 0.7)], -1, 1)
    return b.finish('cylinder')


def bracket(variant: str = 'fine') -> Scene:
    """L-bracket with arms of 0.4: 17 convex features and one concave one."""
    b = _Builder(variant, 2 * (0.8 + 0.48) + 7.2)
    b.extrude([_polygon([(-1, -0.8), (1, -0.8), (1, -0.4), (-0.6, -0.4), (-0.6, 0.8), (-1, 0.8)])], -0.5, 0.5)
    return b.finish('bracket')


def plate(variant: str = 'fine') -> Scene:
    """Plate 2.0 x 1.4 x 0.25 with two through holes of radius 0.22 and two of 0.10."""
    b = _Builder(variant, 7.3)
    b.extrude([_box_profile(1, 0.7)] + [_circle(c, r, True) for c, r in PLATE_HOLES], -0.125, 0.125)
    return b.finish('plate')


PLATE_HOLES = (((-0.5, -0.35), 0.22), ((-0.5, 0.35), 0.10), ((0.5, -0.35), 0.10), ((0.5, 0.35), 0.22))


def gear(variant: str = 'fine') -> Scene:
    """12 straight-sided teeth, radius 0.78 to 1.0, thickness 0.4, bore 0.3. Tooth tips are 0.17 wide."""
    points = []
    for k in range(12):
        for r, degrees in ((0.78, -7.5), (1.0, -5.0), (1.0, 5.0), (0.78, 7.5)):
            t = math.radians(30 * k + degrees)
            points.append((r * math.cos(t), r * math.sin(t)))
    b = _Builder(variant, 9.2)
    b.extrude([_polygon(points), _circle((0, 0), 0.3, True)], -0.2, 0.2)
    return b.finish('gear')


def blend(variant: str = 'fine') -> Scene:
    """Block 2.0 x 1.3 whose top runs from height 0.3 to 0.65 through a smooth, doubly curved ramp.

    Twelve features of 90 degrees, two of them S-curves. The ramp has no crease; the top is flat on both sides of it."""
    def height(x, y):
        s = np.clip((x - 0.15 * np.cos(math.pi * y / 0.65) + 0.55) / 1.1, 0, 1)
        return 0.3 + 0.35 * s ** 3 * (s * (6 * s - 15) + 10)

    def lift(p):
        return np.column_stack([p, height(p[:, 0], p[:, 1])])

    b = _Builder(variant, 9.0)
    low, high = 0.3, 0.65
    ends = {(x, y): (low if x < 0 else high) for x in (-1, 1) for y in (-0.65, 0.65)}
    front, back = (lift(b.line((-1, y, 0), (1, y, 0))[:, :2]) for y in (-0.65, 0.65))
    left, right = (b.line((x, -0.65, ends[x, -0.65]), (x, 0.65, ends[x, 0.65])) for x in (-1, 1))
    lower = {y: b.line((-1, y, 0), (1, y, 0)) for y in (-0.65, 0.65)}
    side = {x: b.line((x, -0.65, 0), (x, 0.65, 0)) for x in (-1, 1)}
    post = {(x, y): b.line((x, y, 0), (x, y, z)) for (x, y), z in ends.items()}

    top = np.concatenate([front[:-1], right[:-1], back[:0:-1], left[:0:-1]])
    interior = None
    if not b.fine:                                     # long needles across the ramp
        x, y = np.meshgrid(np.linspace(-1, 1, 41)[1:-1], [-0.325, 0.0, 0.325])
        interior = np.stack([x.ravel(), y.ravel()], 1)
    b.patch([top], [top[:, :2]], lift, lambda p: np.array([0, 0, 1.0]), interior)
    b.planar('bottom', [np.concatenate([lower[-.65][::-1][:-1], side[-1][:-1], lower[.65][:-1], side[1][::-1][:-1]])], (0, 0, -1))
    b.planar('front', [np.concatenate([lower[-.65][:-1], post[1, -.65][:-1], front[:0:-1], post[-1, -.65][:0:-1]])], (0, -1, 0))
    b.planar('back', [np.concatenate([lower[.65][::-1][:-1], post[-1, .65][:-1], back[:-1], post[1, .65][:0:-1]])], (0, 1, 0))
    b.planar('right', [np.concatenate([side[1][:-1], post[1, .65][:-1], right[:0:-1], post[1, -.65][:0:-1]])], (1, 0, 0))
    b.planar('left', [np.concatenate([side[-1][::-1][:-1], post[-1, -.65][:-1], left[:-1], post[-1, .65][:0:-1]])], (-1, 0, 0))
    for name, x0, x1, z in (('top low', -1, -0.7, low), ('top high', 0.7, 1, high)):
        loop = np.array([(0, 0), (x1 - x0, 0), (x1 - x0, 1.3), (0, 1.3)])
        b.panels.append(Panel(name, np.array([x0, -0.65, z]), np.eye(3), [loop], None))

    x = np.linspace(-1, 1, 721)
    for y in (-0.65, 0.65):
        b.feature(f'top curve y{y:+}', lift(np.stack([x, 0 * x + y], 1)), 90)
        b.feature(f'bottom y{y:+}', lower[y][[0, -1]], 90)
    for i, (px, line) in enumerate(((-1, left), (1, right))):
        b.feature(f'top x{px:+}', line[[0, -1]], 90)
        b.feature(f'bottom x{px:+}', side[px][[0, -1]], 90)
    for key, line in post.items():
        b.feature(f'post {key}', line[[0, -1]], 90)
    return b.finish('blend')


SCENES = {f.__name__: f for f in (cube, bevel_wide, bevel_narrow, cylinder, bracket, plate, gear, blend)}


@functools.lru_cache(maxsize=None)
def scene(name: str, variant: str = 'fine') -> Scene:
    return SCENES[name](variant)


def arrays(name: str, variant: str = 'fine') -> tuple[np.ndarray, np.ndarray, list]:
    """`(co, tris, feature_edges)`: float32 (n, 3), int32 (m, 3) and a list of `Feature`."""
    s = scene(name, variant)
    return s.co, s.tris, s.features


# -- metrics ---------------------------------------------------------------------------------------------------------

class Output:
    """An output mesh with the derived arrays that the metrics share."""

    def __init__(self, co, corners, offsets) -> None:
        self.co = np.asarray(co, np.float64)
        corners, offsets = np.asarray(corners, np.int64), np.asarray(offsets, np.int64)
        size = np.diff(offsets)
        if not len(size) or not np.isin(size, (3, 4)).all():
            raise ValueError('the output must have faces, all of them with 3 or 4 corners')
        self.quads = corners[offsets[:-1][size == 4][:, None] + np.arange(4)]
        self.triangles = corners[offsets[:-1][size == 3][:, None] + np.arange(3)]
        following = np.arange(len(corners)) + 1
        following[offsets[1:] - 1] = offsets[:-1]
        halves = np.sort(np.stack([corners, corners[following]], 1), axis=1)
        self.edges, self.edge_faces = np.unique(halves, axis=0, return_counts=True)
        self.a, self.b = self.co[self.edges[:, 0]], self.co[self.edges[:, 1]]
        self.length = np.linalg.norm(self.b - self.a, axis=1)
        self.direction = (self.b - self.a) / np.maximum(self.length, 1e-30)[:, None]
        self.e = float(np.median(self.length))
        self.valence = np.bincount(self.edges.ravel(), minlength=len(self.co))
        self.border = np.zeros(len(self.co), bool)
        self.border[self.edges[self.edge_faces != 2].ravel()] = True
        self.split = np.concatenate([self.quads[:, [0, 1, 2]], self.quads[:, [0, 2, 3]], self.triangles])
        self.faces = len(size)


def _quantile(values, weights, q: float) -> float:
    order = np.argsort(values, kind='stable')
    total = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(total, q * total[-1] - 1e-12)])


def _resample(feature: Feature, step: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Even samples, their unit tangents, and the length that each stands for."""
    p = feature.points
    if feature.closed:
        p = np.concatenate([p, p[:1]])
    at = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    n = max(8, math.ceil(at[-1] / step))
    s = (np.arange(n) + 0.5) / n * at[-1]
    k = np.clip(np.searchsorted(at, s, side='right') - 1, 0, len(at) - 2)
    d = np.diff(p, axis=0)[k]
    t = ((s - at[k]) / (at[k + 1] - at[k]))[:, None]
    return p[k] + t * d, d / np.linalg.norm(d, axis=1)[:, None], at[-1] / n


def edge_distance(out: Output, points, tangents) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Three values per sample of a feature curve.

    any      distance to the nearest output edge of any direction. The study used it, but it is a weak test: an edge that
             merely crosses the feature counts as distance 0.
    chain    distance to the nearest output edge within CHAIN_DEG of the feature's tangent, thus to a chain of edges that
             runs along the feature. Both are in e and cut off at CAP.
    covered  an output edge lies within COVER_DIST e and COVER_DEG of the tangent (a loop's rule in contract 7.3).
    """
    reach = CAP * out.e
    lo, hi = points.min(0) - reach, points.max(0) + reach
    near = ((np.minimum(out.a, out.b) <= hi) & (np.maximum(out.a, out.b) >= lo)).all(1)
    any_, chain, covered = np.full(len(points), CAP), np.full(len(points), CAP), np.zeros(len(points), bool)
    a, b, direction = out.a[near], out.b[near], out.direction[near]
    if len(a):
        for i in range(0, len(points), 256):
            part = slice(i, i + 256)
            d = _segment_distance(points[part], a, b) / out.e
            cosine = abs(tangents[part] @ direction.T)
            along = np.where(cosine >= math.cos(math.radians(CHAIN_DEG)), d, CAP)
            any_[part] = np.minimum(d.min(1), CAP)
            chain[part] = np.minimum(along.min(1), CAP)
            covered[part] = ((d <= COVER_DIST) & (cosine >= math.cos(math.radians(COVER_DEG)))).any(1)
    return any_, chain, covered


def feature_metrics(out: Output, features, sharp_angle: float = 60.0) -> dict:
    """How well output edges lie on the true feature curves. Samples every 0.1 e, weighted by length.

    any_median                      as in the study, see `edge_distance`
    dist_median, dist_p95, dist_max distance to the nearest edge chain along the feature, in e, at most CAP
    coverage                        share of the feature length with an output edge on it (0.15 e, 20 degrees)
    coverage_locked                 the same over features with a dihedral of at least `sharp_angle` only: those that the
                                    engine can recognise at that setting. None when there are none
    gaps                            uncovered stretches longer than 1 e. Uncovered ends of a closed curve are joined
    angle_mean, angle_p95           output edges whose midpoint is closer than NEAR e to a feature: angle to the tangent at
                                    the nearest sample, in space, folded modulo 90 to 0..45 degrees, weighted by edge
                                    length. Edges along and straight across the feature give 0; 22.5 is random
    """
    rows, parts, tree_points, tree_tangents = [], [], [], []
    gaps = 0
    for f in features:
        points, tangents, weight = _resample(f, 0.1 * out.e)
        any_, chain, covered = edge_distance(out, points, tangents)
        runs = np.flatnonzero(np.diff(np.concatenate([[1], covered.astype(int), [1]])))
        lengths = list((runs[1::2] - runs[::2]) * weight)
        if f.closed and len(lengths) > 1 and not covered[0] and not covered[-1]:
            lengths[0] += lengths.pop()
        own = sum(length > out.e for length in lengths)
        gaps += own
        w = np.full(len(points), weight)
        parts.append((any_, chain, covered, w, np.full(len(points), f.dihedral >= sharp_angle)))
        tree_points.append(points)
        tree_tangents.append(tangents)
        rows.append({'name': f.name, 'dihedral': round(f.dihedral, 2), 'concave': f.concave, 'closed': f.closed,
                     'length': float(w.sum()), 'any_median': _quantile(any_, w, .5), 'dist_median': _quantile(chain, w, .5),
                     'dist_max': float(chain.max()), 'coverage': float(covered.mean()), 'gaps': own})
    any_, chain, covered, w, locked = (np.concatenate(x) for x in zip(*parts))
    points, tangents = np.concatenate(tree_points), np.concatenate(tree_tangents)
    tree = kdtree.KDTree(len(points))
    for i, p in enumerate(points):
        tree.insert(p, i)
    tree.balance()
    found = [tree.find(p)[1:] for p in (out.a + out.b) / 2]
    index, distance = np.array([f[0] for f in found]), np.array([f[1] for f in found])
    near = (distance < NEAR * out.e) & (out.length > 0)
    angle = np.degrees(np.arccos(np.clip(abs((out.direction * tangents[index]).sum(1)), 0, 1)))[near]
    angle, length = np.minimum(angle, 90 - angle), out.length[near]
    return {'any_median': _quantile(any_, w, .5), 'dist_median': _quantile(chain, w, .5),
            'dist_p95': _quantile(chain, w, .95), 'dist_max': float(chain.max()),
            'coverage': float(w[covered].sum() / w.sum()),
            'coverage_locked': float(w[covered & locked].sum() / w[locked].sum()) if locked.any() else None,
            'gaps': gaps, 'angle_mean': float((angle * length).sum() / length.sum()) if len(angle) else None,
            'angle_p95': _quantile(angle, length, .95) if len(angle) else None, 'features': rows}


def panel_metrics(out: Output, panels) -> dict:
    """Flatness and poles inside the flat faces, away from their borders: rounded borders are judged by the features.

    A face is inside a panel when its centre projects into the panel at least INSIDE e from the border, lies within
    0.5 e of the plane, and its normal is within 60 degrees of the panel's. A vertex: the same without the normal of its
    own, but it must belong to such a face or to a neighbour of one that faces the same way.

    panel_faces                 faces inside panels; the values below are None when there are none
    offset_p95, offset_max      distance of the corners of these faces from the true plane, in e
    tilt_p95, tilt_max          angle between face normal and true normal, degrees. A flipped face is not "inside"
    warp_p95, warp_max          quads only: distance between the lines of the two diagonals, in e; 0 = planar quad
    poles                       vertices inside panels, not on an open border, with a valence other than 4
    poles_min                   the fewest that border-aligned quad meshes of these panels can have: |4 X - C| per panel, X
                                its Euler number and C its corners counted in quarter turns, concave ones negative. Panels
                                that are too narrow to have an inside at this e do not count. A pole on the border is
                                legal, so `poles` can be lower
    poles_per_100               poles for every 100 faces inside panels
    """
    faces = [out.quads, out.triangles]
    offsets, tilts, warps, count, poles, minimum = [], [], [], 0, 0, 0
    for panel in panels:
        local = (out.co - panel.origin) @ panel.axes.T
        close = abs(local[:, 2]) < 0.5 * out.e
        facing = np.zeros(len(out.co), bool)
        room = False
        for kind in faces:
            if not len(kind):
                continue
            corners = local[kind]
            last = corners[:, 3] if kind.shape[1] == 4 else corners[:, 0]
            normal = np.cross(corners[:, 2] - corners[:, 0], last - corners[:, 1])
            size = np.linalg.norm(normal, axis=1)
            cosine = normal[:, 2] / np.maximum(size, 1e-30)
            centre = corners.mean(1)
            some = np.flatnonzero((cosine > 0.5) & (abs(centre[:, 2]) < 0.5 * out.e))
            facing[kind[some].ravel()] = True
            inside, distance = _inside_and_distance(centre[some, :2], panel.loops)
            some = some[inside & (distance >= INSIDE * out.e)]
            count += len(some)
            room |= len(some) > 0
            offsets.append(abs(corners[some, :, 2]).ravel())
            tilts.append(np.degrees(np.arccos(np.clip(cosine[some], -1, 1))))
            if kind.shape[1] == 4:
                warps.append(abs(((corners[some, 1] - corners[some, 0]) * normal[some]).sum(1)) / np.maximum(size[some], 1e-30))
        candidates = np.flatnonzero(close & facing & ~out.border & (out.valence != 4))
        inside, distance = _inside_and_distance(local[candidates, :2], panel.loops)
        poles += int((inside & (distance >= INSIDE * out.e)).sum())
        if room and panel.min_poles:
            minimum += panel.min_poles

    def pair(name, values, unit):
        values = np.concatenate(values) / unit if values else np.empty(0)
        return {f'{name}_p95': float(np.quantile(values, .95)) if len(values) else None,
                f'{name}_max': float(values.max()) if len(values) else None}
    return {'panel_faces': count, **pair('offset', offsets, out.e), **pair('tilt', tilts, 1), **pair('warp', warps, out.e),
            'poles': poles, 'poles_min': minimum, 'poles_per_100': 100 * poles / count if count else None}


def _ring(out: Output, centre, axis, radius: float) -> dict:
    """The closed edge loop on one rim: see `hole_metrics`."""
    d = out.co - centre
    along = d @ axis
    flat = d - along[:, None] * axis
    rho = np.linalg.norm(flat, axis=1)
    near = np.hypot(along, rho - radius) < RING_DIST * out.e
    middle = (flat[out.edges[:, 0]] + flat[out.edges[:, 1]]) / 2
    tangent = np.cross(axis, middle)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1), 1e-30)[:, None]
    use = near[out.edges].all(1) & (abs((out.direction * tangent).sum(1)) > math.cos(math.radians(CHAIN_DEG)))
    edges = out.edges[use]
    while len(edges):                                  # cut off dead ends
        degree = np.bincount(edges.ravel(), minlength=len(out.co))
        keep = (degree[edges] > 1).all(1)
        if keep.all():
            break
        edges = edges[keep]
    result = {'clean': False, 'vertices': 0, 'worst': None}
    if not len(edges) or degree.max() != 2:
        return result
    links = {}
    for a, b in edges.tolist():
        links.setdefault(a, []).append(b)
        links.setdefault(b, []).append(a)
    start = int(edges[0, 0])
    path, before, now = [start], start, links[start][0]
    while now != start:
        path.append(now)
        before, now = now, links[now][0] if links[now][0] != before else links[now][1]
    u = np.cross(axis, [1.0, 0, 0] if abs(axis[0]) < 0.9 else [0, 1.0, 0])
    u /= np.linalg.norm(u)
    t = np.arctan2(flat[path] @ np.cross(axis, u), flat[path] @ u)
    step = np.angle(np.exp(1j * (np.roll(t, -1) - t)))
    result['clean'] = len(path) == len(links) and abs(abs(step.sum()) - 2 * math.pi) < 1e-3
    result['vertices'] = len(path)
    result['worst'] = float(np.hypot(along[path], rho[path] - radius).max() / out.e)
    return result


def hole_metrics(out: Output, holes) -> dict:
    """Through holes.

    holes_open    holes that are open and clear: 9 lines parallel to the axis (centre, and 8 at half the radius) meet no output
                  face between 1 e below the lower and 1 e above the upper rim
    rings_clean   rims, two per hole, with a clean edge ring: the output edges that run along the rim (both ends within
                  RING_DIST e of the true circle, direction within CHAIN_DEG of it), without dead ends, form exactly one
                  simple closed loop that goes once around the hole. Strict: one break in a ring of 60 edges fails it
    rim_coverage  share of the length of all these rims with an output edge on it, by the rule of `coverage`. The mild
                  version of rings_clean. None without holes
    """
    rows, covered, total_length = [], 0.0, 0.0
    turn = np.linspace(0, 2 * math.pi, 720, endpoint=False)
    for hole in holes:
        u = np.cross(hole.axis, [1.0, 0, 0] if abs(hole.axis[0]) < 0.9 else [0, 1.0, 0])
        u /= np.linalg.norm(u)
        frame = np.stack([u, np.cross(hole.axis, u), hole.axis])
        tri = ((out.co - hole.start) @ frame.T)[out.split]
        t = np.arange(8) * math.pi / 4 + 0.1
        lines = np.concatenate([[[0, 0]], 0.5 * hole.radius * np.stack([np.cos(t), np.sin(t)], 1)])
        hits = 0
        for p in lines:
            a, b, c = (tri[:, k, :2] - p for k in range(3))
            w = np.stack([_cross2(b, c), _cross2(c, a), _cross2(a, b)], 1)
            total = w.sum(1)
            inside = ((w >= 0).all(1) | (w <= 0).all(1)) & (abs(total) > 1e-20)
            z = (w[inside] * tri[inside, :, 2]).sum(1) / total[inside]
            hits += int(((z > -out.e) & (z < hole.length + out.e)).sum())
        rings = [_ring(out, hole.start + hole.axis * s, hole.axis, hole.radius) for s in (0, hole.length)]
        for s in (0, hole.length):
            circle = hole.start + hole.axis * s + hole.radius * (np.outer(np.cos(turn), frame[0]) + np.outer(np.sin(turn), frame[1]))
            points, tangents, weight = _resample(Feature('', circle, True, 90, False), 0.1 * out.e)
            covered += weight * edge_distance(out, points, tangents)[2].sum()
            total_length += weight * len(points)
        rows.append({'name': hole.name, 'radius_in_edges': hole.radius / out.e, 'open': hits == 0, 'rings': rings})
    return {'holes': len(holes), 'holes_open': sum(r['open'] for r in rows), 'rings': 2 * len(holes),
            'rings_clean': sum(ring['clean'] for r in rows for ring in r['rings']),
            'rim_coverage': float(covered / total_length) if holes else None, 'hole_rows': rows}


def measure(s: Scene, co, corners, offsets, sharp_angle: float = 60.0) -> dict:
    """All metrics of one output mesh, plus its size and topology.

    area_ratio is output area / true area. boundary and nonmanifold count edges with one face and with more than two."""
    out = Output(co, corners, offsets)
    return {'faces': out.faces, 'quads': len(out.quads), 'edge': out.e,
            'boundary': int((out.edge_faces == 1).sum()), 'nonmanifold': int((out.edge_faces > 2).sum()),
            'area_ratio': exchange.surface_area(out.co, out.split) / s.area,
            **feature_metrics(out, s.features, sharp_angle), **panel_metrics(out, s.panels), **hole_metrics(out, s.holes)}


# -- thresholds ------------------------------------------------------------------------------------------------------

# Proposed acceptance of the HARD_SURFACE preset; HARD_SURFACE_BASELINE.md gives the reasons. Each entry is
# (name, test on a measured run, scenes it applies to or None for all, smallest target it applies to).
# The chamfers of the bevel scenes are 45 degrees, below the preset's sharp angle, so only guards against getting worse
# apply to them.
BEVELS = ('bevel_wide', 'bevel_narrow')
SHARP = tuple(name for name in SCENES if name not in BEVELS)

# The face count has the limit of PLAN section 6. KNOWN_COUNTS is for runs of the hard-surface engine that are known to
# miss it: (scene, variant, target) -> faces / target. Such a run passes, and is named in the output, as long as it is
# not worse than this. Delete an entry when it is fixed. Empty since 2026-12-24: bracket at 500 and gear at 2000 and 8000,
# which had 1.39, 1.38 and 1.61, have 1.10, 0.93 and 1.02.
COUNT = 0.15
KNOWN_COUNTS: dict[tuple[str, str, int], float] = {}


def count_known(row: dict) -> bool:
    """The run misses the count, but not by more than KNOWN_COUNTS says."""
    ratio, known = row['faces'] / row['target'], KNOWN_COUNTS.get((row['scene'], row['variant'], row['target']))
    return known is not None and COUNT < ratio - 1 and ratio <= known + 0.01


THRESHOLDS = (
    ('dist_median <= 0.08', lambda r: r['dist_median'] <= 0.08, SHARP, 2000),
    ('dist_p95 <= 0.20', lambda r: r['dist_p95'] <= 0.20, SHARP, 2000),
    ('coverage >= 0.90', lambda r: r['coverage'] >= 0.90, SHARP, 2000),
    ('coverage >= 0.95 (straight edges)', lambda r: r['coverage'] >= 0.95, ('cube', 'bracket'), 2000),
    ('coverage >= 0.80 at 500', lambda r: r['target'] >= 2000 or r['coverage'] >= 0.80, SHARP, 500),
    ('angle_mean <= 8', lambda r: r['angle_mean'] <= 8, SHARP, 2000),
    ('area_ratio 0.99 to 1.01', lambda r: 0.99 <= r['area_ratio'] <= 1.01, SHARP, 2000),
    ('dist_p95 <= 0.55 (chamfers)', lambda r: r['dist_p95'] <= 0.55, BEVELS, 2000),
    ('offset_p95 <= 0.02', lambda r: r['offset_p95'] is None or r['offset_p95'] <= 0.02, None, 2000),
    ('poles <= min + 2 per 100 faces', lambda r: r['poles'] <= r['poles_min'] + 0.02 * r['panel_faces'], None, 2000),
    ('holes open', lambda r: r['holes_open'] == r['holes'], None, 2000),
    ('rim_coverage >= 0.80', lambda r: r['rim_coverage'] is None or r['rim_coverage'] >= 0.80, None, 2000),
    ('closed', lambda r: r['boundary'] == 0 and r['nonmanifold'] == 0, None, 500),
    ('count within 15%', lambda r: abs(r['faces'] / r['target'] - 1) <= COUNT or count_known(r), None, 500),
)


def misses(row: dict) -> list[str]:
    """Names of the thresholds that a run misses; a failed run misses everything."""
    if 'error' in row:
        return ['no result']
    return [name for name, test, scenes, least in THRESHOLDS
            if (scenes is None or row['scene'] in scenes) and row['target'] >= least and not test(row)]


# -- engine runs -----------------------------------------------------------------------------------------------------

def run_engine(engine, s: Scene, target: int, options: dict, folder: str) -> dict:
    """One run of `engine`, a run_corpus.Engine, on a scene, measured. A failure becomes a row with `error`."""
    base = os.path.join(folder, f'{s.name}_{s.variant}')
    source, result, report = f'{base}.rpmesh', f'{base}_{target}_out.rpmesh', f'{base}_{target}_report.json'
    exchange.write_mesh(source, s.co, s.tris, np.arange(len(s.tris) + 1) * 3)
    if os.path.exists(result):                         # of an earlier run with --keep
        os.remove(result)
    arguments = ['--input', source, '--output', result, '--report', report, '--target-quads', str(target)]
    for option in options.items():
        arguments += option
    row = {'scene': s.name, 'variant': s.variant, 'target': target, 'input_triangles': len(s.tris)}
    log = f'{base}_{target}_log.txt'
    done = engine.run(arguments, log)
    row.update(seconds=done['seconds'], peak_mb=done['peak_mb'], exit=done['exit'])
    row['warnings'] = [e.get('code') for e in done['events'] if e.get('event') == 'warning']
    if done['stopped']:
        limit = f'{engine.timeout:g} s' if done['stopped'] == 'timeout' else f'{engine.memory:g} GB'
        return {**row, 'error': f'stopped at the limit of {limit}'}
    if done['exit'] not in (0, 5) or not os.path.exists(result):
        text = [str(e.get('message', '')) for e in done['events'] if e.get('event') == 'error']
        if done['signal'] or not text:                 # the guard's backtrace, or whatever else it said
            with open(log, encoding='utf-8', errors='replace') as fh:
                text.append(fh.read().strip()[-2000:])
        return {**row, 'error': ' '.join([done['signal'] or f'exit {done["exit"]}', *text]).strip()}
    try:
        return {**row, **measure(s, *exchange.read_mesh(result), float(options['--sharp-angle']))}
    except ValueError as ex:
        return {**row, 'error': str(ex)}


COLUMNS = (('scene', 13), ('tris', 7), ('target', 7), ('faces', 6), ('any50', 6), ('d50', 5), ('d95', 5), ('dmax', 5), ('cov%', 5),
           ('lock%', 6), ('gaps', 5), ('ang', 5), ('ang95', 6), ('off95', 6), ('offmx', 6), ('tilt95', 7), ('poles', 6), ('min', 4), ('open', 5),
           ('rings', 6), ('rim%', 5), ('area', 6), ('bnd', 4), ('nm', 4), ('sec', 6))
LEGEND = ('any50: median distance to any output edge. d50 d95 dmax: distance to the nearest edge chain along the feature.\n'
          'cov%: feature length on an output edge. lock%: the same, features above the sharp angle only. gaps: breaks > 1 e.\n'
          'ang ang95: edge direction error near features, degrees. off95 offmx: distance of panel faces from the plane.\n'
          'tilt95: panel face normals, degrees. poles, min: in panels, and the fewest possible. open: clear holes. rings: rims with\n'
          'one clean loop. rim%: hole rims on an output edge. area: output / true.\n'
          'bnd nm: open and non-manifold edges. Distances are in median output edges, cut off at 2.')


def header() -> str:
    return ' '.join(name.rjust(width) if i > 1 else name.ljust(width) for i, (name, width) in enumerate(COLUMNS))


def table_row(r: dict) -> str:
    def number(key, digits, scale=1):
        return '-' if r.get(key) is None else f'{scale * r[key]:.{digits}f}'
    if 'error' in r:
        return f'{r["scene"]:<13} {r["variant"]:<7} {r["target"]:>7} FAILED: {r["error"]}'
    cells = [r['scene'], r['variant'], str(r['target']), str(r['faces']), number('any_median', 2), number('dist_median', 2),
             number('dist_p95', 2), number('dist_max', 2), number('coverage', 0, 100), number('coverage_locked', 0, 100),
             str(r['gaps']), number('angle_mean', 1), number('angle_p95', 1), number('offset_p95', 3), number('offset_max', 2),
             number('tilt_p95', 1), str(r['poles']), str(r['poles_min']),
             f'{r["holes_open"]}/{r["holes"]}' if r['holes'] else '-', f'{r["rings_clean"]}/{r["rings"]}' if r['holes'] else '-', number('rim_coverage', 0, 100),
             number('area_ratio', 3), str(r['boundary']), str(r['nonmanifold']), number('seconds', 2) if 'seconds' in r else '-']
    return ' '.join(cell.rjust(width) if i > 1 else cell.ljust(width) for i, (cell, (_, width)) in enumerate(zip(cells, COLUMNS)))


# -- self-test on meshes with a known answer ----------------------------------------------------------------------------

def _mesh(points, quads) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Weld, and return co, corners, offsets."""
    points = np.asarray(points, float)
    _, first, inverse = np.unique(np.floor(points / 1e-6 + 0.3137).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    quads = inverse.ravel()[np.asarray(quads)]
    return points[first], quads.ravel(), np.arange(len(quads) + 1) * 4


class _Quads:
    """Quad grids given by a function of (u, v) in 0..1, u x v pointing outward."""

    def __init__(self) -> None:
        self.points, self.faces, self.count = [], [], 0

    def grid(self, nu: int, nv: int, surface) -> None:
        u, v = np.meshgrid(np.linspace(0, 1, nu + 1), np.linspace(0, 1, nv + 1), indexing='ij')
        self.points.append(np.stack(np.broadcast_arrays(*surface(u.ravel(), v.ravel())), 1).astype(float))
        i = (np.arange(nu)[:, None] * (nv + 1) + np.arange(nv)).ravel()
        self.faces.append(self.count + np.stack([i, i + nv + 1, i + nv + 2, i + 1], 1))
        self.count += (nu + 1) * (nv + 1)

    def mesh(self):
        return _mesh(np.concatenate(self.points), np.concatenate(self.faces))


def quad_cube(n: int):
    """The perfect answer for `cube`: n x n quads on every face."""
    q = _Quads()
    for axis in range(3):
        for s in (-1, 1):
            def face(u, v, axis=axis, s=s):
                if s < 0:
                    u, v = v, u
                p = [None] * 3
                p[axis], p[(axis + 1) % 3], p[(axis + 2) % 3] = np.full(len(u), float(s)), 2 * u - 1, 2 * v - 1
                return p
            q.grid(n, n, face)
    return q.mesh()


def diamond_cube(n: int):
    """A cube turned 45 degrees in parameter space: each edge of `quad_cube` becomes the diagonal of a quad."""
    co, corners, offsets = quad_cube(n)
    faces = corners.reshape(-1, 4)
    centres = co[faces].mean(1)
    owner = {(int(f[k]), int(f[(k + 1) % 4])): i for i, f in enumerate(faces) for k in range(4)}
    quads = [(a, len(co) + owner[b, a], b, len(co) + i) for (a, b), i in owner.items() if a < b]
    return np.concatenate([co, centres]), np.array(quads).ravel(), np.arange(len(quads) + 1) * 4


def quad_cylinder(n: int = 8, rings: int = 4, rows: int = 20):
    """The perfect answer for `cylinder`: caps with a square core and four three-valent vertices."""
    q, r = _Quads(), 0.7
    for z in (-1, 1):
        for turn in range(4):
            def spoke(u, v, z=z, turn=turn):           # from the core square to the rim
                if z > 0:
                    u, v = v, u
                x, y = 0.3 * np.ones(len(u)), 0.3 * (2 * u - 1)
                t = (2 * u - 1) * math.pi / 4
                x, y = x + v * (r * np.cos(t) - x), y + v * (r * np.sin(t) - y)
                c, s = round(math.cos(turn * math.pi / 2)), round(math.sin(turn * math.pi / 2))
                return c * x - s * y, s * x + c * y, np.full(len(u), float(z))
            q.grid(*((n, rings) if z < 0 else (rings, n)), spoke)

        def core(u, v, z=z):
            if z < 0:
                u, v = v, u
            return 0.6 * u - 0.3, 0.6 * v - 0.3, np.full(len(u), float(z))
        q.grid(n, n, core)
    q.grid(4 * n, rows, lambda u, v: (r * np.cos(2 * math.pi * u + math.pi / 4), r * np.sin(2 * math.pi * u + math.pi / 4), 2 * v - 1))
    return q.mesh()


def quad_plate(n: int = 6, rings: int = 4, fill: bool = False):
    """A clean answer for `plate`: a cell around each hole. Its only pole inside a panel is the eight-valent centre, once
    on each side. With `fill` the holes are closed by a lid at both rims and have no walls."""
    q = _Quads()
    for (cx, cy), r in PLATE_HOLES:
        for turn in range(4):
            c, s = round(math.cos(turn * math.pi / 2)), round(math.sin(turn * math.pi / 2))

            def ray(u, v, inner, cx=cx, cy=cy, c=c, s=s):
                w = 2 * u - 1
                t = np.arctan(w)
                bx, by = (c - s * w) * 0.5, (s + c * w) * 0.35
                hx, hy = inner * (c * np.cos(t) - s * np.sin(t)), inner * (s * np.cos(t) + c * np.sin(t))
                return cx + hx + v * (bx - hx), cy + hy + v * (by - hy)
            q.grid(rings, n, lambda u, v: (*ray(v, u, r), np.full(len(u), .125)))
            q.grid(n, rings, lambda u, v: (*ray(u, v, r), np.full(len(u), -.125)))
            if fill:
                q.grid(1, n, lambda u, v: (*ray(v, np.zeros(len(u)), r * np.maximum(u, .01)), np.full(len(u), .125)))
                q.grid(n, 1, lambda u, v: (*ray(u, np.zeros(len(u)), r * np.maximum(v, .01)), np.full(len(u), -.125)))
            else:
                q.grid(2, n, lambda u, v: (*ray(v, np.zeros(len(u)), r), .25 * u - .125))
    for x, y, dx, dy in ((-1, -.7, 2, 0), (1, -.7, 0, 1.4), (1, .7, -2, 0), (-1, .7, 0, -1.4)):
        q.grid(2 * n, 2, lambda u, v: (x + dx * u, y + dy * u, .25 * v - .125))
    return q.mesh()


def selftest() -> bool:
    """Check scenes and metrics where the answer is known. Prints every case."""
    ok = True

    def expect(what: str, got, low, high=None) -> None:
        nonlocal ok
        good = got is not None and low <= got <= (low if high is None else high)
        ok &= good
        text = f'{low:g}' if high is None else f'{low:g} .. {high:g}'
        print(f'{"ok  " if good else "FAIL"} {what}: {"none" if got is None else f"{got:.4g}"} (expected {text})')

    areas = {'cube': 24, 'cylinder': 2 * math.pi * .7 * 2.7, 'bracket': 2 * 1.28 + 7.2,
             'plate': 2 * (2.8 - 2 * math.pi * (.22 ** 2 + .1 ** 2)) + .25 * (6.8 + 4 * math.pi * .32)}
    counts = {'cube': 12, 'bevel_wide': 48, 'bevel_narrow': 48, 'cylinder': 2, 'bracket': 18, 'plate': 20, 'gear': 146, 'blend': 12}
    for name in SCENES:
        for variant in VARIANTS:
            s = scene(name, variant)
            a, b, c = (s.co[s.tris[:, k]].astype(float) for k in range(3))
            sides = np.stack([np.linalg.norm(x, axis=1) for x in (b - a, c - b, a - c)])
            aspect = sides.max(0) ** 2 / np.linalg.norm(np.cross(b - a, c - a), axis=1)      # longest side / height
            print(f'     {name} {variant}: {len(s.tris)} triangles, area {s.area:.3f}, aspect median {np.median(aspect):.1f} '
                  f'p95 {np.quantile(aspect, .95):.0f}, dihedrals {sorted({round(f.dihedral, 1) for f in s.features})}')
            if name in areas:
                expect(f'{name} {variant} area / formula', s.area / areas[name], .998, 1.0005)
            expect(f'{name} {variant} feature count', len(s.features), counts[name])
            # The input itself has an edge on every point of every feature, up to the chord height h / 8 r of a hole.
            d = max(float(edge_distance(Output(s.co, s.tris.ravel(), np.arange(len(s.tris) + 1) * 3), *_resample(f, .05)[:2])[1].max())
                    for f in s.features[:20])
            expect(f'{name} {variant} feature to input edge, worst', d, 0, .03)

    box = scene('cube')
    print('     -- perfect cube, 18 x 18 per side')
    m = measure(box, *quad_cube(18))
    for key, value in (('dist_median', 0), ('dist_max', 0), ('coverage', 1), ('gaps', 0), ('angle_mean', 0), ('offset_max', 0),
                       ('warp_max', 0), ('poles', 0), ('poles_min', 0), ('boundary', 0), ('area_ratio', 1)):
        expect(f'perfect cube {key}', m[key], value - 1e-6, value + 1e-6)
    print('     -- the same cube turned 45 degrees in parameter space')
    m = measure(box, *diamond_cube(13))
    # Diagonal edges meet the feature every 1.41 e, so the distance runs evenly from 0 to 0.5: its median is 0.25, which looks
    # better than a real result that has edges along the feature. That is why `any` is not the main metric.
    expect('turned cube any_median', m['any_median'], .24, .26)
    expect('turned cube dist_median', m['dist_median'], CAP)
    expect('turned cube coverage', m['coverage'], 0)
    expect('turned cube gaps', m['gaps'], 12)
    expect('turned cube angle_mean', m['angle_mean'], 40, 45)
    print('     -- a perfect cube shrunk so that every edge is 0.1 e and 0.3 e off')
    for off in (.1, .3):
        co, corners, offsets = quad_cube(18)
        shrink = 1 / (1 + off / math.sqrt(2) * 2 / 18)
        m = measure(box, co * shrink, corners, offsets)
        expect(f'shrunk cube dist_median for {off}', m['dist_median'], off - .002, off + .002)
        expect(f'shrunk cube offset_max for {off}', m['offset_max'], off / math.sqrt(2) - .002, off / math.sqrt(2) + .002)
        expect(f'shrunk cube coverage for {off}', m['coverage'], .98 if off < COVER_DIST else 0, 1 if off < COVER_DIST else 0)
    print('     -- one vertex in the middle of a panel raised by half an edge')
    co, corners, offsets = quad_cube(18)
    co = co.copy()
    co[np.argmin(np.linalg.norm(co - [0, 0, 1], axis=1)), 2] += .45 * 2 / 18
    m = measure(box, co, corners, offsets)
    expect('dent offset_max', m['offset_max'], .44, .46)
    expect('dent warp_max', m['warp_max'], .15, .45)
    print('     -- perfect cylinder')
    m = measure(scene('cylinder'), *quad_cylinder())
    expect('cylinder dist_max (chord height)', m['dist_max'], 0, .06)
    expect('cylinder coverage', m['coverage'], 1)
    expect('cylinder poles', m['poles'], 8)
    expect('cylinder poles_min', m['poles_min'], 8)
    print('     -- clean plate, then the same with closed holes')
    m = measure(scene('plate'), *quad_plate())
    expect('plate coverage', m['coverage'], 1)
    expect('plate closed surface', m['boundary'] + m['nonmanifold'], 0)
    expect('plate area_ratio', m['area_ratio'], .98, 1.01)
    expect('plate holes_open', m['holes_open'], 4)
    expect('plate rings_clean', m['rings_clean'], 8)
    expect('plate rim_coverage', m['rim_coverage'], 1)
    expect('plate poles', m['poles'], 2)
    expect('plate poles_min', m['poles_min'], 32)
    m = measure(scene('plate'), *quad_plate(fill=True))
    expect('filled plate holes_open', m['holes_open'], 0)
    print('     -- clean plate with one rim vertex pushed 0.6 e away: one ring breaks')
    co, corners, offsets = quad_plate()
    rho = np.hypot(co[:, 0] + .5, co[:, 1] + .35)
    k = np.flatnonzero((abs(rho - .22) < 1e-6) & (co[:, 2] > .12))[0]
    co[k, :2] += (co[k, :2] + [.5, .35]) / .22 * .6 * Output(co, corners, offsets).e
    m = measure(scene('plate'), co, corners, offsets)
    expect('broken ring rings_clean', m['rings_clean'], 7)
    expect('broken ring rim_coverage', m['rim_coverage'], .9, .995)
    print('     -- the limit on the face count, and its known misses')
    within = next(test for name, test, _, _ in THRESHOLDS if name.startswith('count'))
    for scene_name, target, faces, passes in (('cube', 2000, 2290, 1), ('cube', 2000, 2310, 0), ('cube', 2000, 1690, 0),
                                              ('bracket', 500, 695, 1), ('bracket', 500, 710, 0), ('bracket', 500, 420, 0)):
        expect(f'{scene_name} fine {target} with {faces} faces is let through',
               float(within({'scene': scene_name, 'variant': 'fine', 'target': target, 'faces': faces})), passes)
    print('Self-test passed' if ok else 'SELF-TEST FAILED')
    return ok


# -- command line ----------------------------------------------------------------------------------------------------

def _preset_options(argv: list[str], own: set) -> tuple[dict, list[str]]:
    """Take `--preset-args` with everything up to the next option of this script out of argv."""
    options = dict(PRESET)
    if '--preset-args' not in argv:
        return options, argv
    at = argv.index('--preset-args')
    end = next((i for i in range(at + 1, len(argv)) if argv[i].split('=')[0] in own), len(argv))
    words = [word for text in argv[at + 1:end] for word in shlex.split(text)]
    if len(words) % 2 or any(not w.startswith('--') for w in words[::2]):
        raise SystemExit('--preset-args needs pairs such as --sharp-angle 60')
    options.update(zip(words[::2], words[1::2]))
    return options, argv[:at] + argv[end:]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='hard_surface.py', description='Hard-surface quality of a quad remesher',
                                     epilog='--preset-args OPTION VALUE ...: engine options on top of ' + ' '.join(f'{k} {v}' for k, v in PRESET.items()))
    parser.add_argument('--engine', help='the retopro-engine executable')
    parser.add_argument('--json', help='write all measurements to this file')
    parser.add_argument('--scenes', default=','.join(SCENES))
    parser.add_argument('--variants', default=','.join(VARIANTS))
    parser.add_argument('--quads', default=','.join(map(str, QUADS)))
    parser.add_argument('--keep', help='existing or new folder for the meshes')
    parser.add_argument('--check', action='store_true', help='exit code 1 when a run misses one of THRESHOLDS')
    parser.add_argument('--timeout', type=float, default=300, help='seconds per run (default 300)')
    parser.add_argument('--memory-limit', type=float, default=16, help='GB per run (default 16)')
    parser.add_argument('--allow-crash-reports', action='store_true', help='run even when the crash guard does not work')
    parser.add_argument('--selftest', action='store_true', help='check the metrics on meshes with known answers')
    options, argv = _preset_options(argv, set(parser._option_string_actions))
    args = parser.parse_args(argv)
    if args.selftest:
        return 0 if selftest() else 1
    if not args.engine or not os.path.isfile(args.engine):
        parser.error('--engine must name an existing file')
    names, variants = args.scenes.split(','), args.variants.split(',')
    if set(names) - set(SCENES) or set(variants) - set(VARIANTS):
        parser.error(f'scenes are {", ".join(SCENES)}; variants are {", ".join(VARIANTS)}')
    folder = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix='retopro_hard_')
    os.makedirs(folder, exist_ok=True)
    # Not with the imports: run_corpus.py imports this file, and tests/engine/hard uses the scenes without a guard.
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import run_corpus
    private = tempfile.mkdtemp(prefix='retopro_hard_engine_')      # the engine's copy and the guard, not among the meshes
    engine = run_corpus.Engine(args.engine, private, args)
    if not engine.guard and platform.system() == 'Darwin' and not args.allow_crash_reports:
        shutil.rmtree(private, ignore_errors=True)
        print('A crash of the engine would write a crash report into your Library. Use --allow-crash-reports to go on.')
        return 2
    rows = []
    print('Crash guard:', 'on' if engine.guard else 'OFF')
    print('Options:', ' '.join(f'{k} {v}' for k, v in options.items()))
    print(header(), flush=True)
    try:
        for name in names:
            for variant in variants:
                for target in map(int, args.quads.split(',')):
                    row = run_engine(engine, scene(name, variant), target, options, folder)
                    row['misses'] = misses(row)
                    rows.append(row)
                    print(table_row(row), flush=True)
    finally:
        shutil.rmtree(private, ignore_errors=True)
        if not args.keep:
            shutil.rmtree(folder, ignore_errors=True)
    print(LEGEND)
    missed = [r for r in rows if r['misses']]
    if args.check:
        for r in missed:
            print(f'MISSED {r["scene"]} {r["variant"]} {r["target"]}: {"; ".join(r["misses"])}')
        for r in rows:
            if 'error' not in r and count_known(r):
                print(f'KNOWN {r["scene"]} {r["variant"]} {r["target"]}: {r["faces"]} faces, count {r["faces"] / r["target"]:.2f}, '
                      'a miss that KNOWN_COUNTS lists')
        print(f'{len(rows) - len(missed)} of {len(rows)} runs meet the proposed thresholds')
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as fh:
            json.dump({'engine': os.path.abspath(args.engine), 'crash_guard': bool(engine.guard), 'options': options, 'runs': rows}, fh, indent=1, allow_nan=False,
                      default=lambda value: value.item())      # numpy scalars
    return 1 if any('error' in r for r in rows) or (args.check and missed) else 0


if __name__ == '__main__':
    arguments = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    try:
        code = main(arguments)
    except SystemExit as ex:
        if isinstance(ex.code, str):
            print(ex.code)
        code = ex.code if isinstance(ex.code, int) else 2
    except Exception:                                  # Blender itself would print it and still exit with 0
        import traceback
        traceback.print_exc()
        code = 3
    sys.stdout.flush()
    sys.exit(code)
