# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic test meshes and guide strokes, by formula. Numpy only, except `to_object` and `sculpt_object`.

Mesh functions return `(co, tris)`: float32 (n, 3) and int32 (m, 3), counter-clockwise seen from outside.
Every asset has a `<name>_strokes` function that returns a list of `core.exchange.Stroke` in the same space.
Their keyword arguments, everywhere the same:

    radius_in_edges   None keeps the study's world radius; a number is used instead, in quad edges
                      (RADIUS_IN_EDGES). FLOW and LOOP only: a DENSITY stroke always has a world radius.
    jitter            Gaussian noise along the surface, in quad edges, fixed seed: a hand-drawn stroke
    quads             the quad count that defines the quad edge for `jitter`
    size_multiplier   for kind='DENSITY'

`kind='SEAM'` gives the LOOP geometry with radius 0, for UV tests.

The shapes come from prototypes/framefield-guidance/scenes.py. `blob`, `eye_in_head` and `sculpt` are turned by
(x, y, z) -> (y, -x, z), strokes included: the face looks along -Y and every vertex has its exact mirror vertex in x.
"""
from __future__ import annotations

import functools
import importlib
import math
import os
import sys
import types

import numpy as np

TESTS = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(TESTS)
PACKAGE = 'bl_ext.retopro_dev.retopro'         # the addon as run.py enables it
KINDS = ('FLOW', 'LOOP', 'DENSITY', 'SEAM')
SEED = 1


# -- the addon's core modules ----------------------------------------------------------------------------------------

def addon_dir() -> str:
    """Folder of the addon under test."""
    return os.path.abspath(os.environ.get('RETOPRO_TEST_ADDON') or os.path.join(ROOT, 'addon', 'retopro'))


def core_module(name: str) -> types.ModuleType:
    """`core/<name>.py` of the addon under test: of the enabled addon, or loaded without registering anything."""
    if PACKAGE in sys.modules:
        return importlib.import_module(f'{PACKAGE}.core.{name}')
    if 'retopro' not in sys.modules:           # the same stub that workers/_bootstrap.py makes for child Blenders
        stub = types.ModuleType('retopro')
        stub.__path__ = [addon_dir()]
        sys.modules['retopro'] = stub
    return importlib.import_module(f'retopro.core.{name}')


# -- mesh building blocks --------------------------------------------------------------------------------------------

@functools.lru_cache(maxsize=4)
def _ico(level: int) -> tuple[np.ndarray, np.ndarray]:
    """Unit icosphere, float64: 20 * 4^level triangles."""
    t = (1 + 5 ** .5) / 2
    v = np.array([(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
                  (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)], np.float64)
    f = np.array([(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
                  (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11),
                  (6, 2, 10), (8, 6, 7), (9, 8, 1)], np.int64)
    v = _unit(v)
    for _ in range(level):
        n = len(v)
        half = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
        keys, index = np.unique(half.min(1) * n + half.max(1), return_inverse=True)
        v = np.vstack([v, _unit(v[keys // n] + v[keys % n])])
        x, y, z = (n + index.reshape(3, -1))
        a, b, c = f.T
        f = np.concatenate([np.stack(q, 1) for q in ((a, x, z), (b, y, x), (c, z, y), (x, y, z))])
    v.setflags(write=False)
    f.setflags(write=False)
    return v, f


def _grid(nu: int, nv: int, wrap: bool) -> np.ndarray:
    """Triangles of a grid of nu x nv cells with alternating diagonals; column first."""
    width = nu if wrap else nu + 1
    j, i = np.meshgrid(np.arange(nv), np.arange(nu), indexing='ij')
    i, j = i.ravel(), j.ravel()
    k = (i + 1) % nu if wrap else i + 1
    a, b, c, d = i + j * width, k + j * width, k + (j + 1) * width, i + (j + 1) * width
    odd = ((i + j) % 2).astype(bool)[:, None]
    first = np.where(odd, np.stack([a, b, c], 1), np.stack([a, b, d], 1))
    second = np.where(odd, np.stack([a, c, d], 1), np.stack([b, c, d], 1))
    return np.stack([first, second], 1).reshape(-1, 3)


def _finish(v: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.ascontiguousarray(v, np.float32) + 0.0, np.ascontiguousarray(f, np.int32)      # + 0.0 removes -0.0


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-300)


def _turn(v: np.ndarray) -> np.ndarray:
    """(x, y, z) -> (y, -x, z): a rotation, so winding and normals stay right."""
    return np.stack([v[:, 1], -v[:, 0], v[:, 2]], 1)


def _mirror_exact(co: np.ndarray, key: np.ndarray) -> np.ndarray:
    """Remove rounding differences: make `co` exactly symmetric in x. `key` is symmetric up to rounding."""
    k = np.rint(key * 1e7).astype(np.int64)
    m = k * (-1, 1, 1)
    order, mirrored = np.lexsort(k.T), np.lexsort(m.T)
    if not np.array_equal(k[order], m[mirrored]):
        raise AssertionError('the base mesh is not symmetric in x')
    partner = np.empty(len(k), np.int64)
    partner[order] = mirrored
    out = np.array(co, np.float32) + 0.0
    right = np.flatnonzero(k[:, 0] > 0)
    out[partner[right]] = out[right] * np.float32((-1, 1, 1))
    out[k[:, 0] == 0, 0] = 0.0
    return out


def _area(co: np.ndarray, tris: np.ndarray) -> float:
    p = co.astype(np.float64)[tris]
    return float(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1).sum() / 2)


# -- surfaces: project(points) -> (points on the surface, unit normals), float64, in the study's coordinates ---------

_SQUASH = np.array([1, .8, 1.15])


def _bumps(d: np.ndarray) -> np.ndarray:
    """The study's `disp`: head-like bumps on a sphere. `d` are directions."""
    p = _unit(d)

    def bump(c, s, h):
        return h * np.exp(-((p - _unit(np.array(c, float))) ** 2).sum(1) / s ** 2)
    r = (1 + bump((1, 0, 0), .18, .22) + bump((1, .38, .3), .22, -.10) + bump((1, -.38, .3), .22, -.10)
         + bump((1, 0, -.45), .28, .10) + bump((0, 1, 0), .2, .12) + bump((0, -1, 0), .2, .12)
         + .03 * np.sin(5 * p[:, 2]) * np.cos(4 * p[:, 1]))
    return p * r[:, None] * _SQUASH


