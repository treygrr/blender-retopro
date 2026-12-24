# SPDX-License-Identifier: GPL-3.0-or-later
"""QuadriFlow job in a child Blender: ENGINE_CONTRACT section 13.2.

Blender's own remesher, for systems without the native engine. It ignores guide strokes and is not repeatable.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap  # noqa: E402,F401  puts a stub package named "retopro" into sys.modules

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

from retopro.core import exchange, mesh_bridge, worker_util  # noqa: E402
from retopro.core.worker_util import EXIT_REJECTED, EXIT_USAGE, WorkerFail  # noqa: E402

EXIT_EMPTY = 1
SHORTEST_EDGE = 1e-3        # QuadriFlow calls a mesh "not manifold" when an edge is shorter than about 1e-4
SAMPLES = 20000             # contract section 7.3
MIN_COVERAGE = 0.9
LOW_COVERAGE = 0.97
LOST_LIMIT = 20             # the report lists at most this many lost parts
LOST_PART = 0.5             # a loose part with less coverage than this is lost, contract section 7.4
PART_SAMPLES = 16           # triangles of a loose part that are asked when it has too few of the samples
MIRROR_SAMPLES = 4000       # samples that measure the asymmetry of the input
ON_PLANE = 0.25             # share of an edge, contract section 10
RIM_SHIFT = 2.5             # edges by which QuadriFlow may round off an opening [measured: up to 1.8]


# --------------------------------------------------------------------------------------------- mesh analysis

def _edges(corners: np.ndarray, offsets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Start and end vertex of every face side."""
    following = np.arange(len(corners)) + 1
    following[offsets[1:] - 1] = offsets[:-1]
    return corners.astype(np.int64), corners[following].astype(np.int64)


