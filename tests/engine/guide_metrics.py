# SPDX-License-Identifier: GPL-3.0-or-later
"""The stroke measurements of ENGINE_CONTRACT section 7.3, written from the text of the contract.

Only numpy is needed. A mesh is `(vertices, faces)`: an (n, 3) array and a list of index lists with three or more
corners each. A stroke is any object with the attributes of `core.exchange.Stroke` that are used here: `kind`
('FLOW', 'LOOP' or 'DENSITY'), `closed`, `radius` in the units of the mesh, `size_multiplier`, `points` (n, 3) and
`normals` (n, 3), where a zero normal means that it is unknown.

    h = nominal_edge(area_of_the_input, target_quads)
    result = Result(vertices, faces)
    records = intended_strokes(strokes, h, source=(input_vertices, input_triangles))
    flow_error(result, records, 0)          degrees, or None
    loop_coverage(result, records, 0)       0..1, or None
    achieved_size(result, records, 0)       ratio of median edge lengths, or None
    status('FLOW', value)                   'followed', 'partly' or 'not_followed'

`Result` also counts what the acceptance tests of the core need: boundary and non-manifold edges, boundary loops,
connected components.
"""
from __future__ import annotations

import math

import numpy as np

SAMPLE_SPACING = 0.25            # of a nominal quad edge: resampling step of the filter and of the measurements
STRONG_FILTER = (2, 16)          # rounds, passes
LIGHT_FILTER = (1, 6)
_CHUNK = 4_000_000               # numbers per temporary array


def nominal_edge(area: float, quads: float) -> float:
    """Edge of a square quad when `quads` of them cover `area`."""
    return math.sqrt(area / quads)


def triangle_area(vertices, triangles) -> float:
    v, t = np.asarray(vertices, np.float64), np.asarray(triangles, np.int64).reshape(-1, 3)
    return float(np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1).sum() / 2)


# -- the intended stroke ---------------------------------------------------------------------------------------------

def _unit(v: np.ndarray) -> np.ndarray:
    """Rows scaled to length 1; rows without length stay zero."""
    v = np.asarray(v, np.float64)
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.divide(v, length, out=np.zeros_like(v), where=length > 1e-300)


def stroke_length(points, closed: bool) -> float:
    p = np.asarray(points, np.float64).reshape(-1, 3)
    if len(p) < 2:
        return 0.0
    line = np.vstack([p, p[:1]]) if closed else p
    return float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())


def resample(points, closed: bool, spacing: float) -> np.ndarray:
    """Points at equal distances along the polyline, at most `spacing` apart and at least two intervals. A closed
    stroke does not repeat its first point."""
    p = np.asarray(points, np.float64).reshape(-1, 3)
    if len(p) < 2:
        return p.copy()
    line = np.vstack([p, p[:1]]) if closed else p
    walked = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))])
    total = float(walked[-1])
    steps = int(min(1e6, max(2.0, math.ceil(total / spacing)))) if spacing > 0 else 2
    count = steps if closed else steps + 1
    at = total * np.arange(count) / steps
    out = np.stack([np.interp(at, walked, line[:, axis]) for axis in range(3)], 1)
    if not closed:
        out[-1] = p[-1]
    return out


def low_pass(points, closed: bool, h: float, rounds: int, passes: int) -> np.ndarray:
    """`rounds` times: resample at a quarter of `h`, then `passes` passes of the binomial filter [1/4, 1/2, 1/4].
    Closed strokes wrap around, the ends of open strokes stay, and fewer than five samples are left as they are."""
    out = np.asarray(points, np.float64).reshape(-1, 3)
    for _ in range(rounds):
        line = resample(out, closed, SAMPLE_SPACING * h)
        if len(line) < 5:
            return out
        for _ in range(passes):
            if closed:
                line = .5 * line + .25 * (np.roll(line, 1, 0) + np.roll(line, -1, 0))
            else:
                inner = .5 * line[1:-1] + .25 * (line[:-2] + line[2:])
                line = np.vstack([line[:1], inner, line[-1:]])
        out = line
    return out


def tangents(points, closed: bool) -> np.ndarray:
    """Unit vectors from the sample before to the sample after."""
    p = np.asarray(points, np.float64).reshape(-1, 3)
    if len(p) < 2:
        return np.zeros_like(p)
    if closed:
        return _unit(np.roll(p, -1, 0) - np.roll(p, 1, 0))
    return _unit(np.vstack([p[1:], p[-1:]]) - np.vstack([p[:1], p[:-1]]))