def _frame(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two unit tangents for each unit normal."""
    axis = np.eye(3)[np.abs(n).argmin(1)]
    u = _unit(np.cross(axis, n))
    return u, np.cross(n, u)


def _on_blob_direction(d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = _unit(d)
    u, v = _frame(d)
    h = 1e-5
    n = np.cross(_bumps(d + h * u) - _bumps(d - h * u), _bumps(d + h * v) - _bumps(d - h * v))
    return _bumps(d), _unit(n)


def _on_blob(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return _on_blob_direction(p / _SQUASH)


def _on_sphere(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return _unit(p), _unit(p)


_CAPSULE_R, _CAPSULE_L = .5, 3.0


def _on_capsule(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    core = np.zeros_like(p)
    core[:, 2] = np.clip(p[:, 2], -_CAPSULE_L / 2, _CAPSULE_L / 2)
    n = _unit(p - core)
    return core + _CAPSULE_R * n, n


def _on_box(half: tuple[float, float, float]):
    size = np.array(half)

    def project(p):
        q = np.clip(p, -size, size)
        axis = (np.abs(p) / size).argmax(1)
        row = np.arange(len(p))
        side = np.where(p[row, axis] < 0, -1.0, 1.0)
        n = np.zeros_like(q)
        n[row, axis] = side
        q[row, axis] = side * size[axis]
        return q, n
    return project


_EYE_DIR, _EYE_R = (1, 0, .55), .16


def _eye_centre() -> np.ndarray:
    return _bumps(np.array([_EYE_DIR], float))[0] * .97


_SMALL_CENTRE, _SMALL_R = np.array([2.2, 0, 0]), .3


def _on_small_sphere(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = _unit(p - _SMALL_CENTRE)
    return _SMALL_CENTRE + _SMALL_R * n, n


# -- meshes ----------------------------------------------------------------------------------------------------------

def sphere(level: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """Unit icosphere, 81920 triangles."""
    return _finish(*_ico(level))


def capsule() -> tuple[np.ndarray, np.ndarray]:
    """An arm along z: radius 0.5, straight part 3 long, closed."""
    nu, nz, nc, r, length = 160, 240, 40, _CAPSULE_R, _CAPSULE_L
    th = np.pi / 2 * np.arange(1, nc) / nc
    rad = np.concatenate([r * np.sin(th), np.full(nz + 1, r), r * np.sin(th[::-1])])
    z = np.concatenate([-length / 2 - r * np.cos(th), -length / 2 + length * np.arange(nz + 1) / nz,
                        length / 2 + r * np.cos(th[::-1])])
    ph = 2 * np.pi * np.arange(nu) / nu
    v = np.stack([np.outer(rad, np.cos(ph)), np.outer(rad, np.sin(ph)), np.repeat(z[:, None], nu, 1)], 2).reshape(-1, 3)
    n, last, i = len(v), (len(rad) - 1) * nu, np.arange(nu)
    k = (i + 1) % nu
    v = np.vstack([v, [(0, 0, -length / 2 - r), (0, 0, length / 2 + r)]])
    f = np.vstack([_grid(nu, len(rad) - 1, True), np.stack([np.full(nu, n), k, i], 1),
                   np.stack([np.full(nu, n + 1), last + i, last + k], 1)])
    return _finish(v, f)


def blob(level: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """Head-like: nose, two eye sockets, mouth, two ears. Turned, exactly symmetric in x, 81920 triangles."""
    d, f = _ico(level)
    co, tris = _finish(_turn(_bumps(d)), f)
    return _mirror_exact(co, _turn(d)), tris


def cube(n: int = 40, half: tuple[float, float, float] = (1, 1, 1)) -> tuple[np.ndarray, np.ndarray]:
    """Closed box with sharp edges, n x n cells per side."""
    g = np.arange(n + 1)
    a, b = np.meshgrid(g, g, indexing='ij')
    points, tris = [], []
    for axis in range(3):
        for side in (0, n):
            p = np.empty((a.size, 3), np.int64)
            p[:, axis], p[:, (axis + 1) % 3], p[:, (axis + 2) % 3] = side, a.ravel(), b.ravel()
            i, j = np.meshgrid(np.arange(n), np.arange(n), indexing='ij')
            q = (i * (n + 1) + j).ravel() + len(points) * len(p)
            c = np.stack([q, q + n + 1, q + n + 2, q + 1], 1)
            t = np.concatenate([c[:, [0, 1, 2]], c[:, [0, 2, 3]]])
            points.append(p)
            tris.append(t if side else t[:, ::-1])
    p = np.concatenate(points)
    keys, first, index = np.unique(p @ np.array([(n + 1) ** 2, n + 1, 1]), return_index=True, return_inverse=True)
    return _finish((p[first] * 2 / n - 1) * np.array(half, float), index.ravel()[np.concatenate(tris)])


def thin_plate(n: int = 60) -> tuple[np.ndarray, np.ndarray]:
    """Closed plate of 2 x 2 x 0.04: two sheets much closer together than a quad edge."""
    return cube(n, (1, 1, .02))


_RIM_Z = .6


def bowl(nu: int = 160, nv: int = 110) -> tuple[np.ndarray, np.ndarray]:
    """Unit sphere without its cap above z = 0.6: one sheet, one opening, rim length 5.03."""
    th = np.linspace(np.pi, math.acos(_RIM_Z), nv + 1)[1:]
    ph = 2 * np.pi * np.arange(nu) / nu
    v = np.stack([np.outer(np.sin(th), np.cos(ph)), np.outer(np.sin(th), np.sin(ph)),
                  np.repeat(np.cos(th)[:, None], nu, 1)], 2).reshape(-1, 3)
    i = np.arange(nu)
    f = np.vstack([_grid(nu, nv - 1, True), np.stack([np.full(nu, len(v)), (i + 1) % nu, i], 1)])
    return _finish(np.vstack([v, [(0, 0, -1)]]), f)


def eye_in_head() -> tuple[np.ndarray, np.ndarray]:
    """The blob plus an eyeball half sunk into its forehead: two islands, turned, exactly symmetric in x.

    There is one eyeball, in the mirror plane: that is the only way to have two islands and a symmetric shape."""
    co, tris = blob()
    d, f = _ico(4)
    ball = _mirror_exact(_turn(_eye_centre() + _EYE_R * d), _turn(d))
    return np.vstack([co, ball]), np.vstack([tris, (f + len(co)).astype(np.int32)])


def eyeball_centre() -> np.ndarray:
    """Centre of the eyeball of `eye_in_head`, as it is in the mesh."""
    return _turn(_eye_centre()[None])[0]


def two_spheres() -> tuple[np.ndarray, np.ndarray]:
    """Radius 1 at the origin and radius 0.3 at (2.2, 0, 0): two islands that do not touch."""
    a, f = _ico(6)
    b, g = _ico(5)
    return _finish(np.vstack([a, _SMALL_CENTRE + _SMALL_R * b]), np.vstack([f, g + len(a)]))


def dirty() -> tuple[np.ndarray, np.ndarray]:
    """A 5120-triangle sphere with one of each defect of the health check:

    two holes (6 edges, and 18 or fewer), one fin on an inner edge (non-manifold), 40 flipped triangles, 3 triangles
    that are there twice, one zero-area triangle, an unwelded patch, a small loose island and 2 loose vertices."""
    v, f = _ico(4)
    v, f = v.copy(), f.copy()
    centre = v[f].mean(1)

    def touching(vertex):
        return (f == vertex).any(1)

    def top(direction, count):                 # the triangles closest to a direction
        return np.argsort(-(centre @ _unit(np.array(direction, float))), kind='stable')[:count]
    valence = np.bincount(f.ravel())
    six = np.flatnonzero(valence == 6)
    pole = six[v[six, 2].argmax()]
    keep = ~touching(pole)                     # hole 1
    keep[top((0, 0, -1), 10)] = False          # hole 2
    flipped = top((1, 0, 0), 40)
    f[flipped] = f[flipped][:, ::-1]
    twice = f[top((-1, 0, 0), 3)]
    patch = top((0, 1, 0), 20)                 # unwelded: its own copies of its vertices
    own, index = np.unique(f[patch], return_inverse=True)
    n = len(v)
    v = np.vstack([v, v[own]])
    f[patch] = index.reshape(-1, 3) + n
    a, b, _ = f[top((0, -1, 0), 1)[0]]
    n = len(v)
    v = np.vstack([v, [v[a] * 1.3], [v[b]]])                   # fin tip, corner of the zero-area triangle
    extra = [(a, b, n), (b, a, n + 1)]
    small, g = _ico(1)
    f = np.vstack([f[keep], twice, extra, g + len(v)])
    v = np.vstack([v, small * .05 + (1.5, 0, 0)])
    used, index = np.unique(f, return_inverse=True)            # drop what the holes left over, then add two loose ones
    return _finish(np.vstack([v[used], [(0, 0, 0), (1.2, 1.2, 0)]]), index.reshape(-1, 3))


def sculpt(n_tris: int = 300000) -> tuple[np.ndarray, np.ndarray]:
    """The turned blob with at least `n_tris` triangles and skin-like detail: amplitude 0.5%, wavelength 3% of the
    diagonal. Exactly symmetric in x. See `sculpt_color` for its colours."""
    level = max(3, math.ceil(math.log(max(n_tris, 20) / 20, 4) - 1e-9))
    d, f = _ico(level)
    p, n = _on_blob_direction(d)
    p, n = _turn(p), _turn(n)
    diagonal = float(np.linalg.norm(np.ptp(p, axis=0)))
    rng = np.random.default_rng(SEED)
    waves = _unit(rng.normal(size=(6, 3))) * 2 * np.pi / (.03 * diagonal)
    height = sum(np.cos(kx * p[:, 0]) * np.sin(ky * p[:, 1] + kz * p[:, 2] + phase)        # even in x
                 for (kx, ky, kz), phase in zip(waves, rng.uniform(0, 2 * np.pi, 6)))
    height *= .005 * diagonal / np.abs(height).max()
    return _mirror_exact(p + n * height[:, None], _turn(d)), f.astype(np.int32)


def sculpt_color(co: np.ndarray) -> np.ndarray:
    """RGB of the point colour attribute `Col`, scene linear, float32: 0.5 + 0.4 * sin(4 * position)."""
    return (.5 + .4 * np.sin(4 * np.asarray(co, np.float64))).astype(np.float32)


# -- strokes ---------------------------------------------------------------------------------------------------------

def make_stroke(stroke_id: int, kind: str, points, normals, *, closed: bool = False, radius: float = 0.0,
                radius_in_edges: float | None = None, size_multiplier: float = 0.5, strength: float = 1.0):
    """A `Stroke` that obeys the contract: SEAM gets radius 0, only DENSITY gets a size multiplier."""
    in_edges = radius_in_edges is not None and kind in ('FLOW', 'LOOP')
    return core_module('exchange').Stroke(
        id=stroke_id, kind=kind, closed=closed, mirrored=False, strength=strength,
        radius=0.0 if kind == 'SEAM' else float(radius_in_edges if in_edges else radius), radius_in_edges=in_edges,
        size_multiplier=float(size_multiplier) if kind == 'DENSITY' else 1.0,
        points=np.ascontiguousarray(points, np.float32) + 0.0, normals=np.ascontiguousarray(normals, np.float32) + 0.0,
        member_ids=(stroke_id,))


def mirrored(stroke, new_id: int | None = None):
    """The copy across x = 0, as the addon sends it when symmetry is on."""
    flip = np.float32((-1, 1, 1))
    return core_module('exchange').Stroke(
        id=stroke.id if new_id is None else new_id, kind=stroke.kind, closed=stroke.closed, mirrored=True,
        strength=stroke.strength, radius=stroke.radius, radius_in_edges=stroke.radius_in_edges,
        size_multiplier=stroke.size_multiplier, points=stroke.points * flip + 0.0, normals=stroke.normals * flip + 0.0,
        member_ids=stroke.member_ids)


@functools.lru_cache(maxsize=None)
def _asset_area(name: str) -> float:
    return _area(*globals()[name]())


def _build(asset, project, lines, *, turn=False, radius_in_edges=None, jitter=0.0, quads=5000, size_multiplier=.5):
    """`lines`: (kind, points, closed, world radius) in the study's coordinates."""
    rng = np.random.default_rng(SEED)
    sigma = jitter * math.sqrt(_asset_area(asset) / quads) if jitter else 0.0
    out = []
    for i, (kind, points, closed, radius) in enumerate(lines, 1):
        p, n = project(np.asarray(points, np.float64))
        if sigma:
            u, v = _frame(n)
            noise = rng.normal(0, sigma, (2, len(p), 1))
            p, n = project(p + noise[0] * u + noise[1] * v)
        if turn:
            p, n = _turn(p), _turn(n)
        out.append(make_stroke(i, kind, p, n, closed=closed, radius=radius, radius_in_edges=radius_in_edges,
                               size_multiplier=size_multiplier))
    return out


def _check(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f'unknown stroke kind {kind!r}')
    return kind


def _lonlat(lon, lat) -> np.ndarray:
    lon, lat = np.broadcast_arrays(lon, lat)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], 1)


