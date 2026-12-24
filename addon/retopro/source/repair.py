# SPDX-License-Identifier: GPL-3.0-or-later
"""Health check of the source and the fixed copy for the engine. Nothing here writes to the source."""
from __future__ import annotations

import json

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from ..core import mesh_bridge
from ..core.constants import KEY_COPY_KEY, KEY_SOURCE_KEY, PREPARED_SUFFIX
from ..core.job import JobError
from ..core.scene import link_beside
from . import diagnose
from .api import KEY_FIX, KEY_SHAPE, shape_text

MAX_HOLE_EDGES = 30
_MIN_COVERAGE = 0.2                 # parts inside others vanish on purpose, so this is only a guard against disaster
_WORK_SIZE = 100.0                  # longest side while repairing. The Remesh modifier takes no voxel below 0.0001


# -------------------------------------------------------------------------------------------- health

def check(context, source) -> dict:
    """The health report of ARCHITECTURE section 9.1, for the shape that the engine would get."""
    co, tris = mesh_bridge.world_triangles(context, source)
    _require_finite(source, co)
    report = diagnose.analyse(co, tris)
    matrix = source.matrix_world.to_3x3()
    lengths = [column.length for column in matrix.col]
    report['has_scale'] = max(lengths) - min(lengths) > 1e-4 * max(lengths) or matrix.determinant() < 0.0
    report['has_shape_keys'] = source.data.shape_keys is not None
    report['ok'] = diagnose.is_ok(report)
    return report


def _require_finite(source, co: np.ndarray) -> None:
    """Invalid coordinates compare as healthy everywhere, and the engine refuses them."""
    if not np.isfinite(co).all():
        raise JobError(f"'{source.name}' has vertices with invalid coordinates")


# ---------------------------------------------------------------------------------------------- copy

def remove_copy(props) -> None:
    """Delete the fixed copy of `props` (scene.retopro.source), if there is one.

    New Scene with Copy Settings or Linked Copy copies the settings, so another scene can point at the same copy. Then
    only this scene forgets it: deleting it would make the other scene remesh its unfixed source without a word."""
    copy = props.prepared
    props.prepared = None
    if copy is None or copy.retopro.role != 'PREPARED':             # only ours may go
        return
    scene = props.id_data
    if any(other != scene and other.retopro.source.prepared == copy for other in bpy.data.scenes):
        return
    _remove_object(copy)


def make_copy(context, source, source_key: str, method: str, voxels: int, drop_small: bool):
    """A repaired, hidden copy of `source`. Raises JobError, and then leaves nothing behind.

    The custom property KEY_FIX tells what happened: `method` ('CLEAN' or 'VOXEL'), `triangles`, `removed_pieces`,
    `closed_openings` (they had to be closed for the voxels), `coverage` (share of the surface that the voxels kept),
    and what is still wrong: `boundary_edges`, `holes`, `nonmanifold_edges`."""
    copy, me = None, mesh_bridge.flatten(context, source, source.name + PREPARED_SUFFIX)
    try:
        _keep_shape_only(me)
        to_work = _work_matrix(source, me)
        me.transform(to_work)
        info = {'method': 'CLEAN', 'removed_pieces': _clean(me, drop_small), 'closed_openings': False,
                'coverage': 1.0}
        report = _analyse(me)
        if report['triangles'] and (method == 'VOXEL' or (method == 'AUTO' and report['nonmanifold_edges'])):
            info['method'] = 'VOXEL'
            if report['holes']:                         # the modifier deletes a surface with an opening
                info['closed_openings'] = True
                _clean(me, False, max_hole=0)
            before = _face_samples(me)
            work, me = me, None                         # _voxel deletes it in any case
            me = _voxel(context, work, voxels)
            info['coverage'] = _coverage(before, _positions(me), _WORK_SIZE / voxels)
            if info['coverage'] < _MIN_COVERAGE:
                raise JobError("Voxels would lose most of the surface: it is too thin or cannot be closed. Use more "
                               "voxels, or the Clean method")
            report = _analyse(me)
        if not report['triangles']:
            raise JobError(f"Nothing is left of '{source.name}' after the fix")
        info.update({key: report[key] for key in ('triangles', 'boundary_edges', 'holes', 'nonmanifold_edges')})
        me.transform(to_work.inverted())
        me.update()

        copy = bpy.data.objects.new(me.name, me)
        copy.retopro.role, copy.retopro.source = 'PREPARED', source
        copy.parent = source                            # both local matrices are the identity: it follows the source
        link_beside(context, copy, source)              # also when the source's first collection is excluded
        context.view_layer.update()
        copy[KEY_SOURCE_KEY] = source_key
        copy[KEY_SHAPE] = shape_text(source)
        copy[KEY_COPY_KEY] = mesh_bridge.fingerprint(context, copy)
        copy[KEY_FIX] = json.dumps(info)
        hide_copy(context, copy)
        return copy
    except Exception:
        if copy is not None:
            _remove_object(copy)
        elif me is not None:
            bpy.data.meshes.remove(me)
        raise


