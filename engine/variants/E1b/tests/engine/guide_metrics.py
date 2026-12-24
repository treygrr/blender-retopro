# SPDX-License-Identifier: MIT
"""The stroke measurements of ENGINE_CONTRACT section 7.3, numpy only.

    flow error      degrees between output edges and the stroke, per FLOW or LOOP record
    loop coverage   share of a stroke that has an output edge lying on it
    achieved size   edge length inside a painted area over the edge length outside all of them

Strokes are measured against their low-passed copies, made with the filter of the same section. A stroke here is
any object with `kind` ('FLOW', 'LOOP', 'DENSITY'), `closed`, `radius` (in the units of the mesh), `points` and
`normals` (zero rows where unknown). `h` is the nominal quad edge, sqrt(area of the input / target quad count).
"""
from __future__ import annotations

import math

import numpy as np

STRONG = (2, 16)        # rounds, passes: tangents
LIGHT = (1, 6)          # positions of loops


# -- polylines --------------------------------------------------------------------------------------------------------

def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float64)
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.divide(v, length, out=np.zeros_like(v), where=length > 1e-300)


def polyline_length(points: np.ndarray, closed: bool) -> float:
    p = np.asarray(points, np.float64)
    if len(p) < 2:
        return 0.0
    q = np.vstack([p, p[:1]]) if closed else p
    return float(np.linalg.norm(np.diff(q, axis=0), axis=1).sum())


def resample(points, closed: bool, spacing: float, normals=None):
    """Evenly spaced samples about `spacing` apart. The first point stays, and the last one of an open stroke."""
    p = np.asarray(points, np.float64)
    nrm = None if normals is None else np.asarray(normals, np.float64)
    if len(p) < 2 or not spacing > 0:
        return p.copy(), (None if nrm is None else nrm.copy())
    q = np.vstack([p, p[:1]]) if closed else p
    arc = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))])
    length = arc[-1]
    if not length > 0:
        return p.copy(), (None if nrm is None else nrm.copy())
    pieces = max(1, int(math.floor(length / spacing + 0.5)))
    count = pieces if closed else pieces + 1
    s = length * np.arange(count) / pieces
    out = np.stack([np.interp(s, arc, q[:, k]) for k in range(3)], 1)
    out[0] = p[0]
    if not closed:
        out[-1] = p[-1]
    if nrm is None:
        return out, None
    qn = np.vstack([nrm, nrm[:1]]) if closed else nrm
    return out, _unit(np.stack([np.interp(s, arc, qn[:, k]) for k in range(3)], 1))


def stroke_filter(points, closed: bool, h: float, rounds: int, passes: int, normals=None):
    """One round = resample evenly at h / 4, then `passes` passes of [1/4, 1/2, 1/4]. Closed strokes wrap, the ends
    of open strokes stay. A stroke with fewer than 5 samples is left as it is."""
    p = np.asarray(points, np.float64).copy()
    nrm = None if normals is None else np.asarray(normals, np.float64).copy()
    if not h > 0:
        return p, nrm

    def smooth(q):
        for _ in range(passes):
            if closed:
                q = .25 * np.roll(q, 1, 0) + .5 * q + .25 * np.roll(q, -1, 0)
            else:
                r = q.copy()
                r[1:-1] = .25 * q[:-2] + .5 * q[1:-1] + .25 * q[2:]
                q = r
        return q

    for _ in range(rounds):
        q, qn = resample(p, closed, h / 4.0, nrm)
        if len(q) < 5:
            return p, nrm
        p = smooth(q)
        if qn is not None:
            nrm = _unit(smooth(qn))
    return p, nrm


def tangents(points, closed: bool) -> np.ndarray:
    p = np.asarray(points, np.float64)
    if len(p) < 2:
        return np.zeros_like(p)
    if closed:
        t = np.roll(p, -1, 0) - np.roll(p, 1, 0)
    else:
        t = np.empty_like(p)
        t[1:-1] = p[2:] - p[:-2]
        t[0] = p[1] - p[0]
        t[-1] = p[-1] - p[-2]
    return _unit(t)


def _segments(points: np.ndarray, closed: bool):
    p = np.asarray(points, np.float64)
    if len(p) == 1:
        return p, p
    if closed:
        return p, np.roll(p, -1, 0)
    return p[:-1], p[1:]


def nearest_on_polyline(query, points, closed: bool, chunk: int = 2048):
    """For every query point: distance to the polyline and the index of the nearer end of the nearest segment."""
    q = np.asarray(query, np.float64)
    a, b = _segments(points, closed)
    count = len(np.asarray(points))
    d = b - a
    dd = np.maximum((d * d).sum(1), 1e-300)
    distance = np.empty(len(q))
    index = np.empty(len(q), np.int64)
    for start in range(0, len(q), chunk):
        part = q[start:start + chunk]
        t = np.clip(((part[:, None, :] - a[None]) * d[None]).sum(2) / dd[None], 0.0, 1.0)
        closest = a[None] + t[..., None] * d[None]
        dist = np.linalg.norm(part[:, None, :] - closest, axis=2)
        best = dist.argmin(1)
        rows = np.arange(len(part))
        distance[start:start + chunk] = dist[rows, best]
        index[start:start + chunk] = (best + (t[rows, best] > .5)) % max(count, 1)
    return distance, index