def _ring(c, ry: float, rz: float, n: int = 160) -> np.ndarray:
    """The study's `loop`: directions on an ellipse around direction c."""
    c = _unit(np.array(c, float))
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    e1 = _unit(np.cross((0, 0, 1), c))
    e2 = np.cross(c, e1)
    return c + np.outer(np.cos(t) * ry, e1) + np.outer(np.sin(t) * rz, e2)


def _turn_z(n: int, end: bool = False) -> np.ndarray:
    return np.linspace(0, 2 * np.pi, n, endpoint=end)


def sphere_strokes(kind: str = 'FLOW', *, jitter: float = 0.0, **options) -> list:
    """One S-curve on the +X side; LOOP is the same curve, open, as in the study. DENSITY: a short stroke at +X with
    radius 0.6. SEAM: the equator, closed."""
    if _check(kind) == 'DENSITY':
        line = ('DENSITY', _lonlat(np.linspace(-.05, .05, 12), 0.0), False, .6)
    elif kind == 'SEAM':
        line = ('SEAM', _lonlat(_turn_z(200), 0.0), True, 0)
    else:
        s = np.linspace(-1.1, 1.1, 300 if jitter else 200)       # the study's jitter runs had 300 points
        line = (kind, _lonlat(s, .5 * np.sin(1.8 * s)), False, .3)
    return _build('sphere', _on_sphere, [line], jitter=jitter, **options)


