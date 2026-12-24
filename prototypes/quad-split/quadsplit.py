#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Split-and-snap retopology: the owner's sketch of 2026-12-23 as a prototype. Numpy, scipy and matplotlib only.

The idea: lay a quad over the mesh, measure how far the source vertices under it are from it, and while their mean
distance is above the slider value, split the quad and snap the new vertices onto the surface.

A closed mesh cannot be covered by one quad, so the start is the bounding box: six quads, corners snapped.

Two ways of splitting, same test:

    A  "adaptive"  only the quad that fails is split, into four. This is the idea as drawn. Where a split quad meets
                   one that was not split, a vertex is left in the middle of the neighbour's edge: a T-junction.
    B  "rings"     the quad that fails is cut in two together with the whole ring of quads it belongs to, as an edge
                   loop is inserted by hand. No T-junctions, but detail in one place adds quads all the way round.

    python3 prototypes/quad-split/quadsplit.py                 # blob, turned cube, capsule -> out/*.png, out/*.obj
    python3 prototypes/quad-split/quadsplit.py blob --rule max # one asset; a quad fails on its worst vertex instead

Slider values and distances are in percent of the bounding box diagonal of the source mesh.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import numpy as np
try:
    from scipy.spatial import cKDTree
except ImportError:                            # Blender has no scipy: play_blender.py brings its own Source
    cKDTree = None

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import assets  # noqa: E402  the project's test meshes, by formula

SAMPLES = 4          # points per quad side that stand for the quad when looking for the quads near a source vertex
NEAR = 10            # of those points, how many are looked at per source vertex
SHOWN = (2.0, 1.0, .5, .25)                    # slider values of the pictures
SWEEP = np.geomspace(4, .1, 12)                # slider values of the chart
MAX_QUADS = 30000


# -- geometry --------------------------------------------------------------------------------------------------------

def closest_on_tri(p, a, b, c):
    """Closest point of the triangles abc to the points p. Arrays that broadcast, last axis 3.

    Ericson, Real-Time Collision Detection, 5.1.5. A triangle without area can give NaN."""
    ab, ac, ap, bp, cp = b - a, c - a, p - a, p - b, p - c

    def dot(x, y):
        return (x * y).sum(-1)
    d1, d2, d3, d4, d5, d6 = dot(ab, ap), dot(ac, ap), dot(ab, bp), dot(ac, bp), dot(ab, cp), dot(ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide='ignore', invalid='ignore'):
        out = a + (ab * vb[..., None] + ac * vc[..., None]) / (va + vb + vc)[..., None]
        on_bc = b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))[..., None]
        on_ac = a + ac * (d2 / (d2 - d6))[..., None]
        on_ab = a + ab * (d1 / (d1 - d3))[..., None]
    for mask, value in (((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0), on_bc),      # last one wins: the book's order,
                        ((vb <= 0) & (d2 >= 0) & (d6 <= 0), on_ac),                # backwards
                        ((d6 >= 0) & (d5 <= d6), c),
                        ((vc <= 0) & (d1 >= 0) & (d3 <= 0), on_ab),
                        ((d3 >= 0) & (d4 <= d3), b),
                        ((d1 <= 0) & (d2 <= 0), a)):
        out = np.where(mask[..., None], value, out)
    return out


