# SPDX-License-Identifier: GPL-3.0-or-later
"""Measures a UV map and turns its islands. Arrays in, arrays out: `uv` holds one (u, v) per face corner."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from mathutils.bvhtree import BVHTree

from ..core import raster
from .topology import Topology, components

RESOLUTION = 2048                   # overlaps are looked for on this grid
_MAX_TEXELS = 2.5e7                  # texels to look at, all triangles together; a clean map needs about 1e7
_NEEDLE = 20.0                       # how much longer than on the surface a chart may be in the map
_FLAT = 1e-11                       # UV area below which a triangle counts as collapsed
_BESIDE = 4e-7                      # how far beside its line a corner is put in the map: several steps of a float32


@dataclass
class Measured:
    report: dict                    # what `api.validate` returns
    island: np.ndarray              # island number of every face
    bad: np.ndarray                 # mask of the faces that are flipped, collapsed or overlap others of their island
    crossed: bool                   # islands lie on each other
    split: np.ndarray               # mask of the edges whose two faces do not touch in the map


def islands(topo: Topology, uv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Island number of every face, and the mask of joined edges that are cut in the map."""
    a, b = topo.pair.T
    after = topo.loop_next
    apart = np.maximum(np.abs(uv[a] - uv[after[b]]).max(1), np.abs(uv[after[a]] - uv[b]).max(1)) > 1e-5
    split = np.zeros(topo.edge_count, bool)
    split[topo.pair_edge[apart]] = True
    return components(topo.face_count, topo.loop_face[a[~apart]], topo.loop_face[b[~apart]]), split


def diverged(topo: Topology, uv: np.ndarray, chart: np.ndarray) -> int:
    """The largest chart of a map that is a needle although it is none on the surface, or -1. `chart` holds a number for
    every face, -1 for faces that do not count."""
    corner = chart[topo.loop_face]
    used = corner >= 0
    count = int(chart.max()) + 1
    if not count:
        return -1

    def size(points: np.ndarray) -> np.ndarray:
        """Diagonal of the bounding box of every chart."""
        low, high = np.full((count, points.shape[1]), np.inf), np.full((count, points.shape[1]), -np.inf)
        np.minimum.at(low, corner[used], points[used])
        np.maximum.at(high, corner[used], points[used])
        return np.linalg.norm(np.where(high >= low, high - low, 0), axis=1)
    triangle = chart[topo.tri_face]
    inside = triangle >= 0
    flat = np.bincount(triangle[inside], np.abs(_jacobian(topo, uv)[2])[inside], count)
    real = np.bincount(triangle[inside], topo.tri_area[inside], count)
    length = size(uv)
    # Length over width, compared with the same on the surface. A closed ring that is cut open reaches about 3.
    needle = length ** 2 * real > _NEEDLE ** 2 * size(topo.co[topo.loop_vert]) ** 2 * flat
    return int(np.where(needle, length, -1).argmax()) if needle.any() else -1