def capsule_strokes(kind: str = 'FLOW', **options) -> list:
    """FLOW: a 45 degree helix. LOOP and SEAM: a slightly tilted ring. DENSITY: a short stroke across the middle."""
    if _check(kind) == 'FLOW':
        ph = np.linspace(-2, 2, 200)
        line = (kind, np.stack([.5 * np.cos(ph), .5 * np.sin(ph), ph * .5], 1), False, .3)
    elif kind == 'DENSITY':
        ph = np.linspace(-.3, .3, 20)
        line = (kind, np.stack([.5 * np.cos(ph), .5 * np.sin(ph), 0 * ph], 1), False, .5)
    else:
        ph = _turn_z(240)
        line = (kind, np.stack([.5 * np.cos(ph), .5 * np.sin(ph), .37 + .12 * np.sin(ph)], 1), True, .15)
    return _build('capsule', _on_capsule, [line], **options)


_BLOB_RINGS = (((1, .38, .3), .27, .2), ((1, -.38, .3), .27, .2), ((1, 0, -.45), .36, .2))


def blob_strokes(kind: str = 'LOOP', **options) -> list:
    """The three rings around both eyes and the mouth, as FLOW, LOOP or SEAM. DENSITY: a short stroke below the nose
    bridge with radius 0.55."""
    if _check(kind) == 'DENSITY':
        s = np.linspace(-.05, .05, 12)
        lines = [(kind, _bumps(np.stack([1 + 0 * s, s, .1 + 0 * s], 1)), False, .55)]
    else:
        lines = [(kind, _bumps(_ring(*r)), True, .12) for r in _BLOB_RINGS]
    return _build('blob', _on_blob, lines, turn=True, **options)


