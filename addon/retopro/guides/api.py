# SPDX-License-Identifier: GPL-3.0-or-later
"""Guide strokes for the other packages (ARCHITECTURE section 8.4)."""
from __future__ import annotations

import hashlib
import math

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from ..core import mesh_bridge, runtime
from ..core.constants import KINDS
from ..core.exchange import Stroke, nominal_edge, surface_area
from ..core.job import JobError
from ..core.scene import find_guides, settings, symmetry_plane, world_diagonal
from . import curves, gpencil
from .curves import Line

_JOINED = ('LOOP', 'SEAM')                  # kinds whose pieces are joined
_off_centre: dict[int, int] = {}            # session_uid of a guide object -> loops that cross the plane off-centre
# session_uid of a guide object -> id -> (kind, reason) of the strokes that its last `extract` could not use
_dropped: dict[int, dict[int, tuple[str, str]]] = {}


def _source(context):
    from ..source import api as source_api
    return source_api.get_source(context)


def ensure(context):
    """The guide object of the current source. Creates and links it when there is none."""
    source = _source(context)
    if source is None:
        raise JobError("Pick a high-res mesh first")
    return gpencil.ensure_object(context, source)


# ------------------------------------------------------------------------------------------- lookups

def counts(context) -> dict[str, int]:
    """Number of drawn strokes per kind. Cheap. The material decides the kind, because it is what the artist sees."""
    ob = find_guides(context)
    return gpencil.count_strokes(ob) if ob is not None else dict.fromkeys(KINDS, 0)


def has_strokes(context, kinds=KINDS) -> bool:
    """True when at least one stroke of these kinds was drawn. Cheap."""
    present = counts(context)
    return any(present[kind] for kind in kinds)


def stroke_ids(context) -> set[int]:
    """Ids of all stamped strokes that exist now. Cheap."""
    ob = find_guides(context)
    return gpencil.ids(ob) if ob is not None else set()


def is_drawing(context) -> bool:
    """True while the draw tool is in use, or was not finished properly. Cheap."""
    return bool(gpencil.live_record(context) or settings(context).guides.session_json
                or (context.mode == gpencil.DRAW_MODE and gpencil.in_draw_mode(context, find_guides(context))))


def dropped(context, kinds=KINDS) -> dict[int, tuple[str, str]]:
    """Id -> (kind, reason) of the drawn strokes of these kinds that the last `extract` could not use: 'off_surface'
    when most of the stroke lies beside the surface, 'too_few_quads' when it is shorter than a quad. Cheap."""
    ob = find_guides(context)
    found = _dropped.get(ob.session_uid, {}) if ob is not None else {}
    return {i: entry for i, entry in found.items() if entry[0] in kinds}


def off_centre_loops(context) -> int:
    """Number of closed loops that cross the mirror plane off-centre, as of the last `extract` or `finish_drawing`.
    0 while nothing is mirrored. Cheap."""
    if not _mirrors(context):
        return 0
    ob = find_guides(context)
    return _off_centre.get(ob.session_uid, 0) if ob is not None and has_strokes(context, ('LOOP',)) else 0


# ------------------------------------------------------------------------------------------- strokes

def add_stroke(context, kind: str, points_world, *, closed: bool = False, strength: float = 1.0,
               influence: float = 5.0, density: float = 0.5, radius_world: float = 0.0) -> int:
    """Add a stroke from world-space points and return its id. For tests and scripts.

    `radius_world` 0 means the width that the marker would draw."""
    if kind not in KINDS:
        raise ValueError(f"Unknown guide type '{kind}'")
    points = np.asarray(points_world, np.float64).reshape(-1, 3)
    if len(points) < (3 if closed else 1) or not np.isfinite(points).all():
        raise ValueError("A stroke needs finite points, and a closed one at least 3 of them")
    ob = ensure(context)
    context.view_layer.update()                         # else a new object has no world matrix yet
    gpencil.stamp_with_settings(context, ob)
    if radius_world <= 0.0:
        share = settings(context).guides.density_radius if kind == 'DENSITY' else gpencil.LINE_WIDTH / 2
        radius_world = share * world_diagonal(ob.parent or _source(context))
    return gpencil.add(ob, kind, points, closed=closed, radius_world=radius_world, strength=strength,
                       influence=influence, density=density)