class Source:
    """The mesh to retopologise."""

    def __init__(self, co, tris):
        self.co = np.asarray(co, np.float64)
        self.tris = np.asarray(tris)
        self.a, self.b, self.c = (self.co[self.tris[:, i]] for i in range(3))
        self.tree = cKDTree((self.a + self.b + self.c) / 3)
        self.lo, self.hi = self.co.min(0), self.co.max(0)
        self.diagonal = float(np.linalg.norm(self.hi - self.lo))

    def project(self, p, k=16):
        """The closest surface points: "moving" a vertex onto the mesh. Looks at the k triangles with the nearest
        centres, which is exact enough for the even triangles of the test assets."""
        p = np.asarray(p, np.float64)
        near = self.tree.query(p, k=min(k, len(self.tris)))[1]
        hit = closest_on_tri(p[:, None], self.a[near], self.b[near], self.c[near])
        d = np.linalg.norm(hit - p[:, None], axis=-1)
        return hit[np.arange(len(p)), np.where(np.isnan(d), np.inf, d).argmin(1)]

    def fit(self, verts, quads):
        """For every source vertex: the quad it is under (the nearest one) and its distance to that quad.

        A quad is taken as four triangles round its centre."""
        corner = verts[quads]                                                          # (q, 4, 3)
        t = (np.arange(SAMPLES) + .5) / SAMPLES
        u, v = (x.reshape(1, -1, 1) for x in np.meshgrid(t, t))
        points = ((1 - u) * (1 - v) * corner[:, None, 0] + u * (1 - v) * corner[:, None, 1]
                  + u * v * corner[:, None, 2] + (1 - u) * v * corner[:, None, 3]).reshape(-1, 3)
        owner = np.repeat(np.arange(len(quads)), SAMPLES ** 2)
        near = owner[cKDTree(points).query(self.co, k=min(NEAR, len(points)))[1]]       # (n, k) candidate quads
        centre = corner.mean(1)
        p = self.co[:, None]
        best = np.full(near.shape, np.inf)
        for i in range(4):
            hit = closest_on_tri(p, corner[near, i], corner[near, (i + 1) % 4], centre[near])
            best = np.fmin(best, np.linalg.norm(hit - p, axis=-1))                     # fmin skips NaN
        row, pick = np.arange(len(p)), best.argmin(1)
        return near[row, pick], best[row, pick]


def cage(src):
    """The start: the six quads of the bounding box, corners snapped. Counter-clockwise seen from outside."""
    lo, hi = src.lo, src.hi
    bits = np.array([[(i >> k) & 1 for k in range(3)] for i in range(8)], float)
    quads = np.array([(0, 4, 6, 2), (1, 3, 7, 5), (0, 1, 5, 4), (2, 6, 7, 3), (0, 2, 3, 1), (4, 5, 7, 6)])
    return src.project(lo + bits * (hi - lo)), quads


def quad_error(owner, dist, count, rule):
    """What the slider is compared with, per quad: the mean (or the largest) distance of the vertices under it."""
    under = np.bincount(owner, minlength=count)
    if rule == 'max':
        worst = np.zeros(count)
        np.maximum.at(worst, owner, dist)
        return worst
    return np.bincount(owner, weights=dist, minlength=count) / np.maximum(under, 1)


# -- A: split only the quad that fails -------------------------------------------------------------------------------

def split_adaptive(src, tol, rule='mean', passes=10, max_quads=MAX_QUADS):
    """Returns verts, quads, distances of the source vertices, and the T-junctions as rows (vertex, edge start,
    edge end)."""
    verts, quads = cage(src)
    mid = {}                                   # edge -> the vertex in its middle, once any quad was split there
    for step in range(passes + 1):
        owner, dist = src.fit(verts, quads)
        bad = np.flatnonzero(quad_error(owner, dist, len(quads), rule) > tol)
        if not len(bad) or step == passes or len(quads) + 3 * len(bad) > max_quads:
            break
        new, children = [], []

        def middle(a, b):
            key = (a, b) if a < b else (b, a)
            if key not in mid:
                mid[key] = len(verts) + len(new)
                new.append((verts[a] + verts[b]) / 2)
            return mid[key]
        for a, b, c, d in quads[bad].tolist():
            ab, bc, cd, da = middle(a, b), middle(b, c), middle(c, d), middle(d, a)
            centre = len(verts) + len(new)
            new.append(verts[[a, b, c, d]].mean(0))
            children += [(a, ab, centre, da), (ab, b, bc, centre), (centre, bc, c, cd), (da, centre, cd, d)]
        verts = np.vstack([verts, src.project(np.array(new))])
        quads = np.vstack([np.delete(quads, bad, 0), children])
    hanging = []

    def walk(a, b, start, end):
        m = mid.get((a, b) if a < b else (b, a))
        if m is not None:
            hanging.append((m, start, end))
            walk(a, m, start, end)
            walk(m, b, start, end)
    for quad in quads.tolist():
        for i in range(4):
            walk(quad[i], quad[(i + 1) % 4], quad[i], quad[(i + 1) % 4])
    return verts, quads, dist, np.array(hanging, np.int64).reshape(-1, 3)


