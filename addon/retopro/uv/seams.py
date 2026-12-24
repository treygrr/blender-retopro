# SPDX-License-Identifier: GPL-3.0-or-later
"""Where to cut: along the artist's strokes, where the surface bends, and so that every chart is a disk."""
from __future__ import annotations

import heapq
import math
from collections import deque

import numpy as np
from mathutils.kdtree import KDTree

from .topology import Topology, components

SMALL_CHART = 24                    # faces; smaller charts are merged into a neighbour
WAY_POINT_SPACING = 4.0             # edges
CORRIDORS = (1.5, 3.0, 6.0)         # edges; how far from the stroke the seam may run, tried in this order


# ------------------------------------------------------------------------------------------------- strokes

def _resample(points: np.ndarray, closed: bool, step: float) -> np.ndarray:
    if closed:
        points = np.vstack([points, points[:1]])
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    keep = np.concatenate([[True], lengths > 0])
    points, along = points[keep], np.concatenate([[0.0], np.cumsum(lengths)])[keep]
    if len(points) < 2:
        return points[:0]
    count = max(int(math.ceil(along[-1] / step)), 4)
    at = np.linspace(0.0, along[-1], count + 1)[:-1 if closed else None]
    return np.stack([np.interp(at, along, points[:, i]) for i in range(3)], 1)


def _nearest_normals(samples: np.ndarray, points: np.ndarray, normals: np.ndarray) -> np.ndarray:
    tree = KDTree(len(points))
    for i, p in enumerate(points.tolist()):
        tree.insert(p, i)
    tree.balance()
    return normals[[tree.find(p)[1] for p in samples.tolist()]]


def _vertex_tree(topo: Topology) -> KDTree:
    used = np.unique(topo.loop_vert)
    tree = KDTree(len(used))
    for i, p in zip(used.tolist(), topo.co[used].tolist()):
        tree.insert(p, i)
    tree.balance()
    return tree


def _corridor(topo: Topology, tree: KDTree, samples: np.ndarray, normals: np.ndarray, width: float) -> dict:
    """{vertex: (distance to the stroke in local edges, sample index)} for the vertices near the stroke. A vertex whose
    surface faces the other way is on the back of a thin part and does not count."""
    found: dict[int, tuple[float, int]] = {}
    for k, (point, normal) in enumerate(zip(samples.tolist(), normals.tolist())):
        for _co, vertex, distance in tree.find_range(point, width * topo.mean_edge):
            if vertex not in found or distance < found[vertex][0]:
                found[vertex] = (distance, k)
    if not found:
        return {}
    vertices = np.fromiter(found, np.int64, len(found))
    nearest = np.array([found[v][1] for v in vertices.tolist()])
    facing = (topo.vertex_normal[vertices] * normals[nearest]).sum(1) * topo.outward
    known = np.linalg.norm(normals[nearest], axis=1) > .5
    # Distance to the line, not only to its samples.
    p, best = topo.co[vertices], np.full(len(vertices), np.inf)
    for step in (-1, 1):
        a, b = samples[nearest], samples[np.clip(nearest + step, 0, len(samples) - 1)]
        d = b - a
        t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-30), 0, 1)
        best = np.minimum(best, np.linalg.norm(p - a - d * t[:, None], axis=1))
    best /= np.maximum(topo.vertex_edge[vertices], 1e-30)
    keep = (facing > 0) | ~known
    return {v: (d, k) for v, d, k in zip(vertices[keep].tolist(), best[keep].tolist(), nearest[keep].tolist())}


def _path(topo: Topology, near: dict, start: int, end: int) -> list[int] | None:
    """Edges of the cheapest path inside the corridor. Length counts more the farther it runs from the stroke."""
    links, length = topo.links, topo.edge_length
    cost, came = {start: 0.0}, {}
    heap = [(0.0, start)]
    while heap:
        c, v = heapq.heappop(heap)
        if v == end:
            edges = []
            while v != start:
                v, edge = came[v]
                edges.append(edge)
            return edges[::-1]
        if c > cost[v]:
            continue
        for w, edge in links[v]:
            if w not in near:
                continue
            off = (near[v][0] ** 2 + near[w][0] ** 2) / 2
            new = c + float(length[edge]) * (1 + 4 * off)
            if new < cost.get(w, math.inf):
                cost[w], came[w] = new, (v, edge)
                heapq.heappush(heap, (new, w))
    return None