def _undirected(a: np.ndarray, b: np.ndarray, nv: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each edge once (low vertex, high vertex) and how many faces use it."""
    keys, uses = np.unique(np.minimum(a, b) * nv + np.maximum(a, b), return_counts=True)
    return keys // nv, keys % nv, uses


def _labels(nv: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For every vertex the smallest vertex of its connected part."""
    label = np.arange(nv)
    while True:
        la, lb = label[a], label[b]
        split = la != lb
        if not split.any():
            return label
        np.minimum.at(label, np.maximum(la[split], lb[split]), np.minimum(la[split], lb[split]))
        while not np.array_equal(label, label[label]):
            label = label[label]


def _groups(nv: int, a: np.ndarray, b: np.ndarray, used: np.ndarray) -> int:
    """Number of connected parts among the vertices in `used`."""
    return int(np.unique(_labels(nv, a, b)[used]).size)


def _topology(co: np.ndarray, corners: np.ndarray, offsets: np.ndarray) -> dict:
    a, b = _edges(corners, offsets)
    lo, hi, uses = _undirected(a, b, len(co))
    used = np.zeros(len(co), bool)
    used[corners] = True
    rim = uses == 1
    on_rim = np.zeros(len(co), bool)
    on_rim[lo[rim]] = on_rim[hi[rim]] = True
    valence = np.bincount(lo, minlength=len(co)) + np.bincount(hi, minlength=len(co))
    return {'irregular_vertices': int((used & ~on_rim & (valence != 4)).sum()), 'boundary_edges': int(rim.sum()),
            'boundary_loops': _groups(len(co), lo[rim], hi[rim], on_rim), 'nonmanifold_edges': int((uses > 2).sum()),
            'islands': _groups(len(co), lo, hi, used),
            'median_edge': float(np.median(np.linalg.norm(co[lo].astype(np.float64) - co[hi], axis=1)))}


def _fan_triangles(corners: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    sizes = np.diff(offsets)
    parts = []
    for size in np.unique(sizes):
        first = offsets[:-1][sizes == size]
        for k in range(1, size - 1):
            parts.append(np.stack([corners[first], corners[first + k], corners[first + k + 1]], 1))
    return np.concatenate(parts)


class Source:
    """The input with its loose parts and the sample points of contract section 7.3."""

    def __init__(self, co: np.ndarray, tris: np.ndarray) -> None:
        self.co, self.tris = co, tris
        p = co[tris].astype(np.float64)
        cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        doubled = np.linalg.norm(cross, axis=1)
        rng = np.random.default_rng(1)
        face = np.minimum(np.searchsorted(np.cumsum(doubled) / doubled.sum(), rng.random(SAMPLES)), len(tris) - 1)
        u, v = rng.random((2, SAMPLES))
        fold = u + v > 1.0
        u[fold], v[fold] = 1.0 - u[fold], 1.0 - v[fold]
        q = p[face]
        self.points = q[:, 0] + u[:, None] * (q[:, 1] - q[:, 0]) + v[:, None] * (q[:, 2] - q[:, 0])
        self.normals = cross[face] / np.maximum(doubled[face], 1e-300)[:, None]
        self.centres, self.face_normals = p.mean(1), cross / np.maximum(doubled, 1e-300)[:, None]
        # Loose parts: every triangle and every sample knows its own, and each part its size.
        corners = tris.ravel().astype(np.int64)
        following = corners.reshape(-1, 3)[:, (1, 2, 0)].ravel()
        label = _labels(len(co), corners, following)[tris[:, 0]]
        _, self.part = np.unique(label, return_inverse=True)        # per triangle, 0 to parts - 1
        self.parts = int(self.part.max()) + 1
        self.sample_part = self.part[face]
        self.part_area = np.bincount(self.part, doubled / 2.0, self.parts)
        self.diagonal = float(np.linalg.norm(np.ptp(co.astype(np.float64), axis=0)))
        low, high = np.full((self.parts, 3), np.inf), np.full((self.parts, 3), -np.inf)
        for corner in range(3):
            np.minimum.at(low, self.part, p[:, corner])
            np.maximum.at(high, self.part, p[:, corner])
        self.part_low, self.part_high = low, high
        self.part_diagonal = np.linalg.norm(high - low, axis=1)


def _covered(tree, points, normals, reach) -> np.ndarray:
    """For each point whether an output face lies within its reach and looks the same way."""
    found = np.zeros(len(points), bool)
    for i, (point, normal, limit) in enumerate(zip(points.tolist(), normals.tolist(), reach.tolist())):
        def faces_same_way(hit) -> bool:
            return hit[1] is not None and sum(m * n for m, n in zip(hit[1], normal)) > 0.0
        # The nearest face of a thin part can be its other side, so look further before giving up.
        found[i] = faces_same_way(tree.find_nearest(point, limit)) or any(map(faces_same_way,
                                                                               tree.find_nearest_range(point, limit)))
    return found


def _coverage(source: Source, out_co, out_tris, median_edge: float) -> tuple[float, list[dict]]:
    """Share of the input surface that has an output face nearby with a similar normal, and the loose parts of the
    input of which less than half is covered (contract sections 7.3 and 7.4). The distance is taken per loose part:
    the larger of the output's median edge and 1% of the part's own diagonal."""
    tree = BVHTree.FromPolygons(out_co.tolist(), out_tris.tolist(), all_triangles=True)
    reach = np.maximum(median_edge, 0.01 * source.part_diagonal)
    covered = _covered(tree, source.points, source.normals, reach[source.sample_part])
    ratio = float(covered.sum() / SAMPLES)
    lost = []
    if source.parts > 1:
        samples = np.bincount(source.sample_part, minlength=source.parts)
        hits = np.bincount(source.sample_part, covered, source.parts)
        total = float(source.part_area.sum())
        for part in range(source.parts):
            share = hits[part] / samples[part] if samples[part] else 0.0
            if samples[part] < PART_SAMPLES:
                # A small part gets few of the samples or none, so some of its own triangles are asked.
                faces = np.flatnonzero(source.part == part)
                faces = faces[np.linspace(0, len(faces) - 1, min(len(faces), PART_SAMPLES)).round().astype(np.int64)]
                share = float(_covered(tree, source.centres[faces], source.face_normals[faces],
                                       np.full(len(faces), reach[part])).mean())
            if share < LOST_PART:
                centre = (source.part_low[part] + source.part_high[part]) / 2.0
                lost.append({'center': [round(float(x), 6) for x in centre],
                             'area_ratio': float(source.part_area[part] / total), 'coverage': float(share)})
    lost.sort(key=lambda entry: -entry['area_ratio'])
    return ratio, lost


def _mirror_misfit(source: Source, plane, limit: float) -> tuple[float, bool]:
    """`symmetry.asymmetry` of contract section 7.2 (mean distance of mirrored input samples from the input, over the
    diagonal), and whether a loose part has most of its mirror image farther than `limit` from the input: a part
    that exists on one side only (contract 7.4, `asymmetric_source` (c))."""
    normal = np.array(plane[:3], np.float64)
    length = np.linalg.norm(normal)
    normal, distance = normal / length, plane[3] / length
    tree = BVHTree.FromPolygons(source.co.tolist(), source.tris.tolist(), all_triangles=True)

    def away(points: np.ndarray) -> np.ndarray:
        mirrored = points - 2.0 * (points @ normal - distance)[:, None] * normal
        return np.array([tree.find_nearest(point)[3] for point in mirrored.tolist()])

    asymmetry = float(away(source.points[:MIRROR_SAMPLES]).mean() / max(source.diagonal, 1e-300))
    lonely = False
    for part in range(source.parts if source.parts > 1 else 0):
        faces = np.flatnonzero(source.part == part)
        faces = faces[np.linspace(0, len(faces) - 1, min(len(faces), PART_SAMPLES)).round().astype(np.int64)]
        if (away(source.centres[faces]) > limit).mean() > 0.5:
            lonely = True
            break
    return asymmetry, lonely


def _loops(co: np.ndarray, corners: np.ndarray, offsets: np.ndarray):
    """The boundary: both ends of every edge with one face, and for each such edge its loop."""
    lo, hi, uses = _undirected(*_edges(corners, offsets), len(co))
    lo, hi = lo[uses == 1], hi[uses == 1]
    return lo, hi, _labels(len(co), lo, hi)[lo]


def _to_segments(points: np.ndarray, start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """Distance of every point to every segment, (points, segments)."""
    along = end - start
    length = np.maximum((along ** 2).sum(1), 1e-300)
    rows = max(1, 2_000_000 // max(len(start), 1))          # some points at a time: the table can be large
    parts = []
    for first in range(0, len(points), rows):
        some = points[first:first + rows]
        t = np.clip(((some[:, None] - start[None]) * along[None]).sum(2) / length[None], 0.0, 1.0)
        parts.append(np.linalg.norm(start[None] + t[..., None] * along[None] - some[:, None], axis=2))
    return np.concatenate(parts) if parts else np.zeros((0, len(start)))


def _openings(source, result, median_edge: float) -> tuple[int, int]:
    """(new, closed): boundary loops of the result that are openings which the input does not have, by the rule of
    contract section 7.4, and boundary loops of the input that have no boundary of the result near them any more.
    Both meshes are (vertices, corners, offsets) in one space."""
    co, lo, hi, loop = result[0].astype(np.float64), *_loops(*result)
    in_co, in_lo, in_hi, opening = source[0].astype(np.float64), *_loops(*source)
    names = np.unique(loop)
    if not len(in_lo):
        return len(names), 0
    start, end = in_co[in_lo], in_co[in_hi]
    new, owned = 0, {}
    for name in names:
        edges = loop == name
        points = co[np.unique(np.concatenate([lo[edges], hi[edges]]))]
        reach = 1.5 * max(median_edge, float(np.linalg.norm(co[lo[edges]] - co[hi[edges]], axis=1).mean()))
        distance = _to_segments(points, start, end)
        near = distance.min(1) <= reach
        if 2 * near.sum() < len(points):
            new += 1
            continue
        which, votes = np.unique(opening[distance.argmin(1)[near]], return_counts=True)
        owned[int(which[votes.argmax()])] = owned.get(int(which[votes.argmax()]), 0) + 1
    new += sum(count - 1 for count in owned.values())
    # An opening is closed when no boundary edge of the result is left within the distance by which QuadriFlow
    # rounds off a rim. Its own vertices are asked, a spread of them for a long rim.
    closed = 0
    for name in np.unique(opening):
        points = in_co[np.unique(in_lo[opening == name])]
        points = points[np.linspace(0, len(points) - 1, min(len(points), 64)).round().astype(np.int64)]
        if not len(lo) or _to_segments(points, co[lo], co[hi]).min() > RIM_SHIFT * median_edge:
            closed += 1
    return new, closed


# --------------------------------------------------------------------------------------------- input

def _read_input(path: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    co, corners, offsets = exchange.read_mesh(path)

    def reject(code: str, message: str) -> WorkerFail:
        return WorkerFail(code, EXIT_REJECTED, message)

    if len(offsets) < 2:
        raise reject('no_faces', "The mesh has no faces")
    if (np.diff(offsets) != 3).any():
        raise reject('not_triangles', "The mesh has faces that are not triangles")
    if corners.min() < 0 or corners.max() >= len(co):
        raise reject('bad_index', "A face uses a vertex that does not exist")
    if not np.isfinite(co).all():
        raise reject('non_finite', "The mesh has invalid coordinates")
    used, corners = np.unique(corners, return_inverse=True)         # loose vertices are of no use here
    return co[used], corners.ravel().astype(np.int32), offsets


def _check_job(job: dict) -> None:
    plane = job.get('symmetry_plane')
    good = (all(isinstance(job.get(k), str) and job[k] for k in ('input', 'output'))
            and isinstance(job.get('target_quads'), int) and job['target_quads'] > 0
            and isinstance(job.get('seed', 0), int))
    if good and plane is not None:
        good = (isinstance(plane, list) and len(plane) == 4
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in plane)
                and abs(math.hypot(*plane[:3]) - 1.0) < 1e-3)
    if not good:
        raise WorkerFail('usage', EXIT_USAGE, "The job file has a missing or wrong value")


def _frame(co: np.ndarray, plane) -> tuple[np.ndarray, np.ndarray]:
    """Rotation (rows are the local axes) and origin of the space in which QuadriFlow works.

    QuadriFlow mirrors across X = 0 and keeps the side with negative X [measured in 5.3.1], so the side of the plane
    that has to be kept, the one the normal points to, goes there.
    """
    centre = (co.min(0).astype(np.float64) + co.max(0)) / 2.0
    if plane is None:
        return np.eye(3), centre
    normal = np.array(plane[:3], np.float64)
    length = np.linalg.norm(normal)
    normal, distance = normal / length, plane[3] / length
    side = np.cross(np.eye(3)[np.abs(normal).argmin()], normal)
    side /= np.linalg.norm(side)
    return np.stack([-normal, side, np.cross(-normal, side)]), centre - (centre @ normal - distance) * normal


def _edge_lengths(co: np.ndarray, corners: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    a, b = _edges(corners, offsets)
    return np.linalg.norm(co[a] - co[b], axis=1)


def _zero_edges() -> WorkerFail:
    return WorkerFail('not_manifold', EXIT_REJECTED, "The mesh has edges without length. Use Fix in step 1")


# --------------------------------------------------------------------------------------------- solving

def _solve(local: np.ndarray, corners, offsets, job: dict, symmetric: bool):
    """Run QuadriFlow. Returns vertices, corners and offsets in the space of `local`, or None when it refused."""
    lengths = _edge_lengths(local, corners, offsets)
    shortest = float(lengths.min())
    if symmetric:
        # Blender cuts at the plane. A vertex just beside it would leave a tiny edge there, so put it on the plane.
        near = min(1e-3 * float(np.median(lengths)), 0.25 * shortest)
        local = local.copy()
        local[np.abs(local[:, 0]) < near, 0] = 0.0
        shortest = min(near, float(_edge_lengths(local, corners, offsets).min()))
    scale = max(1.0, SHORTEST_EDGE / shortest)
    me = mesh_bridge.build_mesh("in", local * scale, corners, offsets, Matrix.Identity(4))
    me.use_mirror_x = symmetric             # use_mesh_symmetry alone does nothing: it reads the axes from here
    ob = bpy.data.objects.new("in", me)
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    before = len(me.polygons)
    try:
        result = bpy.ops.object.quadriflow_remesh(
            mode='FACES', target_faces=job['target_quads'], seed=job.get('seed', 0), use_mesh_symmetry=symmetric,
            use_preserve_sharp=bool(job.get('preserve_sharp', False)),
            use_preserve_boundary=bool(job.get('preserve_boundary', True)))
    except RuntimeError as ex:
        print(ex)
        result = {'CANCELLED'}
    me = ob.data
    if not len(me.polygons):
        raise WorkerFail('empty_result', EXIT_EMPTY, "QuadriFlow produced no faces")
    sizes = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get('loop_total', sizes)
    if 'FINISHED' not in result or (len(sizes) == before and (sizes == 3).all()):       # the mesh is still the input
        bpy.data.objects.remove(ob)
        return None
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get('co', co)
    out_corners = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get('vertex_index', out_corners)
    bpy.data.objects.remove(ob)
    return co.reshape(-1, 3).astype(np.float64) / scale, out_corners, np.append(0, np.cumsum(sizes)).astype(np.int32)


def _join_halves(co: np.ndarray, corners: np.ndarray, offsets: np.ndarray):
    """One connected mesh out of the two halves. Blender leaves a crack along the plane [measured in 5.3.1].

    Takes the kept half, puts its cut exactly on the plane and mirrors it with shared vertices.
    """
    sizes = np.diff(offsets)
    face = np.repeat(np.arange(len(sizes)), sizes)
    kept = np.bincount(face, co[corners, 0]) / sizes < 0.0
    corners, sizes = corners[kept[face]], sizes[kept]
    if not len(sizes):
        return None
    used, corners = np.unique(corners, return_inverse=True)
    co, corners = co[used].copy(), corners.ravel()
    offsets = np.append(0, np.cumsum(sizes))
    a, b = _edges(corners, offsets)
    lo, hi, uses = _undirected(a, b, len(co))
    limit = ON_PLANE * float(np.median(np.linalg.norm(co[lo] - co[hi], axis=1)))
    cut = np.zeros(len(co), bool)
    cut[lo[uses == 1]] = cut[hi[uses == 1]] = True
    cut &= np.abs(co[:, 0]) < limit
    co[cut, 0] = 0.0
    twin = np.where(cut, np.arange(len(co)), len(co) + np.cumsum(~cut) - 1)
    face = np.repeat(np.arange(len(sizes)), sizes)
    backwards = corners[offsets[face] + offsets[face + 1] - 1 - np.arange(len(corners))]
    return (np.concatenate([co, co[~cut] * (-1.0, 1.0, 1.0)]),
            np.concatenate([corners, twin[backwards]]).astype(np.int32),
            np.append(offsets, offsets[-1] + offsets[1:]).astype(np.int32))


def _rim(co: np.ndarray, corners: np.ndarray, offsets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """End points of all edges with only one face."""
    lo, hi, uses = _undirected(*_edges(corners, offsets), len(co))
    return co[lo[uses == 1]], co[hi[uses == 1]]


def _has_open_seam(result, source) -> bool:
    """True when the two joined halves have an open edge that the source does not explain.

    A closed source explains none. A bowl can get a slit along the plane, up to 5 quads deep [measured in 5.3.1], and
    still have one opening. An opening on the kept side appears twice, which is right. So for an open source only
    edges beside the plane count, away from its openings. Both meshes are (vertices, corners, offsets), plane X = 0.
    """
    a, b = _rim(*result)
    p, q = _rim(*source)
    if not len(a) or not len(p):
        return bool(len(a))
    edge = float(np.median(_edge_lengths(*result)))
    middle = (a + b) / 2.0
    along, length = q - p, np.maximum(((q - p) ** 2).sum(1), 1e-300)
    for m in middle[np.minimum(np.abs(a[:, 0]), np.abs(b[:, 0])) < 0.5 * edge]:
        t = np.clip(((m - p) * along).sum(1) / length, 0.0, 1.0)
        if np.linalg.norm(p + t[:, None] * along - m, axis=1).min() > RIM_SHIFT * edge:
            return True
    return False


def _refusal(corners: np.ndarray, offsets: np.ndarray, nv: int) -> WorkerFail:
    a, b = _edges(corners, offsets)
    if (_undirected(a, b, nv)[2] > 2).any():
        text = "Some edges have more than two faces. Use Fix in step 1"
    elif len(np.unique(a * nv + b)) != len(a):
        text = "Some faces are turned around. Use Fix in step 1"
    else:
        text = "QuadriFlow cannot use this mesh. Use Fix in step 1"
    return WorkerFail('not_manifold', EXIT_REJECTED, text)


# --------------------------------------------------------------------------------------------- job

def main(job: dict, out: worker_util.Out) -> None:
    _check_job(job)
    out.progress(0.02, "Reading the mesh")
    co, corners, offsets = _read_input(job['input'])
    tris = corners.reshape(-1, 3)
    area = exchange.surface_area(co, tris)
    if not area > 0.0:
        raise WorkerFail('zero_area', EXIT_REJECTED, "The surface has no area")
    if not _edge_lengths(co.astype(np.float64), corners, offsets).min() > 0.0:
        raise _zero_edges()
    if job.get('had_guides'):
        out.warn('guides_ignored', "QuadriFlow ignores guide strokes")
    source = _topology(co, corners, offsets)
    sampled = Source(co, tris)
    diagonal = sampled.diagonal

    plane, target = job.get('symmetry_plane'), job['target_quads']
    axes, origin = _frame(co, plane)
    local = (co - origin) @ axes.T

    def measured(result):
        """The result in world space, its topology, its triangles, its coverage and the lost loose parts."""
        out_co, out_corners, out_offsets = result
        out_co = (out_co @ axes + origin).astype(np.float32)
        shape, out_tris = _topology(out_co, out_corners, out_offsets), _fan_triangles(out_corners, out_offsets)
        return (out_co, out_corners, out_offsets, shape, out_tris,
                *_coverage(sampled, out_co, out_tris, shape['median_edge']))

    out.progress(0.1, "Solving with QuadriFlow")
    result = None
    # Contract section 11, step 6: a mesh that the plane does not cut is not mirrored. Its mirror image would be a
    # second, separate copy, surface that the source does not have. "Cut" is a vertex on each side, or an edge in the
    # plane (the open rim of a half model); the kept side is negative X here.
    cut = False
    if plane is not None and (local[:, 0] < 0.0).any():
        on_plane = np.abs(local[:, 0]) <= 1e-6 * diagonal
        cut = bool((local[:, 0] > 0.0).any() or (on_plane[tris].sum(1) >= 2).any())
    if cut:
        half = _solve(local, corners, offsets, job, True)
        result = _join_halves(*half) if half is not None else None
        if result is not None:
            open_seam = _has_open_seam(result, (local, corners, offsets))
            result = measured(result)
            # The same rule as in the engine, contract section 11: a mirrored half must be sound and fit the source.
            if open_seam or result[3]['nonmanifold_edges'] or result[5] < MIN_COVERAGE:
                result = None
    applied = result is not None
    if result is None:
        if plane is not None:
            out.progress(0.5, "Solving without symmetry")
        result = _solve(local, corners, offsets, job, False)
        if result is None:
            raise _refusal(corners, offsets, len(co))
        out.progress(0.9, "Measuring")
        result = measured(result)
        if plane is not None:
            out.warn('symmetry_failed', "The result is not symmetric")

    out_co, out_corners, out_offsets, shape, out_tris, ratio, lost = result
    sizes = np.diff(out_offsets)
    faces, quads = len(sizes), int((sizes == 4).sum())
    asymmetry = None
    if plane is not None:
        # As the engine measures it (contract 7.2 and 7.4): the mean hides a part that exists on one side only, which
        # is mirrored with the rest, so the loose parts are asked one by one as well.
        asymmetry, lonely = _mirror_misfit(sampled, plane, max(shape['median_edge'], 0.01 * diagonal))
        if asymmetry > 0.01 or lonely or not cut:
            out.warn('asymmetric_source', "The source is not symmetric; the mirrored side may not fit")
    if abs(faces / target - 1.0) > 0.15:
        out.warn('count_off_target', f"{faces} faces instead of {target}")
    if ratio < LOW_COVERAGE:
        out.warn('low_coverage', f"{100.0 * (1.0 - ratio):.0f}% of the source is not covered")
    if lost:
        out.warn('islands_lost', "1 part of the source is missing" if len(lost) == 1
                 else f"{len(lost)} parts of the source are missing")
    new, closed = _openings((co, corners, offsets), (out_co, out_corners, out_offsets), shape['median_edge'])
    if new:
        out.warn('new_openings', "The result has openings that the source does not have")
    if closed and job.get('preserve_boundary', True):
        out.warn('openings_closed', "1 opening of the source is closed in the result" if closed == 1
                 else f"{closed} openings of the source are closed in the result")
    if shape['nonmanifold_edges']:
        out.warn('nonmanifold_output', f"{shape['nonmanifold_edges']} edges have more than two faces")

    out.progress(0.97, "Writing the result")
    exchange.write_mesh(job['output'], out_co, out_corners, out_offsets)
    out.finish({
        'input': {'vertices': len(co), 'triangles': len(tris), 'used_triangles': len(tris), 'welded_vertices': 0,
                  'removed_degenerate': 0, 'removed_duplicate': 0, 'reoriented': 0,
                  'nonmanifold_edges': source['nonmanifold_edges'], 'islands': source['islands'], 'islands_skipped': 0,
                  'boundary_loops': source['boundary_loops'], 'area': area, 'diagonal': diagonal},
        'output': {'vertices': len(out_co), 'faces': faces, 'quads': quads, 'tris': int((sizes == 3).sum()),
                   'quad_ratio': quads / faces, 'area': exchange.surface_area(out_co, out_tris), 'split_ngons': 0,
                   **shape, 'new_boundary_loops': new},
        'fit': {'target': target, 'achieved': faces, 'error': faces / target - 1.0, 'within_tolerance': None,
                'solves': []},
        'coverage': {'ratio': ratio, 'threshold': MIN_COVERAGE, 'lost_islands': lost[:LOST_LIMIT], 'lost_patches': []},
        'symmetry': {'requested': plane is not None, 'applied': applied, 'asymmetry': asymmetry},
        'strokes': []}, 'ok' if ratio >= MIN_COVERAGE else 'incomplete')


if __name__ == "__main__":
    worker_util.run(main, 'quadriflow')