def gaps(verts, hanging):
    """How far each T-junction vertex is from the straight edge it should lie on: the width of the crack."""
    if not len(hanging):
        return np.zeros(0)
    m, a, b = (verts[hanging[:, i]] for i in range(3))
    t = np.clip(((m - a) * (b - a)).sum(1) / np.maximum(((b - a) ** 2).sum(1), 1e-300), 0, 1)
    return np.linalg.norm(a + (b - a) * t[:, None] - m, axis=1)


# -- B: split the whole ring -----------------------------------------------------------------------------------------

def split_ring(verts, quads, q, src):
    """Cut quad q in two across its longer side, and with it every quad of the same ring."""
    n = len(verts)
    nxt = np.roll(quads, -1, 1)
    keys = np.minimum(quads, nxt) * n + np.maximum(quads, nxt)                     # (q, 4): one number per edge
    p = verts[quads[q]]
    side = [np.linalg.norm(p[(i + 1) % 4] - p[i]) for i in range(4)]
    start = 0 if side[0] + side[2] >= side[1] + side[3] else 1
    where = {}
    for index, row in enumerate(keys.tolist()):
        for edge, key in enumerate(row):
            where.setdefault(key, []).append((index, edge))
    ring, stack = set(), [int(keys[q, start])]
    while stack:
        key = stack.pop()
        if key not in ring:
            ring.add(key)
            stack += [int(keys[index, (edge + 2) % 4]) for index, edge in where[key]]
    ring = np.array(sorted(ring))
    cut = np.isin(keys, ring)
    m0, m1, m2, m3 = (n + np.searchsorted(ring, keys)).T                           # new vertex on each cut edge
    a, b, c, d = quads.T
    first, second = cut[:, 0] & ~cut[:, 1], cut[:, 1] & ~cut[:, 0]
    if (cut[:, 0] & cut[:, 1]).any():
        raise RuntimeError('a ring crosses itself')        # cannot happen from a box
    quads = np.vstack([quads[~cut.any(1)],
                       np.stack([a, m0, m2, d], 1)[first], np.stack([m0, b, c, m2], 1)[first],
                       np.stack([a, b, m1, m3], 1)[second], np.stack([m3, m1, c, d], 1)[second]])
    return np.vstack([verts, src.project((verts[ring // n] + verts[ring % n]) / 2)]), quads


class Rings:
    """B. Always the ring of the worst quad is cut, so the stages do not depend on the slider: one object serves
    every slider value and only cuts more rings when a smaller value is asked for.

    A stage is (worst quad error, quads, mean distance, largest distance, index of the worst quad)."""

    def __init__(self, src, rule='mean'):
        self.src, self.rule = src, rule
        self.verts, quads = cage(src)
        self.stages = []
        self._measure(quads)

    def _measure(self, quads):
        owner, dist = self.src.fit(self.verts, quads)
        error = quad_error(owner, dist, len(quads), self.rule)
        self.stages.append((float(error.max()), quads, float(dist.mean()), float(dist.max()), int(error.argmax())))

    def upto(self, tol, max_quads=MAX_QUADS):
        """The first stage in which every quad passes, or the last one if `max_quads` came first."""
        index = 0
        while True:
            if index == len(self.stages):
                self.verts, quads = split_ring(self.verts, self.stages[-1][1], self.stages[-1][4], self.src)
                self._measure(quads)
            stage = self.stages[index]
            if stage[0] <= tol or len(stage[1]) >= max_quads:
                return stage
            index += 1


# -- output ----------------------------------------------------------------------------------------------------------

def write_obj(path, verts, quads):
    used, index = np.unique(quads, return_inverse=True)
    with open(path, 'w') as f:
        f.writelines('v %.6f %.6f %.6f\n' % tuple(v) for v in verts[used])
        f.writelines('f %d %d %d %d\n' % tuple(q) for q in index.reshape(-1, 4) + 1)


VIEW = (16, -62)                               # elevation, azimuth of the pictures


def _towards_camera():
    e, a = np.radians(VIEW)
    return np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])


def _axes(ax, src, title):
    centre, half = (src.co.max(0) + src.co.min(0)) / 2, np.ptp(src.co, axis=0).max() / 2 * .9
    ax.set_proj_type('ortho')
    ax.view_init(*VIEW)
    for name, c in zip('xyz', centre):
        getattr(ax, f'set_{name}lim')(c - half, c + half)
    ax.set_box_aspect((1, 1, 1))
    ax.set_axis_off()
    ax.computed_zorder = False
    ax.set_title(title, fontsize=9, y=.97)


def draw(ax, src, verts, faces, title, *, color, edge):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    _axes(ax, src, title)
    p = verts[faces]
    normal = np.cross(p[:, 1] - p[:, 0], p[:, -1] - p[:, 0]) if faces.shape[1] == 3 else \
        np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-300)
    view = _towards_camera()
    front = normal @ view > 0
    light = np.array([-.35, -.6, .72])
    shade = .45 + .55 * np.clip(normal[front] @ light, 0, 1)
    ax.add_collection3d(Poly3DCollection(p[front], facecolors=np.outer(shade, color).clip(0, 1), edgecolors=edge,
                                         linewidths=.35 if edge != 'none' else 0, zorder=1))
    return front


def report(name, co, tris, rule, out):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    src = Source(co, tris)
    unit = src.diagonal / 100                  # one percent of the diagonal
    start = time.time()
    rings = Rings(src, rule)
    rings.upto(SWEEP.min() * unit)
    ring_verts = rings.verts
    ring_time = time.time() - start
    print(f'\n{name}: {len(tris)} triangles, {len(co)} vertices, diagonal {src.diagonal:.3f}, rule {rule}')
    print('  slider %   A quads  A T-junctions  A crack max %  A fit mean/max %  A s    B quads  B fit mean/max %')
    curve = []
    shown = {}
    for value in sorted(set(SWEEP) | set(SHOWN), reverse=True):
        start = time.time()
        verts, quads, dist, hanging = split_adaptive(src, value * unit, rule)
        seconds = time.time() - start
        crack = gaps(verts, hanging)
        _, ring_quads, ring_mean, ring_worst, _ = rings.upto(value * unit)
        curve.append((value, len(quads), len(ring_quads), len(np.unique(hanging[:, 0]))))
        mark = '*' if value in SHOWN else ' '
        print(f' {mark}{value:8.3f}  {len(quads):8d}  {len(np.unique(hanging[:, 0])):13d}  '
              f'{(crack.max() if len(crack) else 0) / unit:13.3f}  '
              f'{dist.mean() / unit:7.3f} /{dist.max() / unit:6.3f}  {seconds:5.1f}  '
              f'{len(ring_quads):8d}  {ring_mean / unit:7.3f} /{ring_worst / unit:6.3f}')
        if value in SHOWN:
            shown[value] = (verts, quads, dist, hanging, ring_quads, ring_mean, ring_worst)
            write_obj(os.path.join(out, f'{name}_A_{value:g}.obj'), verts, quads)
            write_obj(os.path.join(out, f'{name}_B_{value:g}.obj'), ring_verts, ring_quads)
    print(f'  B: one run of {len(rings.stages) - 1} ring cuts, {ring_time:.1f} s')

    fig = plt.figure(figsize=(3.6 * (len(SHOWN) + 1), 7.6), dpi=130)
    grid = fig.add_gridspec(2, len(SHOWN) + 1, left=.01, right=.99, top=.93, bottom=.03, wspace=0, hspace=.08)
    draw(fig.add_subplot(grid[0, 0], projection='3d'), src, src.co, src.tris,
         f'source: {name}, {len(tris)} triangles', color=(.72, .72, .72), edge='none')
    ax = fig.add_axes([.055, .09, .13, .32])
    value, a_count, b_count, _ = np.array(curve).T
    ax.loglog(value, a_count, 'o-', ms=3, lw=1.2, color='#d9822b', label='A  adaptive')
    ax.loglog(value, b_count, 's-', ms=3, lw=1.2, color='#3a6ea5', label='B  rings')
    ax.invert_xaxis()
    ax.set_xlabel('slider: allowed distance, % of size', fontsize=8)
    ax.set_ylabel('quads', fontsize=8)
    ax.tick_params(labelsize=7)
    ax.grid(True, which='both', lw=.3, alpha=.5)
    ax.legend(fontsize=7, frameon=False)
    for column, value in enumerate(SHOWN, 1):
        verts, quads, dist, hanging, ring_quads, ring_mean, ring_worst = shown[value]
        ax = fig.add_subplot(grid[0, column], projection='3d')
        front = draw(ax, src, verts, quads, '', color=(.96, .68, .30), edge='#3b2a12')
        # a T-junction is drawn where a quad that faces the camera has one on an edge
        facing = set(map(tuple, np.sort(np.stack([quads[front], np.roll(quads[front], -1, 1)], 2).reshape(-1, 2), 1)))
        seen = np.unique([m for m, a, b in hanging.tolist() if (min(a, b), max(a, b)) in facing]).astype(np.int64)
        if len(seen):
            ax.scatter(*verts[seen].T, s=7, c='#1747d1', edgecolors='white', linewidths=.25, depthshade=False,
                       zorder=2)
        ax.set_title(f'A  slider {value:g}%: {len(quads)} quads, {len(np.unique(hanging[:, 0]))} T-junctions\n'
                     f'fit: mean {dist.mean() / unit:.2f}%, worst {dist.max() / unit:.2f}%', fontsize=9, y=.97)
        ax = fig.add_subplot(grid[1, column], projection='3d')
        draw(ax, src, ring_verts, ring_quads,
             f'B  slider {value:g}%: {len(ring_quads)} quads, no T-junctions\n'
             f'fit: mean {ring_mean / unit:.2f}%, worst {ring_worst / unit:.2f}%',
             color=(.62, .76, .90), edge='#16283d')
    fig.suptitle('Split-and-snap prototype. A: only the failing quad is split (blue dots: T-junctions). '
                 'B: its whole ring is cut.', fontsize=10)
    path = os.path.join(out, f'{name}.png')
    fig.savefig(path)
    plt.close(fig)
    print(f'  {path}')


def turned(co, tris):
    """Turned by 35 degrees round (1, 2, 3), so that the box of the start is not lined up with the shape."""
    axis = np.array([1, 2, 3]) / np.sqrt(14)
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    angle = np.radians(35)
    return co @ (np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k).T, tris


ASSETS = {
    'blob': lambda: assets.blob(6),
    'cube': lambda: assets.cube(),
    'cube_turned': lambda: turned(*assets.cube()),
    'capsule': lambda: assets.capsule(),
    'capsule_turned': lambda: turned(*assets.capsule()),
    'sculpt': lambda: assets.sculpt(),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('asset', nargs='*', default=['blob', 'cube_turned', 'capsule'], help=', '.join(ASSETS))
    parser.add_argument('--rule', choices=('mean', 'max'), default='mean')
    parser.add_argument('--out', default=os.path.join(HERE, 'out'))
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for name in args.asset:
        report(name, *ASSETS[name](), args.rule, args.out)


if __name__ == '__main__':
    main()