def embed_stroke(topo: Topology, tree: KDTree, stroke) -> tuple[list[int], float]:
    """Edges of the low-res that follow a stroke, and the share of the stroke that they cover."""
    points = topo.to_unit(stroke.points)
    step = topo.mean_edge / 4
    samples = _resample(points, stroke.closed, step)
    if not len(samples):
        return [], 0.0
    normals = _nearest_normals(samples, points, np.asarray(stroke.normals, np.float64).reshape(-1, 3))
    length = np.linalg.norm(np.diff(samples, axis=0), axis=1).sum()
    pieces = max(int(round(length / (WAY_POINT_SPACING * topo.mean_edge))), 4 if stroke.closed else 1)
    n = len(samples)
    targets = [round(i * (n if stroke.closed else n - 1) / pieces) for i in range(pieces + (not stroke.closed))]
    corridors: dict[float, dict] = {}

    def corridor(width: float) -> dict:
        if width not in corridors:
            corridors[width] = _corridor(topo, tree, samples, normals, width)
        return corridors[width]

    def way_point(target: int) -> int | None:
        """The vertex closest to the stroke within one edge of the wanted place. At the two ends of an open stroke it
        is the vertex closest to the end itself: the one closest to the line may lie a whole edge before the end, and
        the cut would then be that much shorter than the stroke."""
        end = None if stroke.closed or target not in (0, n - 1) else samples[target]
        for width in CORRIDORS:
            best = None
            for v, (distance, k) in corridor(width).items():
                away = abs(k - target)
                if stroke.closed:
                    away = min(away, n - away)
                if away > 4:
                    continue
                if end is not None:
                    distance = float(np.linalg.norm(topo.co[v] - end))
                if best is None or (distance, v) < best:
                    best = (distance, v)
            if best is not None:
                return best[1]
        return None

    stops = [way_point(t) for t in targets]
    if stroke.closed:
        stops.append(stops[0])
    walk: list[tuple[int, int]] = []        # (edge, vertex it leads to)
    result: list[int] = []
    covered = 0
    for a, b in zip(stops, stops[1:]):
        edges = None
        if a is not None and b is not None:
            for width in CORRIDORS:
                near = corridor(width)
                if a in near and b in near:
                    edges = _path(topo, near, a, b)
                    if edges is not None:
                        break
        if edges is None:
            result += [e for e, _ in walk]
            walk = []
            continue
        covered += 1
        for edge in edges:
            if walk and walk[-1][0] == edge:        # there and back again: a way point beside the direct path
                walk.pop()
            else:
                walk.append((edge, 0))
    if stroke.closed and covered == pieces:
        while len(walk) > 1 and walk[0][0] == walk[-1][0]:
            walk = walk[1:-1]
    result += [e for e, _ in walk]
    return result, covered / pieces if result else 0.0


def forced_seams(topo: Topology, strokes) -> tuple[np.ndarray, int]:
    """Edges along the strokes, and how many strokes have no seam on at least half of their length."""
    seam = np.zeros(topo.edge_count, bool)
    missed = 0
    if strokes:
        tree = _vertex_tree(topo)
        for stroke in strokes:
            edges, share = embed_stroke(topo, tree, stroke)
            seam[edges] = True
            missed += share < .5
    return seam, missed


# ------------------------------------------------------------------------------------------ automatic seams