def cube_strokes(kind: str = 'LOOP', **options) -> list:
    """LOOP and SEAM: a band round the four sides at z = 0.23. FLOW: a diagonal across the +X face. DENSITY: a short
    stroke on +X."""
    u = np.linspace(-.7, .7, 60)
    if _check(kind) == 'FLOW':
        line = (kind, np.stack([0 * u + 1, u, u], 1), False, .25)
    elif kind == 'DENSITY':
        line = (kind, np.stack([0 * u + 1, .2 * u, 0 * u], 1), False, .4)
    else:
        s, one = np.linspace(-1, 1, 40, endpoint=False), np.ones(40)
        xy = np.concatenate([np.stack(q, 1) for q in ((one, s), (-s, one), (-one, -s), (s, -one))])
        line = (kind, np.column_stack([xy, np.full(160, .23)]), True, .1)
    return _build('cube', _on_box((1, 1, 1)), [line], **options)


def thin_plate_strokes(kind: str = 'FLOW', **options) -> list:
    """A 30 degree line on the upper side only (the study's `plane` scene). LOOP and SEAM: a circle there."""
    if _check(kind) in ('LOOP', 'SEAM'):
        ph = _turn_z(160)
        line = (kind, np.stack([.5 * np.cos(ph), .5 * np.sin(ph), 0 * ph + 1], 1), True, .15)
    else:
        t, a = np.linspace(-.6, .6, 60), math.radians(30)
        line = (kind, np.stack([t * math.cos(a), t * math.sin(a), 0 * t + 1], 1), False, .25)
    return _build('thin_plate', _on_box((1, 1, .02)), [line], **options)