def _even_parameters(count: int, closed: bool) -> np.ndarray:
    return np.arange(count) / float(count if closed else max(count - 1, 1))


def _value_at(values: np.ndarray, parameters: np.ndarray, closed: bool, at: np.ndarray) -> np.ndarray:
    """Linear interpolation of rows given at increasing `parameters` in 0..1; a closed line wraps at 1."""
    if len(values) == 1:
        return np.repeat(values, len(at), 0)
    if closed:
        values, parameters = np.vstack([values, values[:1]]), np.concatenate([parameters, [1.0]])
    return np.stack([np.interp(at, parameters, values[:, axis]) for axis in range(values.shape[1])], 1)


class Record:
    """One stroke as the engine means to follow it, sampled every quarter of a nominal quad edge."""

    def __init__(self, stroke, h: float, source=None):
        self.kind = str(stroke.kind)
        self.closed = bool(stroke.closed)
        self.radius = float(stroke.radius)
        self.size_multiplier = float(getattr(stroke, 'size_multiplier', 1.0))
        raw = np.asarray(stroke.points, np.float64).reshape(-1, 3)
        given = getattr(stroke, 'normals', None)
        given = np.zeros_like(raw) if given is None or len(given) != len(raw) else np.asarray(given, np.float64)
        self.raw, self.length = raw, stroke_length(raw, self.closed)
        spacing = SAMPLE_SPACING * h

        def normals_of(points):
            walked = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(raw, axis=0), axis=1))])
            parameters = walked / self.length if self.length > 0 else walked
            n = _unit(_value_at(given, parameters, self.closed, _even_parameters(len(points), self.closed)))
            unknown = np.linalg.norm(n, axis=1) < .5
            if unknown.any() and source is not None:
                n[unknown] = nearest_face_normals(source[0], source[1], points[unknown])
            return n

        if self.kind == 'DENSITY':
            # Paint is not filtered: the size field of the core uses the points as they are.
            self.points = resample(raw, self.closed, spacing) if len(raw) > 1 else raw.copy()
            self.tangents = tangents(self.points, self.closed)
            self.normals = normals_of(self.points) if len(raw) > 1 else _unit(given)
            return
        # Positions and tangents of the strong filter: what the flow error is measured against.
        self.points = resample(low_pass(raw, self.closed, h, *STRONG_FILTER), self.closed, spacing)
        self.tangents = tangents(self.points, self.closed)
        self.normals = normals_of(self.points)
        if self.kind == 'LOOP':
            # Positions of the light filter, because the strong one shrinks small loops, with the tangents of the
            # strong filter at the same share of the length.
            self.loop_points = resample(low_pass(raw, self.closed, h, *LIGHT_FILTER), self.closed, spacing)
            self.loop_tangents = _unit(_value_at(self.tangents, _even_parameters(len(self.points), self.closed),
                                                 self.closed, _even_parameters(len(self.loop_points), self.closed)))


def intended_strokes(strokes, h: float, source=None) -> list:
    """A `Record` per stroke, in the given order. `source` = (vertices, triangles) of the input gives the normal
    where the stroke has none."""
    return [Record(stroke, h, source) for stroke in strokes]


def nearest_face_normals(vertices, triangles, points) -> np.ndarray:
    """Unit normal of the input triangle nearest to each point (by the nearest of the 8 closest centroids)."""
    v, t = np.asarray(vertices, np.float64), np.asarray(triangles, np.int64).reshape(-1, 3)
    points = np.asarray(points, np.float64).reshape(-1, 3)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    centres = (a + b + c) / 3
    out = np.zeros_like(points)
    for i, p in enumerate(points):
        near = np.argsort(((centres - p) ** 2).sum(1))[:8]
        best, best_d = near[0], math.inf
        for f in near:
            d = np.linalg.norm(_closest_on_triangle(p, a[f], b[f], c[f]) - p)
            if d < best_d:
                best, best_d = f, d
        out[i] = np.cross(b[best] - a[best], c[best] - a[best])
    return _unit(out)