def _grow(topo: Topology, forced: np.ndarray, angle: float) -> np.ndarray:
    """Charts whose faces lie within `angle` of the chart's mean normal, started on the flattest faces."""
    n = topo.face_count
    normals, areas = topo.face_normal, topo.face_area
    keep = ~forced[topo.pair_edge]
    a, b = topo.loop_face[topo.pair[keep]].T
    bend = np.ones(n)                                       # cosine to the neighbour that differs most
    dot = (normals[a] * normals[b]).sum(1)
    np.minimum.at(bend, a, dot)
    np.minimum.at(bend, b, dot)
    around: list[list[int]] = [[] for _ in range(n)]
    for i, j in zip(a.tolist(), b.tolist()):
        around[i].append(j)
        around[j].append(i)
    limit = math.cos(angle) - 1e-9
    normal, area = normals.tolist(), areas.tolist()
    label = [-1] * n
    current = 0
    # Rounded, so that equally flat faces start in the order of their number on every machine.
    for seed in np.argsort(-np.round(bend, 6), kind='stable').tolist():
        if label[seed] >= 0:
            continue
        ax, ay, az = (c * area[seed] for c in normal[seed])
        heap = [(0.0, seed)]
        while heap:
            _, i = heapq.heappop(heap)
            if label[i] >= 0:
                continue
            x, y, z = normal[i]
            if i != seed and area[i] > 0:
                size = math.sqrt(ax * ax + ay * ay + az * az)
                if x * ax + y * ay + z * az < limit * size:
                    continue
            label[i] = current
            ax, ay, az = ax + x * area[i], ay + y * area[i], az + z * area[i]
            size = max(math.sqrt(ax * ax + ay * ay + az * az), 1e-30)
            for j in around[i]:
                if label[j] < 0:
                    x, y, z = normal[j]
                    heapq.heappush(heap, (1 - (x * ax + y * ay + z * az) / size, j))
        current += 1
    return np.array(label, np.int64)


def _smooth(topo: Topology, forced: np.ndarray, label: np.ndarray, angle: float) -> np.ndarray:
    """Straighten the outlines: a face moves to the neighbour chart with which it shares more border than with its own.
    Growing leaves thin tongues, which waste space in the map and can fold over each other. Every move shortens the
    seams, so this ends."""
    n = topo.face_count
    keep = ~forced[topo.pair_edge]
    a, b = topo.loop_face[topo.pair[keep]].T
    around: list[list[tuple[int, float]]] = [[] for _ in range(n)]
    for i, j, size in zip(a.tolist(), b.tolist(), topo.edge_length[topo.pair_edge[keep]].tolist()):
        around[i].append((j, size))
        around[j].append((i, size))
    axis = np.zeros((int(label.max()) + 1, 3))
    np.add.at(axis, label, topo.face_normal * topo.face_area[:, None])
    axis /= np.maximum(np.linalg.norm(axis, axis=1), 1e-30)[:, None]
    limit = math.cos(min(angle + math.radians(15), math.pi))
    out = label.tolist()
    waiting = deque(np.unique(np.concatenate([a, b])[np.tile(label[a] != label[b], 2)]).tolist())
    queued = set(waiting)
    while waiting:
        i = waiting.popleft()
        queued.discard(i)
        shared: dict[int, float] = {}
        for j, size in around[i]:
            shared[out[j]] = shared.get(out[j], 0.0) + size
        own = shared.pop(out[i], 0.0)
        if not shared:
            continue
        best = max(shared, key=lambda k: (shared[k], -k))
        if shared[best] <= own * (1 + 1e-3) or topo.face_normal[i] @ axis[best] < limit:
            continue
        out[i] = best
        for j, _ in around[i]:
            if j not in queued:
                queued.add(j)
                waiting.append(j)
    return np.array(out)