class _Surface:
    """The evaluated source in world space, for snapping."""

    def __init__(self, context, source) -> None:
        co, tris = mesh_bridge.world_triangles(context, source)
        self.area = surface_area(co, tris)
        self.tree = BVHTree.FromPolygons(co.tolist(), tris.tolist(), all_triangles=True)

    def snap(self, points: np.ndarray, near: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(points, normals, distances) of the nearest places. `near` is a guess that makes the search faster."""
        where, normals, distances = np.empty_like(points), np.empty_like(points), np.empty(len(points))
        find = self.tree.find_nearest
        for i, p in enumerate(points.tolist()):
            hit = find(p, near)
            if hit[0] is None:
                hit = find(p)
            where[i], normals[i], distances[i] = hit[0], hit[1], hit[3]
        return where, normals, distances


def _dab(points: np.ndarray, surface: _Surface, spacing: float) -> np.ndarray:
    """A single click with the density marker, as a very short stroke."""
    centre, normal, _distance = surface.snap(points.mean(0, keepdims=True), spacing)
    along = np.array(Vector(normal[0]).orthogonal().normalized())
    return centre[0] + np.outer((-spacing, 0.0, spacing), along)


def _read_runs(ob, kinds, surface: _Surface, spacing: float, limit: float) -> list[tuple[str, Line]]:
    """Step 2: the drawn strokes on the surface, cut where they ran off it, evenly resampled.

    A stroke of which nothing is left is recorded in `_dropped`, because nobody else can tell the artist: it never
    reaches the engine, so no report names it."""
    result = []
    lost = _dropped[ob.session_uid] = {}
    for drawn in gpencil.read_strokes(ob, kinds):
        on = surface.snap(drawn.points, limit)[2] <= limit
        made = len(result)
        points, closed = drawn.points, drawn.cyclic and len(drawn.points) > 2
        if closed and not on.all():
            start = int(np.argmin(on))                  # begin the open pieces of a cut ring at a gap
            points, on, closed = np.roll(points, -start, axis=0), np.roll(on, -start), False
        edges = np.flatnonzero(np.diff(np.concatenate(([False], on, [False])).astype(np.int8)))
        values = {'strength': drawn.strength, 'influence': drawn.influence, 'density': drawn.density,
                  'radius': drawn.radius}
        for first, last in edges.reshape(-1, 2).tolist():
            run = points[first:last]
            if curves.length(run, closed) < 2.0 * spacing:
                if drawn.kind != 'DENSITY' or len(edges) > 2:
                    continue                            # an accidental click, or a crumb at the silhouette
                run, closed = _dab(run, surface, spacing), False
            run = curves.resample(run, spacing, closed)
            run = curves.resample(surface.snap(run, limit)[0], spacing, closed)
            if run is not None:
                result.append((drawn.kind, Line(run, closed, (drawn.id,), values, curves.length(run, closed))))
        if len(result) == made:
            # Mostly beside the surface (the source was reshaped or the stroke drawn past it), or shorter than a quad.
            lost[drawn.id] = (drawn.kind, 'off_surface' if not len(on) or on.mean() < 0.5 else 'too_few_quads')
    return result


def _finish_line(kind: str, line: Line, surface: _Surface, spacing: float, limit: float) -> tuple[Line, np.ndarray] | None:
    """Steps 4 and 5: close, resample evenly, smooth lightly, snap. Returns the line and its normals."""
    points, closed = line.points, line.closed
    if not closed and kind != 'DENSITY':
        closed = (curves.length(points) > 6.0 * spacing
                  and float(np.linalg.norm(points[0] - points[-1])) <= 1.5 * spacing)
    points = curves.resample(points, spacing, closed)
    if points is None:
        return None
    points, normals, _distance = surface.snap(curves.smooth(points, 2, closed), limit)
    return Line(points, closed, line.ids, line.values, line.longest, line.pieces, line.mirrored), normals


def _to_stroke(kind: str, line: Line, normals: np.ndarray) -> Stroke:
    """Step 6. The numbers are rounded to float32 here, so that the guides file returns exactly the same ones."""
    def single(value: float, low: float = 0.0, high: float = math.inf) -> float:
        return float(np.float32(min(max(value, low), high)))
    values = line.values
    pulls = kind in ('FLOW', 'LOOP')
    return Stroke(
        id=line.ids[0], kind=kind, closed=line.closed, mirrored=line.mirrored,
        strength=single(values['strength'], 0.0, 1.0),
        radius=single(values['influence']) if pulls else single(values['radius']) if kind == 'DENSITY' else 0.0,
        radius_in_edges=pulls, size_multiplier=single(values['density'], 0.25, 2.0) if kind == 'DENSITY' else 1.0,
        points=line.points.astype(np.float32), normals=normals.astype(np.float32), member_ids=line.ids)


def _mirrors(context) -> bool:
    root = settings(context)
    return root.guides.mirror_x or root.generate.symmetry_x


def _mirror(kind: str, lines: list[Line], plane, surface: _Surface, spacing: float, limit: float,
            diagonal: float, ring_gap: float) -> tuple[list[Line], int]:
    """Step 7: the mirrored copies of these lines, joined to them where they meet. Also counts off-centre loops."""
    normal, offset = np.array(plane[:3]), plane[3]
    drawn = np.concatenate([line.points for line in lines])
    # With symmetry the engine keeps only the +X side (contract section 11). A copy that lands there counts as drawn
    # twice only when a stroke was drawn THERE: the stroke on -X that it comes from is cut away, so it must not
    # suppress its own copy, however close to the plane it runs.
    everywhere, kept_side = curves.Near(drawn), curves.Near(drawn[drawn @ normal - offset >= 0.0])
    result, off_centre = [], 0
    for line in lines:
        copies = []
        # A line along the plane is its own mirror image. The engine keeps such a Flow or Loop stroke whole, but it
        # cuts a Density stroke like any other, so that one always gets its copy.
        centre_line = kind != 'DENSITY' and np.abs(line.points @ normal - offset).max() <= 2.5 * spacing
        if not centre_line:
            for run, closed in curves.split_at_plane(line.points, line.closed, normal, offset):
                run = curves.resample(run - 2.0 * np.outer(run @ normal - offset, normal), spacing, closed)
                if run is None:
                    continue
                run = surface.snap(run, limit)[0]
                others = kept_side if float((run @ normal - offset).mean()) > 0.0 else everywhere
                # Two almost equal Flow or Loop lines would fight each other. Paint that overlaps does not, so of a
                # Density stroke only a copy that adds nothing is left out: the rest of it would not be painted.
                if others.share(run, 4.0 * spacing) >= (1.0 if kind == 'DENSITY' else 0.7):
                    continue                            # both sides were drawn, or a ring centred on the plane
                copies.append(Line(run, closed, line.ids, line.values, line.longest, mirrored=True))
        if kind == 'LOOP' and line.closed and any(not copy.closed for copy in copies):
            off_centre += 1                             # it crosses the plane, and a second ring would cross this one
            copies = []
        if kind in _JOINED and copies and not line.closed:
            result += curves.join([line, *copies], spacing, diagonal, ring_gap)
        else:
            result += [line, *copies]
    return result, off_centre


def _extract(context, source, ob, kinds, spacing: float, mirror: bool, surface: _Surface) -> list[Stroke]:
    diagonal, ring_gap = world_diagonal(source), settings(context).guides.ring_gap
    limit = max(spacing, 0.02 * diagonal)
    plane = symmetry_plane(source) if mirror else None
    runs = _read_runs(ob, kinds, surface, spacing, limit)
    strokes = []
    for kind in KINDS:
        lines = [line for other, line in runs if other == kind]
        if kind in _JOINED:
            lines = curves.join(lines, spacing, diagonal, ring_gap)
        finished = [f for line in lines if (f := _finish_line(kind, line, surface, spacing, limit)) is not None]
        if plane is not None:
            off_centre = 0
            if finished:
                known = {id(line): normals for line, normals in finished}
                lines, off_centre = _mirror(kind, [line for line, _normals in finished], plane, surface, spacing,
                                            limit, diagonal, ring_gap)
                # Lines that came back unchanged are ready. Copies and joined ones go through steps 4 and 5 once more.
                finished = [(line, known[id(line)]) if id(line) in known
                            else _finish_line(kind, line, surface, spacing, limit) for line in lines]
            if kind == 'LOOP' and kind in kinds:
                _off_centre[ob.session_uid] = off_centre
        strokes += [_to_stroke(kind, *f) for f in finished if f is not None]
    return strokes


def extract(context, *, kinds=KINDS, spacing: float, mirror: bool | None = None) -> list[Stroke]:
    """The strokes in world space, joined, resampled about `spacing` apart, snapped to the original surface and mirrored.

    `mirror` None means: when Mirror X or the symmetry of Generate is on. Hidden types are included."""
    if not spacing > 0.0:
        raise ValueError("The spacing must be above 0")
    source, ob = _source(context), find_guides(context)
    if source is None or ob is None:
        return []
    context.view_layer.update()
    gpencil.stamp_with_settings(context, ob)
    _dropped.pop(ob.session_uid, None)
    if not has_strokes(context, kinds):
        return []
    return _extract(context, source, ob, kinds, spacing, _mirrors(context) if mirror is None else mirror,
                    _Surface(context, source))


def _extract_loops(context, mirror: bool | None = None) -> list[Stroke]:
    """The LOOP strokes as Generate will send them with its present settings."""
    source, ob = _source(context), find_guides(context)
    if source is None or ob is None or not has_strokes(context, ('LOOP',)):
        return []
    context.view_layer.update()
    gpencil.stamp_with_settings(context, ob)
    surface = _Surface(context, source)
    spacing = 0.4 * nominal_edge(surface.area, settings(context).generate.target_quads)
    return _extract(context, source, ob, ('LOOP',), spacing, _mirrors(context) if mirror is None else mirror, surface)


def loop_radii(context) -> dict[int, float]:
    """World length / 2 pi of every closed Loop stroke, by id. Not for draw. {} when the source cannot be read."""
    try:
        strokes = _extract_loops(context)
    except (JobError, ValueError):
        return {}
    return {s.id: curves.length(s.points.astype(np.float64), True) / (2.0 * math.pi)
            for s in strokes if s.closed and not s.mirrored}


def update_off_centre(context) -> None:
    """Count again. Also done while nothing is mirrored, so that the warning is there when that changes."""
    ob = find_guides(context)
    if ob is None:
        return
    _off_centre.pop(ob.session_uid, None)
    try:
        _extract_loops(context, mirror=True)
    except (JobError, ValueError):
        pass                                            # nobody asked for the strokes now; Generate will say why


def _count_later() -> None:
    update_off_centre(bpy.context)
    runtime.tag_redraw()


def ring_gap_changed(context) -> None:
    """Count the off-centre loops again, because other strokes may be joined now. Reading a dense source takes too long
    for every step of a slider, so this waits until the slider rests."""
    stamp_new_strokes(context)                          # here, so that it belongs to the undo step of the setting
    cancel_count()
    bpy.app.timers.register(_count_later, first_interval=0.3)


def cancel_count() -> None:
    if bpy.app.timers.is_registered(_count_later):
        bpy.app.timers.unregister(_count_later)


def fingerprint(context, kinds) -> str:
    """Changes when a stroke of these kinds, its values, Mirror X or, for kinds that are joined, the Ring Close Gap
    change. '' without strokes. Not for draw.

    In local space, so moving the source changes nothing."""
    ob = find_guides(context)
    if ob is None:
        return ''
    gpencil.stamp_with_settings(context, ob)            # else a later stamp would look like a change
    strokes = gpencil.read_strokes(ob, kinds, world=False)
    if not strokes:
        return ''
    digest = hashlib.blake2b(digest_size=16)
    digest.update(b'mirror' if settings(context).guides.mirror_x else b'')
    if any(s.kind in _JOINED for s in strokes):
        digest.update(repr(settings(context).guides.ring_gap).encode())
    for s in strokes:
        values = {'FLOW': (s.strength, s.influence), 'LOOP': (s.strength, s.influence),
                  'DENSITY': (s.strength, s.density, s.radius), 'SEAM': ()}[s.kind]
        digest.update(repr((s.kind, s.cyclic, len(s.points), values)).encode())
        digest.update(s.points.astype(np.float32).tobytes())
    return digest.hexdigest()


def show_adherence(context, status: dict[int, str]) -> None:
    """Tint the strokes that were not followed, and half as strongly those that were partly. {} removes the tint."""
    ob = find_guides(context)
    if ob is not None:
        gpencil.tint(ob, {i for i, text in status.items() if text == 'not_followed'},
                     {i for i, text in status.items() if text == 'partly'})


# ------------------------------------------------------------------------------------------- drawing

def start_drawing(context, *, erase: bool = False) -> None:
    """Enter draw mode with the active marker, or with the eraser. Also continues an interrupted session."""
    source = _source(context)
    ob = ensure(context)
    context.view_layer.update()
    gpencil.begin(context, source, ob, erase=erase)


def ready_to_draw(context) -> bool:
    """False when drawing was interrupted, so that new strokes would miss the surface. Cheap."""
    return gpencil.ready(context, find_guides(context))


def is_erasing(context) -> bool:
    """True while the eraser is in use. Cheap."""
    return is_drawing(context) and gpencil.erasing(context)


def change_marker(context, *, size_only: bool = False) -> None:
    """Bring the brush in line with the settings after the marker or its size was changed."""
    source, ob = _source(context), find_guides(context)
    if source is None or ob is None:
        return
    if size_only:
        gpencil.resize_marker(context, source, ob)
    else:
        gpencil.update_marker(context, source, ob)


def stamp_new_strokes(context) -> None:
    """Fix the values of the strokes drawn since the last change of a setting."""
    ob = find_guides(context)
    if ob is not None:
        gpencil.stamp_with_settings(context, ob)


def show_kinds(context) -> None:
    """Apply Mirror X and the visibility switches to the guide object."""
    ob = find_guides(context)
    if ob is not None:
        gpencil.sync_display(context, ob)


def finish_drawing(context) -> None:
    """Leave draw mode and restore what drawing changed. Safe to call at any time."""
    if not is_drawing(context):
        return
    ob = gpencil.session_object(context)
    try:
        if ob is not None:
            gpencil.stamp_with_settings(context, ob)
            update_off_centre(context)                  # before `end`, which may put the source back into Sculpt Mode
    finally:
        gpencil.end(context, ob)
    if not has_strokes(context):
        gpencil.drop_marker_if_unused(context)


def clear(context, kind: str) -> int:
    """Delete all strokes of one kind, or 'ALL'. Returns how many there were."""
    ob = find_guides(context)
    if ob is None:
        return 0
    gpencil.stamp_with_settings(context, ob)
    removed = gpencil.remove_strokes(ob, kind)
    if kind in ('LOOP', 'ALL'):
        _off_centre.pop(ob.session_uid, None)
    if kind == 'ALL' and not is_drawing(context):
        gpencil.drop_marker_if_unused(context)
    return removed