def _jacobian(topo: Topology, uv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per triangle: the UV images (n, 2) of two orthonormal tangents (the first along edge 0-1), and the signed
    UV area."""
    p, t = topo.tri_co, uv[topo.tri_loops]
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    d1, d2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    x = np.maximum(np.linalg.norm(e1, axis=1), 1e-30)
    along = (e2 * e1).sum(1) / x
    height = np.maximum(2 * topo.tri_area / x, 1e-30)
    ju = d1 / x[:, None]
    jv = (d2 - ju * along[:, None]) / height[:, None]
    return ju, jv, (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / 2


def _grid(triangles: np.ndarray) -> tuple[np.ndarray, int]:
    """Triangles and resolution for the overlap search. In a map that nobody has unwrapped yet every face fills the
    whole square; 2048 x 2048 texels for each of them would take minutes, so such a map gets a coarser look."""
    size = np.clip(triangles.max(1), 0, 1) - np.clip(triangles.min(1), 0, 1)
    texels = float((size[:, 0] * size[:, 1]).sum()) * RESOLUTION ** 2
    if texels <= _MAX_TEXELS:
        return triangles, RESOLUTION
    resolution = max(int(RESOLUTION * math.sqrt(_MAX_TEXELS / texels)), 128)
    return triangles[::math.ceil(texels * (resolution / RESOLUTION) ** 2 / _MAX_TEXELS)], resolution


def measure(topo: Topology, uv: np.ndarray, *, find_bad: bool = True) -> Measured:
    """See `api.validate` for the report. Without `find_bad`, `bad` and `crossed` do not count overlaps, and the search
    has a limit, for maps that the artist made."""
    island, split = islands(topo, uv)
    real = topo.tri_area > 1e-9 * max(float(topo.tri_area.sum()), 1e-30)      # a face without area has no direction
    ju, jv, area = _jacobian(topo, uv)
    flipped = real & (area < -_FLAT)
    collapsed = real & (np.abs(area) <= _FLAT)

    triangles = uv[topo.tri_loops]
    searched, resolution = (triangles, RESOLUTION) if find_bad else _grid(triangles)
    count = raster.coverage_count(searched, resolution).ravel()
    twice = count > 1
    covered = int((count > 0).sum())
    bad = np.zeros(topo.face_count, bool)
    bad[topo.tri_face[flipped | collapsed]] = True
    crossed = False
    if find_bad and twice.any():
        # `rasterize` gives each texel to the first triangle there; with the order reversed, to the last one.
        texel, first, _ = raster.rasterize(triangles, RESOLUTION, RESOLUTION)
        _, last, _ = raster.rasterize(triangles[::-1], RESOLUTION, RESOLUTION)
        first, last = (topo.tri_face[t[twice[texel]]] for t in (first, len(triangles) - 1 - last))
        same = island[first] == island[last]
        bad[first[same]] = bad[last[same]] = True
        crossed = not same.all()
    outside = ((uv < -1e-5) | (uv > 1 + 1e-5)).any(1)
    outside_faces = len(np.unique(topo.loop_face[outside]))

    # Area-weighted L2 stretch (Sander): 1 when all faces keep their shape and their share of the map.
    weight = np.where(real, topo.tri_area, 0)
    weight = weight / max(weight.sum(), 1e-30)
    scale2 = np.abs(area).sum() / max(float(topo.tri_area.sum()), 1e-30)
    determinant = np.maximum(np.abs(area) / np.maximum(topo.tri_area, 1e-30), 1e-3 * scale2)
    norm = (ju * ju).sum(1) + (jv * jv).sum(1)
    stretch = math.sqrt(float((weight * norm / (2 * np.maximum(determinant, 1e-30) ** 2)).sum()) * scale2)

    report = {'islands': int(island.max()) + 1 if len(island) else 0,
              'flipped': len(np.unique(topo.tri_face[flipped])),
              'collapsed': len(np.unique(topo.tri_face[collapsed])),
              'overlap_ratio': round(int(twice.sum()) / covered, 6) if covered else 0.0,
              'out_of_bounds': outside_faces, 'stretch': round(stretch, 4)}
    # Rounding must not hide the last overlapping texel.
    report['ok'] = bool(covered) and not (report['flipped'] or report['collapsed'] or twice.any() or outside_faces)
    return Measured(report, island, bad, crossed, split)


def straighten(topo: Topology, uv: np.ndarray) -> np.ndarray:
    """The map with every triangle that has no area on the surface laid flat, so that it has none in the map either.

    A face with three corners in a line holds such a triangle; hard-surface results have these quads along their
    edges. An unwrap leaves the middle corner slightly beside the line. Where it is bent inwards, the triangle lies
    over the neighbouring face by a sliver, and whether the centre of a texel falls into that sliver changes with
    every placement of the islands: the map is found clean or not by chance, and cutting faces out never ends.

    The middle corner is put on the line between the other two, a hair to the side on which the triangle is not
    turned over, together with the corners of the other faces that have its place in the map. A map without such
    triangles is returned as it is."""
    real = topo.tri_area > 1e-9 * max(float(topo.tri_area.sum()), 1e-30)
    rows = np.flatnonzero(~real)
    if not len(rows):
        return uv
    out = uv.copy()
    order = np.argsort(topo.loop_vert, kind='stable')
    sorted_vert = topo.loop_vert[order]
    for row in rows.tolist():
        loops, p = topo.tri_loops[row], topo.tri_co[row]
        # The corner opposite the longest side lies between the other two.
        m = int(np.argmax([np.linalg.norm(p[(k + 1) % 3] - p[(k + 2) % 3]) for k in range(3)]))
        a, b = (m + 1) % 3, (m + 2) % 3
        length = float(np.linalg.norm(p[b] - p[a]))
        share = min(max(float(np.linalg.norm(p[m] - p[a])) / length, 0.0), 1.0) if length > 0 else 0.0
        base = out[loops[b]] - out[loops[a]]
        size = float(np.linalg.norm(base))
        left = np.array([-base[1], base[0]]) / size if size > 0 else np.zeros(2)
        target = out[loops[a]] + share * base + _BESIDE * left
        vert = topo.loop_vert[loops[m]]
        same = order[np.searchsorted(sorted_vert, vert, 'left'):np.searchsorted(sorted_vert, vert, 'right')]
        out[same[np.abs(out[same] - out[loops[m]]).max(1) < 1e-6]] = target
    return out


# -------------------------------------------------------------------------------------------- orientation

def _flow_segments(topo: Topology, strokes) -> tuple[np.ndarray, np.ndarray]:
    """Triangle and direction vector (its length is the weight) of every piece of the flow strokes on the low-res."""
    if not strokes:
        return np.empty(0, np.int64), np.empty((0, 3))
    tree = BVHTree.FromPolygons(topo.co.tolist(), topo.loop_vert[topo.tri_loops].tolist(), all_triangles=True)
    reach = 3 * topo.mean_edge
    triangles, directions = [], []
    for stroke in strokes:
        points, normals = topo.to_unit(stroke.points), np.asarray(stroke.normals, np.float64).reshape(-1, 3)
        if stroke.closed:
            points, normals = np.vstack([points, points[:1]]), np.vstack([normals, normals[:1]])
        for a, b, normal in zip(points, points[1:], normals * topo.outward):
            hits = [tree.find_nearest(((a + b) / 2).tolist(), reach)]
            if hits[0][2] is None:
                continue
            if normal.any() and topo.tri_normal[hits[0][2]] @ normal <= 0:       # the back of a thin part is nearer
                hits = sorted(tree.find_nearest_range(((a + b) / 2).tolist(), reach), key=lambda h: h[3])
                hits = [h for h in hits if topo.tri_normal[h[2]] @ normal > 0]
            if hits:
                triangles.append(hits[0][2])
                directions.append(b - a)
    return np.array(triangles, np.int64), np.array(directions).reshape(-1, 3)


def _to_uv(topo: Topology, jacobian, triangle: np.ndarray, direction: np.ndarray) -> np.ndarray:
    """UV images of 3D directions at triangles."""
    ju, jv, _ = jacobian
    e1 = topo.tri_co[triangle, 1] - topo.tri_co[triangle, 0]
    e1 /= np.maximum(np.linalg.norm(e1, axis=1), 1e-30)[:, None]
    e2 = np.cross(topo.tri_normal[triangle], e1)
    return ju[triangle] * (direction * e1).sum(1)[:, None] + jv[triangle] * (direction * e2).sum(1)[:, None]


def _hull(points: np.ndarray) -> np.ndarray:
    """Convex hull (monotone chain), counter-clockwise."""
    points = np.unique(points, axis=0).tolist()
    if len(points) < 3:
        return np.array(points)

    def half(sequence):
        chain: list = []
        for p in sequence:
            while len(chain) > 1 and ((chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                                      - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]
    return np.array(half(points) + half(points[::-1]))


def _box_angle(points: np.ndarray, up: np.ndarray) -> float:
    """Angle by which to turn an island so that its bounding box is smallest and `up` points upwards as far as
    possible."""
    hull = _hull(points)
    edges = np.roll(hull, -1, axis=0) - hull
    angles = -np.unique(np.round(np.arctan2(edges[:, 1], edges[:, 0]) % (math.pi / 2), 9))
    c, s = np.cos(angles), np.sin(angles)
    x, y = np.outer(c, hull[:, 0]) - np.outer(s, hull[:, 1]), np.outer(s, hull[:, 0]) + np.outer(c, hull[:, 1])
    angle = float(angles[(np.ptp(x, axis=1) * np.ptp(y, axis=1)).round(12).argmin()])
    quarter = round((math.pi / 2 - (math.atan2(up[1], up[0]) + angle)) / (math.pi / 2)) if up.any() else 0
    return angle + quarter * math.pi / 2


def orient(topo: Topology, uv: np.ndarray, strokes) -> tuple[np.ndarray, int]:
    """Turn every island around its centre and move it to the middle of the map. Islands with flow strokes get the mean
    stroke direction vertical, the others stand in their smallest box; world +Z points up. Returns the new map and the
    number of islands that follow a stroke."""
    island, _ = islands(topo, uv)
    count = int(island.max()) + 1
    jacobian = _jacobian(topo, uv)
    every = np.arange(len(topo.tri_face))
    up = np.zeros((count, 2))
    np.add.at(up, island[topo.tri_face],
              _to_uv(topo, jacobian, every, np.tile((0.0, 0.0, 1.0), (len(every), 1))) * topo.tri_area[:, None])

    triangle, direction = _flow_segments(topo, strokes)
    flat = _to_uv(topo, jacobian, triangle, direction)
    size = np.linalg.norm(direction, axis=1)                    # the length on the surface is the weight
    angle = 2 * np.arctan2(flat[:, 1], flat[:, 0])              # doubled: a stroke has no beginning and no end
    where = island[topo.tri_face[triangle]]
    x, y = np.bincount(where, size * np.cos(angle), count), np.bincount(where, size * np.sin(angle), count)
    total = np.bincount(where, size, count)
    follows = (total > 0) & (np.hypot(x, y) > .1 * total)       # strokes that cross at right angles have no mean

    out = uv.copy()
    loops = np.argsort(island[topo.loop_face], kind='stable')
    parts = np.split(loops, np.cumsum(np.bincount(island[topo.loop_face], minlength=count))[:-1])
    for i, part in enumerate(parts):
        if follows[i]:
            axis = math.atan2(y[i], x[i]) / 2
            turn = math.pi / 2 - axis
            if up[i] @ (math.cos(axis), math.sin(axis)) < 0:
                turn += math.pi
        else:
            turn = _box_angle(uv[part], up[i])
        c, s = math.cos(turn), math.sin(turn)
        p = uv[part] @ np.array([[c, s], [-s, c]])
        out[part] = p - (p.min(0) + p.max(0)) / 2 + .5
    return out, int(follows.sum())


# ------------------------------------------------------------------------------------------- last resort

def unfold(topo: Topology, uv: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Lay the triangles of single faces flat, one after the other around their common edges. For triangles and quads
    this can neither flip nor overlap, whatever the shape of the face."""
    out = uv.copy()
    scale = math.sqrt(float(np.abs(_jacobian(topo, uv)[2]).sum()) / max(float(topo.tri_area.sum()), 1e-30)) or 1.0
    for face in np.flatnonzero(faces).tolist():
        placed: dict[int, np.ndarray] = {}
        waiting = np.flatnonzero(topo.tri_face == face).tolist()
        while waiting:
            for row in waiting:
                known = [k for k in range(3) if int(topo.tri_loops[row, k]) in placed]
                if not placed or len(known) >= 2:
                    break
            waiting.remove(row)
            corners, p = topo.tri_loops[row].tolist(), topo.tri_co[row]
            first = next((k for k in range(3) if corners[k] in placed and corners[(k + 1) % 3] in placed), 0)
            a, b, c = first, (first + 1) % 3, (first + 2) % 3
            base = p[b] - p[a]
            length = max(float(np.linalg.norm(base)), 1e-30)
            if corners[a] not in placed or corners[b] not in placed:
                placed[corners[a]], placed[corners[b]] = np.zeros(2), np.array([length, 0.0])
            along = float((p[c] - p[a]) @ base) / length
            height = 2 * float(topo.tri_area[row]) / length
            u = (placed[corners[b]] - placed[corners[a]]) / length
            placed.setdefault(corners[c], placed[corners[a]] + along * u + height * np.array([-u[1], u[0]]))
        for corner, position in placed.items():
            out[corner] = position * scale
    return out