def _closest_on_triangle(p, a, b, c) -> np.ndarray:
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = ab @ ap, ac @ ap
    if d1 <= 0 and d2 <= 0:
        return a
    bp = p - b
    d3, d4 = ab @ bp, ac @ bp
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return a + ab * (d1 / (d1 - d3)) if d1 != d3 else a
    cp = p - c
    d5, d6 = ab @ cp, ac @ cp
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return a + ac * (d2 / (d2 - d6)) if d2 != d6 else a
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
        s = (d4 - d3) + (d5 - d6)
        return b + (c - b) * ((d4 - d3) / s) if s else b
    s = va + vb + vc
    return a + ab * (vb / s) + ac * (vc / s) if s else a


# -- the result ------------------------------------------------------------------------------------------------------

class Result:
    """An output mesh with what the measurements need: unique edges, their middles, directions, lengths and normals."""

    def __init__(self, vertices, faces):
        self.vertices = v = np.asarray(vertices, np.float64).reshape(-1, 3)
        self.faces = [list(map(int, face)) for face in faces]
        sizes = np.array([len(face) for face in self.faces], np.int64)
        corners = np.fromiter((i for face in self.faces for i in face), np.int64, int(sizes.sum()))
        starts = np.concatenate([[0], np.cumsum(sizes)])[:-1]
        following = np.arange(len(corners)) + 1
        following[starts + sizes - 1] = starts                       # the corner after the last one is the first
        a, b = corners, corners[following]
        self.face_of_corner = np.repeat(np.arange(len(sizes)), sizes)
        # Newell's normal of every face, with the length of twice its area, summed into its vertices.
        cross = np.cross(v[a], v[b])
        face_normals = np.zeros((len(sizes), 3))
        np.add.at(face_normals, self.face_of_corner, cross)
        vertex_normals = np.zeros_like(v)
        np.add.at(vertex_normals, a, face_normals[self.face_of_corner])
        self.face_normals, self.vertex_normals = _unit(face_normals), _unit(vertex_normals)
        keep = a != b
        low, high = np.minimum(a, b)[keep], np.maximum(a, b)[keep]
        key = low * (len(v) + 1) + high
        unique, self.edge_of_corner, self.edge_use = np.unique(key, return_inverse=True, return_counts=True)
        self.edge_of_corner = self.edge_of_corner.ravel()
        self.half_edges = np.stack([a[keep], b[keep]], 1)            # directed, as the faces run
        self.edges = np.stack([unique // (len(v) + 1), unique % (len(v) + 1)], 1)
        ea, eb = v[self.edges[:, 0]], v[self.edges[:, 1]]
        self.middles = (ea + eb) / 2
        self.lengths = np.linalg.norm(eb - ea, axis=1)
        self.directions = _unit(eb - ea)
        self.edge_normals = _unit(self.vertex_normals[self.edges[:, 0]] + self.vertex_normals[self.edges[:, 1]])
        self.median_edge = float(np.median(self.lengths)) if len(self.lengths) else 0.0

    # counts ---------------------------------------------------------------------------------------------------------
    @property
    def face_count(self) -> int:
        return len(self.faces)

    @property
    def quad_count(self) -> int:
        return sum(1 for face in self.faces if len(face) == 4)

    @property
    def boundary_edges(self) -> int:
        return int((self.edge_use == 1).sum())

    @property
    def nonmanifold_edges(self) -> int:
        return int((self.edge_use > 2).sum())

    def irregular_vertices(self) -> int:
        """Interior vertices whose valence is not 4."""
        valence = np.bincount(self.edges.ravel(), minlength=len(self.vertices))
        on_boundary = np.zeros(len(self.vertices), bool)
        on_boundary[self.edges[self.edge_use == 1].ravel()] = True
        return int(((valence != 4) & (valence > 0) & ~on_boundary).sum())

    def boundary_loops(self) -> list:
        """Closed chains of boundary edges as lists of vertex indices. A vertex where two loops touch ends a chain."""
        open_edges = self.edges[self.edge_use == 1]
        neighbours: dict = {}
        for a, b in open_edges.tolist():
            neighbours.setdefault(a, []).append(b)
            neighbours.setdefault(b, []).append(a)
        loops, seen = [], set()
        for start in sorted(neighbours):
            if start in seen or len(neighbours[start]) != 2:
                continue
            loop, previous, at = [start], None, start
            while True:
                seen.add(at)
                options = [n for n in neighbours[at] if n != previous]
                if len(neighbours[at]) != 2 or not options:
                    loop = []
                    break
                previous, at = at, options[0]
                if at == start:
                    break
                if at in seen:
                    loop = []
                    break
                loop.append(at)
            if loop:
                loops.append(loop)
        return loops

    def components(self) -> np.ndarray:
        """Label of the connected component of every vertex (faces joined by shared vertices); -1 for loose ones."""
        parent = np.arange(len(self.vertices))

        def find(i):
            root = i
            while parent[root] != root:
                root = parent[root]
            while parent[i] != root:
                parent[i], i = root, parent[i]
            return root
        for a, b in self.edges.tolist():
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
        used = np.zeros(len(self.vertices), bool)
        used[self.edges.ravel()] = True
        roots = np.array([find(i) for i in range(len(self.vertices))])
        _, labels = np.unique(roots, return_inverse=True)
        labels = labels.ravel()
        labels[~used] = -1
        return labels

    def component_nearest(self, point) -> tuple:
        """(vertices, faces) of the connected component whose centre, the mean of its vertices, is nearest to
        `point`, with the vertices in their order in the mesh and the faces renumbered: equal results mean equal
        geometry and topology. The centre is what tells a part from the surface it is sunk into: the nearest vertex
        to the centre of an eyeball belongs to the lid."""
        labels = self.components()
        best, chosen = math.inf, np.zeros(len(self.vertices), bool)
        for label in np.unique(labels[labels >= 0]):
            members = labels == label
            distance = float(np.linalg.norm(self.vertices[members].mean(0) - np.asarray(point, np.float64)))
            if distance < best:
                best, chosen = distance, members
        index = np.cumsum(chosen) - 1
        faces = [[int(index[i]) for i in face] for face in self.faces if chosen[face[0]]]
        return self.vertices[chosen], faces

    def edges_near(self, centre, radius: float) -> np.ndarray:
        """Lengths of the edges whose middle is within `radius` of `centre`."""
        return self.lengths[np.linalg.norm(self.middles - np.asarray(centre, np.float64), axis=1) < radius]


def _nearest(queries: np.ndarray, points: np.ndarray) -> tuple:
    """Index of and distance to the nearest of `points` for every query."""
    index = np.zeros(len(queries), np.int64)
    distance = np.full(len(queries), math.inf)
    if not len(points):
        return index, distance
    step = max(1, _CHUNK // (3 * len(points)))
    for start in range(0, len(queries), step):
        d = ((queries[start:start + step, None, :] - points[None, :, :]) ** 2).sum(2)
        j = d.argmin(1)
        index[start:start + step] = j
        distance[start:start + step] = np.sqrt(d[np.arange(len(j)), j])
    return index, distance


# -- flow error ------------------------------------------------------------------------------------------------------

def flow_error(result: Result, records: list, index: int):
    """Length-weighted mean angle in degrees, 0 to 45, between the output edges that belong to record `index` and its
    tangent. None when fewer than four edges qualify, or when the record is no FLOW or LOOP stroke."""
    record = records[index]
    if record.kind not in ('FLOW', 'LOOP') or not len(record.points):
        return None
    lines = [(i, r) for i, r in enumerate(records) if r.kind in ('FLOW', 'LOOP') and len(r.points)]
    points = np.vstack([r.points for _, r in lines])
    owner = np.concatenate([np.full(len(r.points), i) for i, r in lines])
    tangent = np.vstack([r.tangents for _, r in lines])
    normal = np.vstack([r.normals for _, r in lines])
    # Only edges that can be within the radius are looked at closely.
    low, high = record.points.min(0) - record.radius, record.points.max(0) + record.radius
    inside = np.nonzero(((result.middles >= low) & (result.middles <= high)).all(1) & (result.lengths > 0))[0]
    if not len(inside):
        return None
    j, distance = _nearest(result.middles[inside], points)
    n, t, d = result.edge_normals[inside], tangent[j], result.directions[inside]
    known = np.linalg.norm(normal[j], axis=1) > .5
    ok = (owner[j] == index) & (distance < record.radius) & (np.linalg.norm(n, axis=1) > .5) \
        & (np.linalg.norm(t, axis=1) > .5)
    ok &= ~known | ((n * normal[j]).sum(1) > 0)                      # not the other side of a thin part
    ok &= np.abs((t * n).sum(1)) < .8
    if int(ok.sum()) < 4:
        return None
    n, t, d, weight = n[ok], t[ok], d[ok], result.lengths[inside][ok]
    along = _unit(t - n * (t * n).sum(1)[:, None])
    across = np.cross(n, along)
    angle = np.degrees(np.arctan2((d * across).sum(1), (d * along).sum(1))) % 90.0
    angle = np.minimum(angle, 90.0 - angle)
    return float((angle * weight).sum() / weight.sum())


# -- loop coverage ---------------------------------------------------------------------------------------------------

def loop_distances(result: Result, record: Record) -> np.ndarray:
    """For every sample of a LOOP record: distance to the nearest output edge that runs within 20 degrees of the
    stroke's tangent there, in median output edges. inf where there is none."""
    a, b = result.vertices[result.edges[:, 0]], result.vertices[result.edges[:, 1]]
    points, tangent = record.loop_points, record.loop_tangents
    reach = 2 * result.median_edge + (result.lengths.max() if len(result.lengths) else 0.0)
    near = ((result.middles >= points.min(0) - reach) & (result.middles <= points.max(0) + reach)).all(1)
    a, b, direction, length = a[near], b[near], result.directions[near], result.lengths[near]
    out = np.full(len(points), math.inf)
    if not len(a):
        return out
    step = max(1, _CHUNK // (3 * len(a)))
    aligned = math.cos(math.radians(20.0))
    for start in range(0, len(points), step):
        p, t = points[start:start + step, None, :], tangent[start:start + step, None, :]
        s = np.clip(((p - a[None]) * direction[None]).sum(2), 0.0, length[None])
        d = np.linalg.norm(a[None] + direction[None] * s[..., None] - p, axis=2)
        d[np.abs((direction[None] * t).sum(2)) <= aligned] = math.inf
        out[start:start + step] = d.min(1)
    return out / result.median_edge


def loop_coverage(result: Result, records: list, index: int):
    """Share of the stroke's samples that have an output edge within 0.15 median output edges and within 20 degrees
    of the tangent. None when the record is no LOOP stroke."""
    record = records[index]
    if record.kind != 'LOOP' or not len(record.loop_points) or not result.median_edge > 0:
        return None
    return float((loop_distances(result, record) < 0.15).mean())


# -- achieved size ---------------------------------------------------------------------------------------------------

def achieved_size(result: Result, records: list, index: int):
    """Median length of the edges closer than 0.7 radius to DENSITY record `index`, divided by the median of the edges
    farther than 1.3 radius from every density stroke. None when either set has fewer than eight edges."""
    record = records[index]
    if record.kind != 'DENSITY' or not len(record.points):
        return None
    alive = result.lengths > 0
    unpainted = alive.copy()
    for other in records:
        if other.kind == 'DENSITY' and len(other.points):
            _, distance = _nearest(result.middles, other.points)
            unpainted &= distance > 1.3 * other.radius
    j, distance = _nearest(result.middles, record.points)
    # Paint does not go through a thin part: an edge that faces away from the stroke is not painted by it.
    normal = record.normals[j]
    facing = (np.linalg.norm(normal, axis=1) < .5) | (np.linalg.norm(result.edge_normals, axis=1) < .5) \
        | ((normal * result.edge_normals).sum(1) > 0)
    painted = alive & (distance < 0.7 * record.radius) & facing
    if int(painted.sum()) < 8 or int(unpainted.sum()) < 8:
        return None
    return float(np.median(result.lengths[painted]) / np.median(result.lengths[unpainted]))


# -- status ----------------------------------------------------------------------------------------------------------

def status(kind: str, value, size_multiplier: float = 1.0) -> str:
    """The stroke status of the table in section 7.3 for a measured value (None counts as not followed)."""
    if kind == 'FLOW':
        return 'not_followed' if value is None else 'followed' if value <= 15.0 else 'partly' if value <= 20.0 \
            else 'not_followed'
    if kind == 'LOOP':
        return 'not_followed' if value is None else 'followed' if value >= 0.85 else 'partly' if value >= 0.60 \
            else 'not_followed'
    if kind == 'DENSITY':
        m = size_multiplier
        if m == 1.0:
            return 'followed'
        if value is None:
            return 'not_followed'
        if m < 1.0:
            return 'followed' if value <= 1.35 * m else 'partly' if value <= 1.7 * m else 'not_followed'
        return 'followed' if value >= 0.75 * m else 'partly' if value >= 0.6 * m else 'not_followed'
    raise ValueError(f'no status for stroke kind {kind!r}')
