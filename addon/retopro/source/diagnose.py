# SPDX-License-Identifier: GPL-3.0-or-later
"""Topology checks on plain triangle arrays (numpy only, no bmesh)."""
from __future__ import annotations

import numpy as np

WELD = 1e-6                 # share of the diagonal: closer vertices are one vertex, flatter triangles have no area
SMALL_ISLAND = 0.003        # a piece with less than this share of the area of the largest piece is small


def components(nv: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For every vertex the smallest vertex index of its connected piece, given the edges a-b."""
    label = np.arange(nv, dtype=np.int64)
    while True:
        la, lb = label[a], label[b]
        open_ = la != lb
        if not open_.any():
            return label
        a, b, la, lb = a[open_], b[open_], la[open_], lb[open_]
        np.minimum.at(label, np.maximum(la, lb), np.minimum(la, lb))
        while True:                             # follow the labels to the end
            following = label[label]
            if np.array_equal(following, label):
                break
            label = following


def small_islands(face_label: np.ndarray, face_area: np.ndarray) -> np.ndarray:
    """The labels of the small pieces. The largest piece is never one of them."""
    labels, index = np.unique(face_label, return_inverse=True)
    area = np.bincount(index.ravel(), face_area)
    return labels[area < SMALL_ISLAND * area.max()] if len(labels) else labels


def diagonal(co: np.ndarray) -> float:
    """Diagonal of the bounding box."""
    return float(np.linalg.norm(co.max(0).astype(np.float64) - co.min(0))) if len(co) else 0.0


def analyse(co: np.ndarray, tris: np.ndarray) -> dict:
    """Counts of everything the engine or the bake may stumble over. `co` (n, 3), `tris` (m, 3)."""
    nv = len(co)
    t = tris.astype(np.int64)
    p = co.astype(np.float64)
    e0, e1, e2 = p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 1]], p[t[:, 0]] - p[t[:, 2]]
    double_area = np.linalg.norm(np.cross(e0, e1), axis=1)
    longest = np.sqrt(np.maximum.reduce([np.einsum('ij,ij->i', e, e) for e in (e0, e1, e2)]))
    # The smallest height is double_area / longest. Half the weld distance, so that rounding cannot make a repaired
    # triangle count again.
    degenerate = double_area <= longest * (0.5 * WELD * diagonal(co))

    corner_a, corner_b = t.ravel(), t[:, [1, 2, 0]].ravel()
    forward = corner_a < corner_b
    key = np.where(forward, corner_a * nv + corner_b, corner_b * nv + corner_a)
    order = np.argsort(key, kind='stable')
    key = key[order]
    first = np.flatnonzero(np.r_[True, key[1:] != key[:-1]]) if len(key) else np.zeros(0, np.int64)
    count = np.diff(np.r_[first, len(key)])
    balance = np.add.reduceat(np.where(forward, 1, -1)[order], first) if len(key) else count
    low, high = np.divmod(key[first], max(nv, 1))

    label = components(nv, low, high)
    used = np.zeros(nv, bool)
    used[corner_a] = True
    face_label = label[t[:, 0]]

    # A hole is a closed ring of open edges. The free edges of a single face that sticks out are not one.
    boundary = count == 1
    ring_a, ring_b = low[boundary], high[boundary]
    degree = np.bincount(np.r_[ring_a, ring_b], minlength=nv)
    ring = components(nv, ring_a, ring_b)
    on_ring = np.flatnonzero(degree)
    holes = np.setdiff1d(ring[on_ring], ring[degree == 1])
    return {
        'vertices': nv, 'triangles': len(t),
        'boundary_edges': int(boundary.sum()), 'holes': len(holes),
        'nonmanifold_edges': int((count > 2).sum()),
        'flipped_edges': int(((count == 2) & (balance != 0)).sum()),
        'islands': len(np.unique(face_label)), 'small_islands': len(small_islands(face_label, double_area)),
        'loose_vertices': int((~used).sum()), 'degenerate': int(degenerate.sum()),
        'area': float(double_area.sum() / 2)}


def is_ok(report: dict) -> bool:
    """True when a fixed copy would not be any better than the source."""
    return not any(report[key] for key in ('boundary_edges', 'nonmanifold_edges', 'flipped_edges', 'small_islands',
                                           'loose_vertices', 'degenerate'))