def hide_copy(context, copy) -> None:
    """Out of sight, also after the artist has revealed all hidden objects."""
    copy.hide_render = True
    if mesh_bridge.in_view_layer(context, copy):
        copy.hide_set(True, view_layer=context.view_layer)


def _remove_object(obj) -> None:
    me = obj.data
    bpy.data.objects.remove(obj)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


# -------------------------------------------------------------------------------------------- arrays

def _read(owner, collection: str, name: str, width: int, dtype) -> np.ndarray:
    items = getattr(owner, collection)
    values = np.empty(len(items) * width, dtype)
    items.foreach_get(name, values)
    return values.reshape(-1, width) if width > 1 else values


def _positions(me) -> np.ndarray:
    return _read(me, 'vertices', 'co', 3, np.float32)


def _analyse(me) -> dict:
    me.calc_loop_triangles()
    return diagnose.analyse(_positions(me), _read(me, 'loop_triangles', 'vertices', 3, np.int32))


def _face_labels(me) -> np.ndarray:
    """For every face a number that is the same for all faces of one connected piece."""
    edges = _read(me, 'edges', 'vertices', 2, np.int32)
    label = diagnose.components(len(me.vertices), edges[:, 0], edges[:, 1])
    corners = _read(me, 'loops', 'vertex_index', 1, np.int32)
    return label[corners[_read(me, 'polygons', 'loop_start', 1, np.int32)]]


# -------------------------------------------------------------------------------------------- repair

def _keep_shape_only(me) -> None:
    me.materials.clear()
    for name in [a.name for a in me.attributes if not a.is_required and not a.is_internal]:
        attribute = me.attributes.get(name)
        if attribute is not None:
            me.attributes.remove(attribute)


def _work_matrix(source, me) -> Matrix:
    """From local space to a space with the proportions of the world, centred, with the longest side _WORK_SIZE.

    Distances and voxels then mean the same on every axis of an unevenly scaled object, and at every size."""
    co = _positions(me).astype(np.float64)
    _require_finite(source, co)
    low, high = co.min(0), co.max(0)
    scale = np.array([column.length for column in source.matrix_world.to_3x3().col])
    longest = float(((high - low) * scale).max())
    if longest <= 0.0:
        raise JobError(f"'{source.name}' has no size")
    return (Matrix.Diagonal((*(scale * _WORK_SIZE / longest), 1.0))
            @ Matrix.Translation(-Vector((low + high) / 2)))


def _clean(me, drop_small: bool, max_hole: int = MAX_HOLE_EDGES) -> int:
    """Weld, remove bad and loose geometry, fill holes of up to `max_hole` edges (0 is all), make
    normals consistent. Returns the number of pieces removed."""
    distance = diagnose.WELD * diagnose.diagonal(_positions(me))
    me.validate()                                       # faces that are there twice
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=distance)
        bmesh.ops.dissolve_degenerate(bm, dist=distance, edges=bm.edges)
        _delete_loose(bm)
        bm.to_mesh(me)
        if me.validate():                               # welding laid faces on top of each other
            bm.clear()
            bm.from_mesh(me)
        removed = _delete_small(bm, me) if drop_small else 0
        rim = [e for e in bm.edges if e.is_boundary]
        if rim:
            bmesh.ops.holes_fill(bm, edges=rim, sides=max_hole)
        _delete_loose(bm)
        _make_normals_consistent(bm, me)
        bm.to_mesh(me)
    finally:
        bm.free()
    return removed


