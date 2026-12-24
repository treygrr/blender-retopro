# SPDX-License-Identifier: GPL-3.0-or-later
"""Polylines of guide strokes: resampling, joining, splitting at the mirror plane. numpy only.

Joining follows ARCHITECTURE section 8.4, step 3. The far side of a limb is hidden, so a ring around it is always drawn
as two or more strokes; `join` puts them together again.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

# Gap that may be bridged, as a share of the shorter line and of the diagonal of the source. A ring is recognised by two
# gaps that both fit, or by one gap at the ends of a joined line. That is stronger evidence than one gap, so it may be a
# larger share of the line: near the silhouette a limb turns away within a few pixels, and halves drawn with Blender's
# brush end 15 to 30 degrees before the edge. Its limit by the diagonal is the setting `ring_gap`, which also lowers the
# one for a single gap when it is smaller.
_GAP = (0.25, 0.1)
_RING_SHARE = 0.6
_SINGLE_GAP = (0.1, 0.1)        # for a ring drawn in one go, which may also be meant to be a C
_REACH = 4                      # samples over which the direction at an end is taken
MIN_CLOSED = 24                 # points of a closed stroke


@dataclass
class Line:
    """One polyline. A closed one does not repeat its first point."""
    points: np.ndarray                      # (n, 3) float64
    closed: bool = False
    ids: tuple[int, ...] = ()               # ids of the drawn strokes in it, ascending
    values: dict = field(default_factory=dict)      # settings of its longest member
    longest: float = 0.0                    # length of that member
    pieces: int = 1                         # number of lines joined into it
    mirrored: bool = False


def length(points: np.ndarray, closed: bool = False) -> float:
    """Length of a polyline, including the closing segment of a closed one."""
    if len(points) < 2:
        return 0.0
    total = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
    return total + (float(np.linalg.norm(points[0] - points[-1])) if closed else 0.0)


def resample(points: np.ndarray, spacing: float, closed: bool = False) -> np.ndarray | None:
    """Evenly spaced points, about `spacing` apart. None when all points are the same."""
    p = np.vstack([points, points[:1]]) if closed else points
    steps = np.linalg.norm(np.diff(p, axis=0), axis=1)
    keep = np.append(True, steps > 1e-12)
    p = p[keep]
    if len(p) < 2:
        return None
    s = np.append(0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1)))
    count = max(int(round(s[-1] / spacing)), MIN_CLOSED if closed else 2)
    t = np.linspace(0.0, s[-1], count + 1)
    if closed:
        t = t[:-1]
    return np.column_stack([np.interp(t, s, p[:, axis]) for axis in range(3)])


def smooth(points: np.ndarray, passes: int, closed: bool = False) -> np.ndarray:
    """Binomial filter [1/4, 1/2, 1/4]. The ends of an open line stay where they are."""
    p = points.copy()
    for _ in range(passes):
        if closed:
            p = 0.5 * p + 0.25 * (np.roll(p, 1, axis=0) + np.roll(p, -1, axis=0))
        elif len(p) > 2:
            p[1:-1] = 0.5 * p[1:-1] + 0.25 * (p[:-2] + p[2:])
    return p


# ------------------------------------------------------------------------------------------- joining

def _unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-30)


def _turn(a: np.ndarray, b: np.ndarray) -> float:
    """Angle between two unit vectors in degrees."""
    return math.degrees(math.acos(min(1.0, max(-1.0, float(a @ b)))))


def _exit(p: np.ndarray) -> np.ndarray:
    """Direction in which the line runs at its end."""
    return _unit(p[-1] - p[max(0, len(p) - 1 - _REACH)])


def _entry(p: np.ndarray) -> np.ndarray:
    """Direction in which the line runs at its start."""
    return _unit(p[min(len(p) - 1, _REACH)] - p[0])


def _along(p: np.ndarray, i: int) -> np.ndarray:
    return _unit(p[min(i + 2, len(p) - 1)] - p[max(i - 2, 0)])


def _nearest(p: np.ndarray, q: np.ndarray) -> tuple[int, float]:
    d = np.linalg.norm(p - q, axis=1)
    i = int(d.argmin())
    return i, float(d[i])


def _trim(gap: float, spacing: float, back: bool, count: int) -> int:
    """Samples to cut from an end that went a little past the other one, so that the join does not run backwards."""
    return min(int(math.ceil(gap / (2.0 * spacing))), max(count - 2, 0)) if back else 0


def _bridges(a: np.ndarray, b: np.ndarray, most: float) -> float | None:
    """The gap from the end of `a` to the start of `b` when both run towards each other across at most `most`."""
    way = b[0] - a[-1]
    gap = float(np.linalg.norm(way))
    if gap > most:
        return None
    across = _unit(way)
    return gap if _turn(_exit(a), across) <= 45.0 and _turn(_entry(b), across) <= 45.0 else None


def _connect(a: np.ndarray, b: np.ndarray, spacing: float, diagonal: float,
             ring_gap: float) -> tuple[float, np.ndarray] | None:
    """Join the end of `a` to the start of `b`. Returns the gap and the joined points, or None when they do not fit."""
    way = b[0] - a[-1]
    gap = float(np.linalg.norm(way))
    shorter = min(length(a), length(b))
    if gap > max(3.0 * spacing, 0.1 * diagonal, 0.5 * shorter):         # no test can pass
        return None
    leave, arrive = _exit(a), _entry(b)
    if gap <= 3.0 * spacing and _turn(leave, arrive) <= 100.0:
        back = gap > 1e-9 and float(way @ (leave + arrive)) < 0.0
        i, j = _trim(gap, spacing, back, len(a)), _trim(gap, spacing, back, len(b))
        return gap, np.vstack([a[:len(a) - i], b[j:]])
    if _bridges(a, b, min(_GAP[0] * shorter, min(_GAP[1], ring_gap) * diagonal)) is not None:
        return gap, np.vstack([a, b])
    tolerance = max(3.0 * spacing, 0.015 * diagonal)
    ib, db = _nearest(b, a[-1])
    ja, da = _nearest(a, b[0])
    if (0 < ib < len(b) - 1 and 0 < ja < len(a) - 1 and db <= tolerance and da <= tolerance
            and length(b[:ib + 1]) <= 0.5 * shorter and length(a[ja:]) <= 0.5 * shorter
            and _turn(leave, _along(b, ib)) <= 45.0 and _turn(arrive, _along(a, ja)) <= 45.0):
        return gap, np.vstack([a[:(ja + len(a)) // 2], b[ib // 2 + 1:]])
    return None


def _ring(a: np.ndarray, b: np.ndarray, diagonal: float, ring_gap: float) -> tuple[float, np.ndarray] | None:
    """Two halves of a ring: both ends of `a` point across a gap at both ends of `b`. Joins one of the two gaps."""
    most = min(_RING_SHARE * min(length(a), length(b)), ring_gap * diagonal)
    there, back = _bridges(a, b, most), _bridges(b, a, most)
    return (max(there, back), np.vstack([a, b])) if there is not None and back is not None else None


def _close(line: Line, spacing: float, diagonal: float, ring_gap: float) -> tuple[float, np.ndarray] | None:
    """Join the two ends of one line. Returns the gap and the points of the ring, or None.

    A line that was drawn in one go gets a smaller gap than a joined one: it may be meant to be a C."""
    p = line.points
    total = length(p)
    if total <= 6.0 * spacing:
        return None
    way = p[0] - p[-1]
    gap = float(np.linalg.norm(way))
    if gap <= 1.5 * spacing:
        return gap, p
    single = line.pieces == 1
    piece = total / line.pieces
    leave, arrive = _exit(p), _entry(p)
    if gap <= 3.0 * spacing and _turn(leave, arrive) <= 100.0:
        i = _trim(gap, spacing, float(way @ (leave + arrive)) < 0.0, len(p) // 2)
        return gap, p[i:len(p) - i]
    share, limit = _SINGLE_GAP if single else (_RING_SHARE, ring_gap)
    if _bridges(p, p, min(share * piece, limit * diagonal)) is not None:
        return gap, p
    tolerance = max(3.0 * spacing, 0.015 * diagonal)
    half = len(p) // 2
    i, di = _nearest(p[:half], p[-1])
    j, dj = _nearest(p[half:], p[0])
    j += half
    share = (0.25 if single else 0.5) * piece
    if (0 < i and j < len(p) - 1 and di <= tolerance and dj <= tolerance and length(p[:i + 1]) <= share
            and length(p[j:]) <= share and _turn(leave, _along(p, i)) <= 45.0 and _turn(arrive, _along(p, j)) <= 45.0):
        return gap, p[i // 2:(j + len(p)) // 2]
    return None


def _merge(a: Line, b: Line, points: np.ndarray, spacing: float) -> Line:
    main = a if a.longest >= b.longest else b
    return Line(points=resample(points, spacing), ids=tuple(sorted({*a.ids, *b.ids})), values=main.values,
                longest=main.longest, pieces=a.pieces + b.pieces, mirrored=a.mirrored and b.mirrored)


def join(lines: list[Line], spacing: float, diagonal: float, ring_gap: float) -> list[Line]:
    """Join lines whose free ends belong together, smallest gap first, and close the rings.

    `ring_gap` is the widest gap between the halves of a ring, as a share of the diagonal. 0 joins only pieces of the
    same stroke. All open lines must have about `spacing` between their points. The order of the others is kept."""
    items: dict[int, Line] = {}
    for key, line in enumerate(lines):
        if not line.closed:
            ring = _close(line, spacing, diagonal, ring_gap)
            if ring is not None:
                line = replace(line, points=ring[1], closed=True)
        items[key] = line
    options: dict[tuple[int, int], tuple[float, np.ndarray]] = {}       # (first, second) or (one, same one)

    def examine(key: int) -> None:
        line = items[key]
        if line.closed:
            return
        if line.pieces > 1:
            ring = _close(line, spacing, diagonal, ring_gap)
            if ring is not None:
                options[key, key] = ring
        for other, second in items.items():
            if other == key or second.closed or (min(other, key), max(other, key)) in options:
                continue
            if ring_gap <= 0.0 and line.ids != second.ids:
                continue
            found = [r for p in (line.points, line.points[::-1]) for q in (second.points, second.points[::-1])
                     if (r := _connect(p, q, spacing, diagonal, ring_gap)
                               or _ring(p, q, diagonal, ring_gap)) is not None]
            if found:
                options[min(other, key), max(other, key)] = min(found, key=lambda r: r[0])

    for key in list(items):
        examine(key)
    fresh = len(items)
    while options:
        pair = min(options, key=lambda k: (options[k][0], k))
        points = options[pair][1]
        first, second = pair
        if first == second:
            joined = replace(items[first], points=points, closed=True)
        else:
            joined = _merge(items[first], items[second], points, spacing)
        options = {k: v for k, v in options.items() if first not in k and second not in k}
        items.pop(first)
        items.pop(second, None)
        items[fresh] = joined
        examine(fresh)
        fresh += 1
    return sorted(items.values(), key=lambda line: line.ids)


# ------------------------------------------------------------------------------------------- mirroring

def split_at_plane(points: np.ndarray, closed: bool, normal: np.ndarray, offset: float) -> list[tuple[np.ndarray, bool]]:
    """Cut a line where it crosses the plane `normal . p = offset`. The cut points lie on the plane and end both runs.

    Returns (points, closed) per run. A closed line that does not cross stays closed."""
    side = points @ normal - offset
    if closed:
        points, side = np.vstack([points, points[:1]]), np.append(side, side[0])
    runs, run = [], [points[0]]
    for i in range(1, len(points)):
        a, b = side[i - 1], side[i]
        if (a < 0.0) != (b < 0.0):
            cut = points[i - 1] + a / (a - b) * (points[i] - points[i - 1])
            run.append(cut)
            runs.append(run)
            run = [cut]
        run.append(points[i])
    runs.append(run)
    if closed:
        if len(runs) == 1:
            return [(points[:-1], True)]
        last = runs.pop()                           # the seam of a ring is not a cut
        runs[0] = last[:-1] + runs[0]
    return [(np.array(r), False) for r in runs if length(np.array(r)) > 0.0]


class Near:
    """Answers "how much of a line runs close to these points" many times. The points go into a k-d tree once, so
    that the test costs n log n and not n squared: with many strokes and a high quad count that is seconds against
    milliseconds, on the main thread."""

    def __init__(self, others: np.ndarray) -> None:
        from mathutils.kdtree import KDTree
        others = np.asarray(others, np.float64).reshape(-1, 3)
        self.count = len(others)
        self.tree = KDTree(self.count)
        for i, point in enumerate(others.tolist()):
            self.tree.insert(point, i)
        self.tree.balance()

    def share(self, points: np.ndarray, distance: float) -> float:
        """Share of `points` that have one of the others within `distance`."""
        if not self.count or not len(points):
            return 0.0
        find = self.tree.find
        return sum(find(p)[2] <= distance for p in points.tolist()) / len(points)


def share_near(points: np.ndarray, others: np.ndarray, distance: float) -> float:
    """Share of `points` that have one of `others` within `distance`."""
    return Near(others).share(points, distance)