# -- the output mesh ---------------------------------------------------------------------------------------------------

class Mesh:
    """Vertices, polygon faces, unique edges and area-weighted vertex normals."""

    def __init__(self, vertices, faces):
        self.vertices = np.asarray(vertices, np.float64).reshape(-1, 3)
        self.faces = [np.asarray(f, np.int64) for f in faces]
        pairs = []
        normals = np.zeros_like(self.vertices)
        for f in self.faces:
            pairs.append(np.stack([f, np.roll(f, -1)], 1))
            p = self.vertices[f]
            # Newell: twice the area times the normal of a polygon
            n = np.cross(p, np.roll(p, -1, 0)).sum(0)
            np.add.at(normals, f, n)
        self.vertex_normals = _unit(normals)
        if pairs:
            e = np.sort(np.concatenate(pairs), 1)
            self.edges, self.edge_faces = np.unique(e, axis=0, return_counts=True)
        else:
            self.edges, self.edge_faces = np.zeros((0, 2), np.int64), np.zeros(0, np.int64)
        a, b = self.vertices[self.edges[:, 0]], self.vertices[self.edges[:, 1]]
        self.edge_vectors = b - a
        self.edge_lengths = np.linalg.norm(self.edge_vectors, axis=1)
        self.edge_midpoints = .5 * (a + b)
        self.edge_normals = _unit(self.vertex_normals[self.edges[:, 0]] + self.vertex_normals[self.edges[:, 1]])

    @property
    def median_edge(self) -> float:
        return float(np.median(self.edge_lengths)) if len(self.edge_lengths) else 0.0

    @property
    def boundary_edges(self) -> int:
        return int((self.edge_faces == 1).sum())

    @property
    def non_manifold_edges(self) -> int:
        return int((self.edge_faces > 2).sum())


def read_obj(path: str) -> Mesh:
    vertices, faces = [], []
    with open(path) as handle:
        for line in handle:
            if line.startswith('v '):
                vertices.append([float(x) for x in line.split()[1:4]])
            elif line.startswith('f '):
                faces.append([int(x.split('/')[0]) - 1 for x in line.split()[1:]])
    return Mesh(vertices, faces)


# -- measurements -----------------------------------------------------------------------------------------------------

def _kind(stroke) -> str:
    return str(stroke.kind).upper()


def _normals(stroke):
    n = None if getattr(stroke, 'normals', None) is None else np.asarray(stroke.normals, np.float64)
    if n is None or len(n) != len(stroke.points):
        return None
    return n


def flow_errors(mesh: Mesh, strokes, h: float) -> list:
    """Per record: the flow error in degrees for FLOW and LOOP, None where it does not apply or fewer than 4 edges
    qualify. Positions and tangents of the strong filter."""
    guides = []
    for i, stroke in enumerate(strokes):
        if _kind(stroke) not in ('FLOW', 'LOOP') or len(stroke.points) < 2:
            continue
        p, n = stroke_filter(stroke.points, stroke.closed, h, *STRONG, normals=_normals(stroke))
        guides.append((i, p, n, tangents(p, stroke.closed), float(stroke.radius), bool(stroke.closed)))
    result = [None] * len(strokes)
    if not guides or not len(mesh.edges):
        return result
    distance = np.empty((len(guides), len(mesh.edges)))
    nearest = np.empty((len(guides), len(mesh.edges)), np.int64)
    for k, (_, p, _, _, _, closed) in enumerate(guides):
        distance[k], nearest[k] = nearest_on_polyline(mesh.edge_midpoints, p, closed)
    owner = distance.argmin(0)
    for k, (i, p, n, t, radius, _) in enumerate(guides):
        chosen = (owner == k) & (distance[k] < radius)
        sample = nearest[k]
        tangent = t[sample]
        normal = mesh.edge_normals
        if n is not None:
            # The side of the surface: unknown normals (zero rows) do not reject.
            chosen &= (n[sample] * normal).sum(1) >= np.where(np.linalg.norm(n[sample], axis=1) > 0, 1e-12, 0.0)
        chosen &= np.abs((tangent * normal).sum(1)) < .8
        chosen &= mesh.edge_lengths > 0
        if chosen.sum() < 4:
            continue
        nrm = normal[chosen]
        e = mesh.edge_vectors[chosen]
        e = _unit(e - nrm * (e * nrm).sum(1, keepdims=True))
        s = tangent[chosen]
        s = _unit(s - nrm * (s * nrm).sum(1, keepdims=True))
        angle = np.degrees(np.arccos(np.clip(np.abs((e * s).sum(1)), 0.0, 1.0)))     # 0..90
        angle = np.minimum(angle, 90.0 - angle)                                       # folded into 0..45
        result[i] = float(np.average(angle, weights=mesh.edge_lengths[chosen]))
    return result