def _delete_loose(bm) -> None:
    wires = [e for e in bm.edges if e.is_wire]
    if wires:
        bmesh.ops.delete(bm, geom=wires, context='EDGES')
    points = [v for v in bm.verts if not v.link_edges]
    if points:
        bmesh.ops.delete(bm, geom=points, context='VERTS')


def _delete_small(bm, me) -> int:
    """Delete small pieces from `bm`, whose current state is in `me`."""
    if not len(me.polygons):
        return 0
    label = _face_labels(me)
    small = diagnose.small_islands(label, _read(me, 'polygons', 'area', 1, np.float32))
    if len(small):
        doomed = np.isin(label, small).tolist()
        bmesh.ops.delete(bm, geom=[f for f, gone in zip(bm.faces, doomed) if gone], context='FACES')
        bm.to_mesh(me)
    return len(small)


def _make_normals_consistent(bm, me) -> None:
    """Closed pieces face outward. Open ones keep the side that most of their area had before: on an open surface
    Blender can only guess, and a wrong guess would turn the result against the source it is baked from."""
    bm.to_mesh(me)
    if not len(me.polygons):
        return
    before = _read(me, 'polygon_normals', 'vector', 3, np.float32)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    normal = _read(me, 'polygon_normals', 'vector', 3, np.float32)
    area = _read(me, 'polygons', 'area', 1, np.float32).astype(np.float64)
    label = _face_labels(me)
    labels, index = np.unique(label, return_inverse=True)

    corners = _read(me, 'loops', 'edge_index', 1, np.int32)
    faces_per_edge = np.bincount(corners, minlength=len(me.edges))
    face_of_corner = np.repeat(np.arange(len(me.polygons)), _read(me, 'polygons', 'loop_total', 1, np.int32))
    is_open = np.zeros(len(labels), bool)
    is_open[index[face_of_corner[faces_per_edge[corners] == 1]]] = True

    centre = _read(me, 'polygons', 'center', 3, np.float32).astype(np.float64)
    kept = np.bincount(index, area * np.sign(np.einsum('ij,ij->i', before, normal)))
    volume = np.bincount(index, area * np.einsum('ij,ij->i', centre, normal))
    wrong = np.where(is_open, kept < 0.0, volume < 0.0)
    if wrong.any():
        bmesh.ops.reverse_faces(bm, faces=[f for f, turn in zip(bm.faces, wrong[index].tolist()) if turn])


def _voxel(context, me, voxels: int):
    """Rebuild the surface with the Remesh modifier. Consumes `me`, also when it fails, and returns a new mesh."""
    name = me.name
    obj = bpy.data.objects.new("RetoPro Voxels", me)
    try:
        context.scene.collection.objects.link(obj)
        modifier = obj.modifiers.new("Remesh", 'REMESH')
        modifier.mode = 'VOXEL'
        modifier.voxel_size = _WORK_SIZE / voxels
        modifier.adaptivity = 0.0
        context.view_layer.update()
        try:
            result = mesh_bridge.flatten(context, obj, name)
        except JobError:
            raise JobError("The voxel method found no surface. Use more voxels, or the Clean method") from None
    finally:
        _remove_object(obj)
    result.name = name
    return result


def _face_samples(me, count: int = 20000) -> np.ndarray:
    """Face centres of `me`, picked evenly by area."""
    total = np.cumsum(_read(me, 'polygons', 'area', 1, np.float32).astype(np.float64))
    wanted = (np.arange(count) + 0.5) * (total[-1] / count)
    return _read(me, 'polygons', 'center', 3, np.float32)[np.searchsorted(total, wanted).clip(max=len(total) - 1)]


def _coverage(samples: np.ndarray, co: np.ndarray, voxel: float) -> float:
    """Share of the samples that still have a vertex of the voxel surface nearby."""
    size = 2.0 * voxel
    low = np.minimum(samples.min(0), co.min(0)) - 2.0 * size
    side = int((np.maximum(samples.max(0), co.max(0)) - low).max() / size) + 4
    weights = np.array([side * side, side, 1], np.int64)

    def cells(points):
        return ((points - low) / size).astype(np.int64) @ weights
    filled = np.unique(cells(co))
    around = np.array([(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]) @ weights
    return float(np.isin(cells(samples)[:, None] + around, filled).any(1).mean())
