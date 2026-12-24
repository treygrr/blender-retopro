# SPDX-License-Identifier: GPL-3.0-or-later
"""Rasterises UV triangles and works on images as arrays. numpy only.

Images are (height, width[, channels]) with row 0 at v = 0. Texel centres are at ((x + 0.5) / width, ...).
"""
from __future__ import annotations

import numpy as np

_CHUNK = 4_000_000      # candidate texels per step; bounds the memory, also for one triangle over an 8K map


def _fragments(uv: np.ndarray, width: int, height: int):
    """Yield (flat texel index, triangle index, barycentrics (n, 3)) for all texel centres in the triangles' boxes."""
    t = np.asarray(uv, np.float64).reshape(-1, 3, 2) * np.array([width, height], np.float64) - 0.5
    if not len(t):
        return
    limit = np.array([width - 1, height - 1])
    low = np.clip(np.ceil(t.min(1) - 1e-6), 0, limit + 1).astype(np.int64)
    high = np.clip(np.floor(t.max(1) + 1e-6), -1, limit).astype(np.int64)
    size = np.maximum(high - low + 1, 0)
    size[(size == 0).any(1)] = 0
    # One entry per triangle and row, then one per texel. A row has at most `width` texels, so chunks stay small.
    row_tri = np.repeat(np.arange(len(t)), size[:, 1])
    first_row = np.cumsum(size[:, 1]) - size[:, 1]
    row_y = low[row_tri, 1] + np.arange(len(row_tri)) - first_row[row_tri]
    row_len = size[row_tri, 0]
    ends = np.cumsum(row_len)
    start = 0
    while start < len(row_tri):
        done = ends[start - 1] if start else 0
        stop = max(start + 1, int(np.searchsorted(ends, done + _CHUNK, 'right')))
        n = row_len[start:stop]
        tri = np.repeat(row_tri[start:stop], n)
        y = np.repeat(row_y[start:stop], n)
        x = low[tri, 0] + np.arange(len(tri)) - np.repeat(np.cumsum(n) - n, n)
        a, b, c = t[tri, 0], t[tri, 1], t[tri, 2]
        det = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
        det = np.where(np.abs(det) < 1e-20, np.nan, det)        # a degenerate triangle covers nothing
        w1 = ((x - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (y - a[:, 1])) / det
        w2 = ((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (x - a[:, 0]) * (b[:, 1] - a[:, 1])) / det
        yield y * width + x, tri, np.stack([1.0 - w1 - w2, w1, w2], 1)
        start = stop


def rasterize(uv: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterise UV triangles (n, 3, 2) at the texel centres.

    Returns the flat texel indices in ascending order, the triangle of each and its barycentrics (m, 3). A texel on
    a shared edge belongs to the triangle that comes first.
    """
    texels, tris, barys = [np.empty(0, np.int64)], [np.empty(0, np.int64)], [np.empty((0, 3))]
    for texel, tri, bary in _fragments(uv, width, height):
        inside = (bary >= -1e-6).all(1)
        texels.append(texel[inside])
        tris.append(tri[inside])
        barys.append(bary[inside])
    texel, tri, bary = np.concatenate(texels), np.concatenate(tris), np.concatenate(barys)
    owner = np.full(width * height, -1, np.int64)
    owner[texel[::-1]] = np.arange(len(texel))[::-1]            # numpy keeps the last value, here the first triangle
    keep = owner[owner >= 0]
    return texel[keep], tri[keep], bary[keep]


def coverage_count(uv_tris: np.ndarray, resolution: int) -> np.ndarray:
    """(resolution, resolution) int32: how many triangles have the texel centre strictly inside.

    Centres on an edge do not count, so neighbours never seem to overlap. More than 1 means a real overlap.
    """
    count = np.zeros(resolution * resolution, np.int32)
    for texel, _tri, bary in _fragments(uv_tris, resolution, resolution):
        count += np.bincount(texel[(bary > 1e-6).all(1)], minlength=count.size).astype(np.int32)
    return count.reshape(resolution, resolution)


def lerp(attr: np.ndarray, tri: np.ndarray, bary: np.ndarray) -> np.ndarray:
    """Interpolate corner values `attr` (triangles, 3, k) at the results of `rasterize`."""
    return np.einsum('ij,ijk->ik', bary, attr[tri])


def normalize(v: np.ndarray) -> np.ndarray:
    """Rows of `v` scaled to length 1. Zero rows stay zero."""
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-20)


def dilate(image: np.ndarray, mask: np.ndarray, pixels: int) -> np.ndarray:
    """Grow the valid part of `image` by `pixels`, in place, and return it.

    `mask` says which texels are valid and is not changed. Each new texel gets the mean of its valid neighbours.
    """
    height, width = mask.shape
    channels = image.reshape(height, width, -1)
    known = np.pad(mask.astype(bool), 1).ravel()
    values = np.pad(channels, ((1, 1), (1, 1), (0, 0))).reshape(-1, channels.shape[2])
    inside = np.pad(np.ones((height, width), bool), 1).ravel()
    w = width + 2
    around = np.array([1, -1, w, -w, w + 1, w - 1, 1 - w, -w - 1])
    front = np.flatnonzero(known)
    for _ in range(max(int(pixels), 0)):
        new = np.unique((front[:, None] + around).ravel())
        new = new[inside[new] & ~known[new]]
        if not len(new):
            break
        near = new[:, None] + around
        weight = known[near]
        values[new] = np.einsum('ijk,ij->ik', values[near], weight) / weight.sum(1, keepdims=True)
        known[new] = True
        front = new
    channels[:] = values.reshape(height + 2, w, -1)[1:-1, 1:-1]
    if not np.shares_memory(channels, image):                   # a non-contiguous image was copied by reshape
        image[...] = channels.reshape(image.shape)
    return image