def loop_coverage(mesh: Mesh, stroke, h: float, detail: bool = False):
    """The share of the samples of a stroke, one every quarter of a nominal quad edge, that have an output edge
    within 0.15 median output edges and within 20 degrees of the tangent. Positions of the light filter, tangents
    of the strong filter at the same normalised arc length."""
    if len(stroke.points) < 2 or not len(mesh.edges):
        return (0.0, None) if detail else 0.0
    closed = bool(stroke.closed)
    light, _ = stroke_filter(stroke.points, closed, h, *LIGHT)
    strong, _ = stroke_filter(stroke.points, closed, h, *STRONG)
    samples, _ = resample(light, closed, h / 4.0)
    strong_tangents = tangents(strong, closed)

    def arcs(p):
        q = np.vstack([p, p[:1]]) if closed else p
        a = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))])
        return a[:len(p)], a[-1]

    sample_arc, sample_length = arcs(samples)
    strong_arc, strong_length = arcs(strong)
    if not sample_length > 0 or not strong_length > 0:
        return (0.0, None) if detail else 0.0
    at = sample_arc / sample_length * strong_length
    index = np.clip(np.searchsorted(strong_arc, at, side='right') - 1, 0, len(strong) - 1)
    # the nearer of the two samples around that arc length
    following = (index + 1) % len(strong) if closed else np.minimum(index + 1, len(strong) - 1)
    following_arc = np.where(following > index, strong_arc[following], strong_length)
    index = np.where(following_arc - at < at - strong_arc[index], following, index)
    tangent = strong_tangents[index]

    limit = .15 * mesh.median_edge
    cosine = math.cos(math.radians(20.0))
    a = mesh.vertices[mesh.edges[:, 0]]
    d = mesh.edge_vectors
    dd = np.maximum((d * d).sum(1), 1e-300)
    direction = _unit(d)
    # only edges near the stroke can count
    lower, upper = samples.min(0) - limit, samples.max(0) + limit
    near = ((np.maximum(a, a + d) >= lower) & (np.minimum(a, a + d) <= upper)).all(1)
    a, d, dd, direction = a[near], d[near], dd[near], direction[near]
    covered = np.zeros(len(samples), bool)
    if len(a):
        for start in range(0, len(samples), 512):
            part = samples[start:start + 512]
            t = np.clip(((part[:, None, :] - a[None]) * d[None]).sum(2) / dd[None], 0.0, 1.0)
            dist = np.linalg.norm(part[:, None, :] - (a[None] + t[..., None] * d[None]), axis=2)
            along = np.abs((tangent[start:start + 512, None, :] * direction[None]).sum(2)) >= cosine
            covered[start:start + 512] = ((dist <= limit) & along).any(1)
    value = float(covered.mean()) if len(covered) else 0.0
    return (value, covered) if detail else value


def achieved_sizes(mesh: Mesh, strokes) -> list:
    """Per record: for DENSITY, the median length of the edges closer than 0.7 radius to the stroke over the median
    of the edges farther than 1.3 radius from every density stroke. None where it does not apply, or where either
    set has fewer than 8 edges."""
    painted = [(i, s) for i, s in enumerate(strokes) if _kind(s) == 'DENSITY' and len(s.points) >= 1]
    result = [None] * len(strokes)
    if not painted or not len(mesh.edges):
        return result
    outside = np.ones(len(mesh.edges), bool)
    inside = {}
    for i, stroke in painted:
        distance, _ = nearest_on_polyline(mesh.edge_midpoints, np.asarray(stroke.points, np.float64), False)
        outside &= distance > 1.3 * float(stroke.radius)
        inside[i] = distance < .7 * float(stroke.radius)
    if outside.sum() < 8:
        return result
    reference = float(np.median(mesh.edge_lengths[outside]))
    for i, _ in painted:
        if inside[i].sum() >= 8 and reference > 0:
            result[i] = float(np.median(mesh.edge_lengths[inside[i]])) / reference
    return result


def status(kind: str, value, multiplier: float = 1.0) -> str:
    """`followed`, `partly` or `not_followed`, by the table of section 7.3."""
    kind = kind.upper()
    if value is None:
        return 'not_followed'
    if kind == 'FLOW':
        return 'followed' if value <= 15 else 'partly' if value <= 20 else 'not_followed'
    if kind == 'LOOP':
        return 'followed' if value >= .85 else 'partly' if value >= .60 else 'not_followed'
    if multiplier < 1:
        return 'followed' if value <= 1.35 * multiplier else 'partly' if value <= 1.7 * multiplier else 'not_followed'
    return 'followed' if value >= .75 * multiplier else 'partly' if value >= .6 * multiplier else 'not_followed'