def bowl_strokes(kind: str = 'LOOP', **options) -> list:
    """LOOP and SEAM: a ring at half height. FLOW and DENSITY: a slanted line on the +X side."""
    if _check(kind) in ('LOOP', 'SEAM'):
        line = (kind, _lonlat(_turn_z(200), -.2), True, .2)
    else:
        s = np.linspace(-.6, .6, 100)
        line = (kind, _lonlat(s, -.3 + .5 * s), False, .3)
    return _build('bowl', _on_sphere, [line], **options)


def eye_in_head_strokes(kind: str = 'LOOP', **options) -> list:
    """A ring on the lid, all around the eyeball. The eyeball lies within its radius but is another island."""
    _check(kind)
    return _build('eye_in_head', _on_blob, [(kind, _bumps(_ring(_EYE_DIR, .27, .2)), True, .12)], turn=True, **options)


def two_spheres_strokes(kind: str = 'DENSITY', **options) -> list:
    """DENSITY: paint that covers the whole small sphere and nothing of the large one, as a spiral from pole to pole.
    The other kinds: a ring round the small sphere."""
    if _check(kind) == 'DENSITY':
        s = np.linspace(-1, 1, 240)
        line = (kind, _SMALL_CENTRE + _SMALL_R * _lonlat(3 * np.pi * s, np.pi / 2 * .97 * s), False, .3)
    else:
        line = (kind, _SMALL_CENTRE + _SMALL_R * _lonlat(_turn_z(120), 0.0), True, .1)
    return _build('two_spheres', _on_small_sphere, [line], **options)