def _merge_small(topo: Topology, forced: np.ndarray, label: np.ndarray) -> np.ndarray:
    """Give small charts to the neighbour with the longest common border, but never across a forced seam, and never so
    that nothing is left to cut: a closed surface cannot be laid flat."""
    count = int(label.max()) + 1
    part = components(topo.face_count, *topo.loop_face[topo.pair].T)
    faces = np.bincount(label, minlength=count)
    # On a part with few faces, for example an eyeball, 24 would be most of it; on a dense one it is only a speck.
    part_faces = np.zeros(count, np.int64)
    part_faces[label] = np.bincount(part)[part]
    wanted = np.minimum(np.maximum(SMALL_CHART, part_faces // 400), part_faces // 50)
    length = topo.edge_length[topo.loop_edge]
    border = np.bincount(label[topo.loop_face], length, count)
    shared: list[dict[int, float]] = [{} for _ in range(count)]
    a, b = label[topo.loop_face[topo.pair]].T
    for i, j, edge, size in zip(a.tolist(), b.tolist(), topo.pair_edge.tolist(),
                                topo.edge_length[topo.pair_edge].tolist()):
        if i == j:
            if not forced[edge]:
                border[i] -= 2 * size
        elif not forced[edge]:
            shared[i][j] = shared[i].get(j, 0.0) + size
            shared[j][i] = shared[j].get(i, 0.0) + size
    owner = list(range(count))
    size_of = faces.tolist()
    heap = [(size_of[i], i) for i in range(count) if size_of[i] < wanted[i]]
    heapq.heapify(heap)
    while heap:
        size, i = heapq.heappop(heap)
        if owner[i] != i or size != size_of[i]:
            continue
        for j in sorted(shared[i], key=lambda k: (-shared[i][k], k)):
            left = border[i] + border[j] - 2 * shared[i][j]
            if left > 1e-6 * (border[i] + border[j]):
                break
        else:
            continue
        owner[i] = j
        border[j] = left
        size_of[j] += size
        for k, value in shared[i].items():
            del shared[k][i]
            if k != j:
                shared[j][k] = shared[k][j] = shared[j].get(k, 0.0) + value
        shared[i] = {}
        if size_of[j] < wanted[j]:
            heapq.heappush(heap, (size_of[j], j))
    for i in range(count):
        while owner[i] != owner[owner[i]]:
            owner[i] = owner[owner[i]]
    return np.array(owner)[label]


def borders_of(topo: Topology, label: np.ndarray) -> np.ndarray:
    """Edges between faces with different labels."""
    seam = np.zeros(topo.edge_count, bool)
    a, b = label[topo.loop_face[topo.pair]].T
    seam[topo.pair_edge[a != b]] = True
    return seam


def auto_seams(topo: Topology, forced: np.ndarray, angle: float) -> np.ndarray:
    """All seams: `forced` plus those that a chart needs that may bend by `angle`."""
    label = _smooth(topo, forced, _grow(topo, forced, angle), angle)
    label = _merge_small(topo, forced, topo.charts(forced | borders_of(topo, label)))
    return cut_to_disks(topo, forced | borders_of(topo, label))


# --------------------------------------------------------------------------------------------------- disks

def _corners(topo: Topology, seam: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Group the face corners that stay together at a vertex after cutting. Returns the group of every loop and a mask
    of the joined edges that are not cut."""
    open_ = ~seam[topo.pair_edge]
    a, b = topo.pair[open_].T
    after = topo.loop_next
    return components(topo.loop_count, np.concatenate([a, after[a]]), np.concatenate([after[b], b])), open_


def euler(topo: Topology, seam: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Chart of every face, and the Euler characteristic of every chart: 1 for a disk, 2 for a closed surface, less
    for charts with several borders or handles."""
    chart = topo.charts(seam)
    corner, open_ = _corners(topo, seam)
    count = int(chart.max()) + 1 if len(chart) else 0
    _, first = np.unique(corner, return_index=True)
    vertices = np.bincount(chart[topo.loop_face[first]], minlength=count)
    loops = np.bincount(chart[topo.loop_face], minlength=count)
    inner = np.bincount(chart[topo.loop_face[topo.pair[open_, 0]]], minlength=count)
    faces = np.bincount(chart, minlength=count)
    return chart, vertices - (loops - inner) + faces


def cut_to_disks(topo: Topology, seam: np.ndarray) -> np.ndarray:
    """`seam` plus the shortest cuts found that leave only disks: between borders, along handles, and across closed
    surfaces."""
    seam = seam.copy()
    for _ in range(4):                      # a cut can meet itself in a corner; the next round sees that
        chart, value = euler(topo, seam)
        wrong = np.flatnonzero(value != 1)
        if not len(wrong):
            break
        corner, open_ = _corners(topo, seam)
        inner = np.zeros(topo.loop_count, bool)
        inner[topo.pair[open_].ravel()] = True
        pair, edge = topo.pair[open_], topo.pair_edge[open_]
        pair_chart, loop_chart = chart[topo.loop_face[pair[:, 0]]], chart[topo.loop_face]
        for c in wrong.tolist():
            rows = np.flatnonzero(pair_chart == c)
            loops = pair[rows, 0]
            edges = edge[rows]
            rim = np.flatnonzero((loop_chart == c) & ~inner)
            for cut in _cuts(corner[loops], corner[topo.loop_next[loops]], topo.edge_length[edges],
                             topo.loop_face[pair[rows]], corner[rim], corner[topo.loop_next[rim]]):
                seam[edges[cut]] = True
    return seam


def _cuts(a, b, length, faces, rim_a, rim_b) -> set[int]:
    """Inner edges to cut in one chart, by tree and cotree: a tree of shortest paths from one border, and a tree of
    faces that crosses the edges far from it. What neither uses goes around a handle."""
    nodes, index = np.unique(np.concatenate([a, b, rim_a, rim_b]), return_inverse=True)
    a, b, rim_a, rim_b = np.split(index.ravel(), np.cumsum([len(a), len(b), len(rim_a)]))
    links: list[list[tuple[int, int, float]]] = [[] for _ in nodes]
    for i, (v, w, size) in enumerate(zip(a.tolist(), b.tolist(), length.tolist())):
        links[v].append((w, i, size))
        links[w].append((v, i, size))
    rim = np.unique(np.concatenate([rim_a, rim_b]))
    group = np.full(len(nodes), -1)
    if len(rim):
        group[rim] = components(len(nodes), rim_a, rim_b)[rim]
    for v, w in zip(rim_a.tolist(), rim_b.tolist()):        # walking along a border is free: it is cut already
        links[v].append((w, -1, 0.0))
        links[w].append((v, -1, 0.0))

    def tree(sources: list[int]) -> tuple[list[float], dict[int, tuple[int, int]], int]:
        cost, came = [math.inf] * len(nodes), {}
        heap = []
        for v in sources:
            cost[v] = 0.0
            heap.append((0.0, v))
        last = sources[0]
        done = [False] * len(nodes)
        while heap:
            c, v = heapq.heappop(heap)
            if done[v]:
                continue
            done[v] = True
            last = v
            for w, i, size in links[v]:
                if c + size < cost[w]:
                    cost[w], came[w] = c + size, (v, i)
                    heapq.heappush(heap, (cost[w], w))
        return cost, came, last

    def walk(v: int) -> None:
        while v in came:
            v, i = came[v]
            if i >= 0:
                cut.add(i)

    cut: set[int] = set()
    if len(rim):
        names, sizes = np.unique(group[rim], return_counts=True)
        main = names[sizes.argmax()]
        cost, came, _ = tree(rim[group[rim] == main].tolist())
        for name in names.tolist():
            if name != main:
                walk(int(rim[group[rim] == name][0]))
    else:
        _, _, far = tree([0])                               # closed: the ends of a long way make good roots
        cost, came, end = tree([far])
    used = {i for _, i in came.values()}
    # Faces are joined across the edges far from the root first, so that the edges that remain close short loops.
    order = np.argsort(-(np.array(cost)[a] + np.array(cost)[b] + length), kind='stable')
    face_names, face = np.unique(faces, return_inverse=True)
    face = face.reshape(-1, 2).tolist()
    parent = list(range(len(face_names)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    around = []
    for i in order.tolist():
        if i in used:
            continue
        p, q = root(face[i][0]), root(face[i][1])
        if p != q:
            parent[p] = q
        else:
            around.append(i)
    for i in around:
        cut.add(i)
        walk(int(a[i]))
        walk(int(b[i]))
    if not cut and not len(rim):
        walk(end)
    return cut
