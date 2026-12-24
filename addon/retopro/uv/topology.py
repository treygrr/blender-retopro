# SPDX-License-Identifier: GPL-3.0-or-later
"""A mesh as arrays, with the neighbourhoods that seams and UV measurements need. Reads Blender data, writes nothing."""
from __future__ import annotations

import numpy as np


def _read(collection, name: str, width: int, dtype) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values


def components(count: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Connected components of `count` items that are linked by the pairs (a, b), numbered from 0 in item order."""
    root = np.arange(count)
    while True:
        ra, rb = root[a], root[b]
        apart = ra != rb
        if not apart.any():
            break
        a, b, ra, rb = a[apart], b[apart], ra[apart], rb[apart]
        np.minimum.at(root, np.maximum(ra, rb), np.minimum(ra, rb))
        while True:
            above = root[root]
            if np.array_equal(above, root):
                break
            root = above
    return np.unique(root, return_inverse=True)[1].ravel()


class Topology:
    """Geometry in world space, moved and scaled so that the bounding box is centred and its diagonal is 2.

    Without that, seams and stretch would depend on the size of the model through the tolerances.
    """

    def __init__(self, me, matrix) -> None:
        m = np.array(matrix, np.float64)
        co = _read(me.vertices, 'co', 3, np.float32).reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]
        self.loop_vert = _read(me.loops, 'vertex_index', 1, np.int32).astype(np.int64)
        self.loop_edge = _read(me.loops, 'edge_index', 1, np.int32).astype(np.int64)
        used = co[self.loop_vert] if len(self.loop_vert) else np.zeros((1, 3))
        low, high = used.min(0), used.max(0)
        self.centre = (low + high) / 2
        self.scale = 2.0 / max(float(np.linalg.norm(high - low)), 1e-30)
        self.co = (co - self.centre) * self.scale
        self.outward = -1.0 if np.linalg.det(m[:3, :3]) < 0 else 1.0        # a mirrored object is inside out

        start = _read(me.polygons, 'loop_start', 1, np.int32).astype(np.int64)
        total = _read(me.polygons, 'loop_total', 1, np.int32).astype(np.int64)
        self.face_count, self.loop_count, self.edge_count = len(start), len(self.loop_vert), len(me.edges)
        self.face_start, self.face_total = start, total
        self.loop_face = np.repeat(np.arange(len(start)), total)
        self.loop_next = np.arange(self.loop_count) + 1
        self.loop_next[start + total - 1] = start
        self.edge_vert = _read(me.edges, 'vertices', 2, np.int32).reshape(-1, 2).astype(np.int64)
        self.edge_length = np.linalg.norm(self.co[self.edge_vert[:, 0]] - self.co[self.edge_vert[:, 1]], axis=1)

        me.calc_loop_triangles()
        self.tri_loops = _read(me.loop_triangles, 'loops', 3, np.int32).reshape(-1, 3).astype(np.int64)
        self.tri_face = _read(me.loop_triangles, 'polygon_index', 1, np.int32).astype(np.int64)
        p = self.co[self.loop_vert[self.tri_loops]]
        self.tri_co = p
        cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        self.tri_area = np.linalg.norm(cross, axis=1) / 2
        self.tri_normal = cross / np.maximum(2 * self.tri_area, 1e-30)[:, None]
        total_normal = np.zeros((self.face_count, 3))
        np.add.at(total_normal, self.tri_face, cross / 2)
        self.face_area = np.bincount(self.tri_face, self.tri_area, self.face_count)
        self.face_normal = total_normal / np.maximum(np.linalg.norm(total_normal, axis=1), 1e-30)[:, None]
        vertex_normal = np.zeros_like(self.co)
        np.add.at(vertex_normal, self.loop_vert, total_normal[self.loop_face])
        self.vertex_normal = vertex_normal / np.maximum(np.linalg.norm(vertex_normal, axis=1), 1e-30)[:, None]

        # The two loops of every edge that joins exactly two faces with the same orientation. All other edges are
        # borders: a chart cannot continue across them without a fold.
        order = np.argsort(self.loop_edge, kind='stable')
        edges = self.loop_edge[order]
        uses = np.bincount(self.loop_edge, minlength=self.edge_count)
        first = np.searchsorted(edges, np.flatnonzero(uses == 2))
        a, b = order[first], order[first + 1]
        good = (self.loop_vert[a] != self.loop_vert[b]) & (self.loop_face[a] != self.loop_face[b])
        self.pair = np.stack([a[good], b[good]], 1)                         # loops on both sides of a joined edge
        self.pair_edge = self.loop_edge[a[good]]
        self.edge_uses = uses
        self.joined = np.zeros(self.edge_count, bool)
        self.joined[self.pair_edge] = True
        has_face = uses > 0
        self.mean_edge = float(self.edge_length[has_face].mean()) if has_face.any() else 1.0
        # Mean length of the edges at each vertex: quads differ in size where density was painted.
        ends = self.edge_vert[has_face]
        lengths = np.repeat(self.edge_length[has_face], 2)
        n = len(self.co)
        self.vertex_edge = (np.bincount(ends.ravel(), lengths, n)
                            / np.maximum(np.bincount(ends.ravel(), minlength=n), 1))
        self._links: list | None = None

    def to_unit(self, points) -> np.ndarray:
        """World-space points in the space of `co`."""
        return (np.asarray(points, np.float64).reshape(-1, 3) - self.centre) * self.scale

    @property
    def links(self) -> list[list[tuple[int, int]]]:
        """For every vertex its (neighbour, edge) pairs, for path searches."""
        if self._links is None:
            self._links = [[] for _ in range(len(self.co))]
            for edge in np.flatnonzero(self.edge_uses).tolist():
                a, b = self.edge_vert[edge].tolist()
                self._links[a].append((b, edge))
                self._links[b].append((a, edge))
        return self._links

    def charts(self, seam: np.ndarray) -> np.ndarray:
        """Chart number of every face when the mesh is cut at the edges of `seam`."""
        a, b = self.pair[~seam[self.pair_edge]].T
        return components(self.face_count, self.loop_face[a], self.loop_face[b])