def dirty_strokes(kind: str = 'FLOW', **options) -> list:
    """The S-curve of the sphere."""
    return sphere_strokes(kind, **options)


def sculpt_strokes(**options) -> list:
    """What an artist draws on `sculpt`: LOOP rings around both eyes and the mouth, one FLOW line down the side of the
    head at positive x, one DENSITY stroke across the mouth that crosses x = 0 in its middle, and one SEAM down the back
    at x = 0. They lie on the smooth blob, so within 0.5% of the diagonal of the sculpt's surface."""
    lines = [('LOOP', _bumps(_ring(*r)), True, .12) for r in _BLOB_RINGS]
    lat = np.radians(np.linspace(50, -45, 80))
    lines.append(('FLOW', _bumps(_lonlat(math.radians(68), lat)), False, .3))          # just in front of the ear
    s = np.linspace(-.3, .3, 41)
    lines.append(('DENSITY', _bumps(np.stack([1 + 0 * s, s, -.45 + 0 * s], 1)), False, .2))
    lat = np.radians(np.linspace(88, -80, 160))
    lines.append(('SEAM', _bumps(np.stack([-np.cos(lat), 0 * lat, np.sin(lat)], 1)), False, 0))
    return _build('blob', _on_blob, lines, turn=True, **options)


# -- Blender ---------------------------------------------------------------------------------------------------------

def to_object(name: str, co, tris, *, color=None):
    """New mesh object with identity transform in the scene collection, neither selected nor active. The mesh is not
    validated, so that defects stay. `color` (n, 3) becomes the float point colour attribute `Col`."""
    import bpy
    co, tris = np.ascontiguousarray(co, np.float32), np.ascontiguousarray(tris, np.int32)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co))
    me.loops.add(tris.size)
    me.polygons.add(len(tris))
    me.vertices.foreach_set('co', co.ravel())
    me.loops.foreach_set('vertex_index', tris.ravel())
    me.polygons.foreach_set('loop_start', np.arange(0, tris.size, 3, dtype=np.int32))
    me.update(calc_edges=True)
    if color is not None:
        rgba = np.ones((len(co), 4), np.float32)
        rgba[:, :3] = color
        me.color_attributes.new('Col', 'FLOAT_COLOR', 'POINT').data.foreach_set('color', rgba.ravel())
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def sculpt_object(name: str = 'Sculpt', n_tris: int = 300000):
    """`sculpt(n_tris)` as an object with its colour attribute `Col`."""
    co, tris = sculpt(n_tris)
    return to_object(name, co, tris, color=sculpt_color(co))
