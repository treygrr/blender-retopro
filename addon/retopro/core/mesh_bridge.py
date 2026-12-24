# SPDX-License-Identifier: GPL-3.0-or-later
"""Moves meshes between Blender and flat arrays. Also used by the child Blenders."""
from __future__ import annotations

import contextlib
import hashlib

import bpy
import numpy as np
from mathutils import Matrix

from .constants import PREVIEW_MODIFIER_NAME
from .job import JobError

# Attribute data type -> (property for foreach_get, values per element, buffer type)
_ATTRIBUTES = {
    'FLOAT': ('value', 1, np.float32), 'FLOAT2': ('vector', 2, np.float32), 'FLOAT_VECTOR': ('vector', 3, np.float32),
    'FLOAT_COLOR': ('color', 4, np.float32), 'BYTE_COLOR': ('color', 4, np.float32),
    'QUATERNION': ('value', 4, np.float32), 'FLOAT4X4': ('value', 16, np.float32),
    'BOOLEAN': ('value', 1, bool), 'INT': ('value', 1, np.int32), 'INT8': ('value', 1, np.int32),
    'INT16_2D': ('value', 2, np.int32), 'INT32_2D': ('value', 2, np.int32),
}


# ------------------------------------------------------------------------------------------- reading

def _get(collection, name: str, width: int, dtype) -> np.ndarray:
    values = np.empty(len(collection) * width, dtype)
    collection.foreach_get(name, values)
    return values


def _positions(me) -> np.ndarray:
    return _get(me.vertices, 'co', 3, np.float32)


def _corner_verts(me) -> np.ndarray:
    layer = me.attributes.get('.corner_vert')           # about 100 times faster than going through the loops
    if layer is not None and len(layer.data) == len(me.loops):
        return _get(layer.data, 'value', 1, np.int32)
    return _get(me.loops, 'vertex_index', 1, np.int32)


def _triangles(me) -> np.ndarray:
    if len(me.loops) == 3 * len(me.polygons):           # nothing to triangulate
        return _corner_verts(me).reshape(-1, 3)
    me.calc_loop_triangles()
    return _get(me.loop_triangles, 'vertices', 3, np.int32).reshape(-1, 3)


def _apply(matrix: Matrix, co: np.ndarray) -> np.ndarray:
    m = np.array(matrix, np.float64)
    return (co.reshape(-1, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]).astype(np.float32)


def in_view_layer(context, obj) -> bool:
    """True when `obj` is in the current view layer, so that hide_set and evaluation work. Accepts None."""
    if obj is None:
        return False
    layer = context.view_layer
    try:
        # view_layer.objects does not know an object that was linked a moment ago. visible_get brings it up to date.
        obj.visible_get(view_layer=layer)
        found = layer.objects.get(obj.name)
        # A name is not an object: a linked object may have the name of a local one, or of one from another library,
        # and the lookup returns only one of them. Then every object of the layer is asked, which is rare.
        return found == obj or (found is not None and any(other == obj for other in layer.objects))
    except ReferenceError:              # the object was removed from the file
        return False


@contextlib.contextmanager
def _evaluated(context, obj, full_multires: bool):
    """The evaluated object. Settings that hide geometry from the evaluation are lifted while it is in use."""
    if not in_view_layer(context, obj):
        raise JobError(f"'{obj.name}' is not in the current view layer")
    restore = []

    def lift(owner, name, value):
        restore.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)

    try:
        if obj.hide_viewport:                           # disabled in viewports: modifiers are not evaluated then
            lift(obj, 'hide_viewport', False)
        for modifier in obj.modifiers if full_multires else ():
            if modifier.type == 'MULTIRES' and modifier.levels < modifier.total_levels:
                lift(modifier, 'levels', modifier.total_levels)
        depsgraph = context.evaluated_depsgraph_get()
        yield obj.evaluated_get(depsgraph), depsgraph
    finally:
        for owner, name, value in reversed(restore):
            setattr(owner, name, value)


def _require_readable(obj) -> None:
    if obj is None or obj.type != 'MESH':
        raise JobError("Pick a mesh object")
    if obj.mode != 'OBJECT':
        raise JobError(f"Switch '{obj.name}' to Object Mode")


def _require_scale(obj, matrix: Matrix) -> None:
    lengths = [column.length for column in matrix.to_3x3().col]
    if min(lengths) <= 1e-7 * max(max(lengths), 1e-30) or matrix.determinant() == 0.0:
        raise JobError(f"'{obj.name}' has a scale of zero on one axis")


def world_triangles(context, obj) -> tuple[np.ndarray, np.ndarray]:
    """Vertices (n, 3) float32 in world space and triangles (m, 3) int32 of the evaluated object."""
    _require_readable(obj)
    with _evaluated(context, obj, full_multires=True) as (evaluated, _depsgraph):
        matrix = evaluated.matrix_world.copy()
        _require_scale(obj, matrix)
        me = evaluated.to_mesh()
        try:
            co, tris = _positions(me), _triangles(me)
        finally:
            evaluated.to_mesh_clear()
    if not len(tris):
        raise JobError(f"'{obj.name}' has no faces")
    if matrix.determinant() < 0.0:                      # mirrored: keep the normals pointing outward
        tris = tris[:, ::-1].copy()
    return _apply(matrix, co), tris


def flatten(context, obj, name: str) -> bpy.types.Mesh:
    """A new mesh with all modifiers applied, in local space, with all its layers."""
    _require_readable(obj)
    with _evaluated(context, obj, full_multires=True) as (evaluated, depsgraph):
        _require_scale(obj, evaluated.matrix_world)
        me = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    if not len(me.polygons):
        bpy.data.meshes.remove(me)
        raise JobError(f"'{obj.name}' has no faces")
    me.name = name
    return me


def set_colorspace(image, name: str) -> None:
    """Give an image the colour space that a bake manifest names: 'sRGB' for colours, anything else for data.

    The names are those of Blender's own OpenColorIO configuration. A studio configuration (the OCIO variable) may
    have neither, and assigning a name it does not know raises. Data needs no name: every configuration has a data
    space. For colours without an 'sRGB' the image keeps what Blender chose when it loaded the file."""
    settings = image.colorspace_settings
    if name == 'sRGB':
        try:
            if settings.name != name:
                settings.name = name
        except TypeError:
            pass
        return
    try:
        if not settings.is_data:
            settings.is_data = True
    except (AttributeError, TypeError):
        try:
            settings.name = name
        except TypeError:
            pass


def carry_object_values(target, obj) -> None:
    """Copy what materials can read from an object besides its mesh: its colour, its pass index and its custom
    properties (Object Info > Color and Object Index, and Attribute nodes of type Object)."""
    target.color = obj.color[:]
    target.pass_index = obj.pass_index
    for key in obj.keys():
        try:
            target[key] = obj[key]
        except (TypeError, ValueError, KeyError):       # a value that cannot be a custom property of its own
            pass


def rigid_matrix(obj) -> Matrix:
    """Location and rotation of `matrix_world` without its scale."""
    location, rotation, _scale = obj.matrix_world.decompose()
    return Matrix.LocRotScale(location, rotation, None)


# ------------------------------------------------------------------------------------------ building

def build_mesh(name: str, co_world, corners, offsets, matrix) -> bpy.types.Mesh:
    """New mesh from world-space arrays, moved into the space of `matrix`."""
    co = np.asarray(co_world, np.float32).reshape(-1, 3)
    corners = np.asarray(corners, np.int32).ravel()
    offsets = np.asarray(offsets, np.int32).ravel()
    sizes = np.diff(offsets)
    # Blender does not check these itself: a wrong index would crash it.
    if (offsets.size < 1 or offsets[0] != 0 or offsets[-1] != corners.size or (sizes.size and sizes.min() < 3)
            or (corners.size and (corners.min() < 0 or corners.max() >= len(co)))):
        raise JobError("The result mesh is damaged")
    if not np.isfinite(co).all():
        raise JobError("The result mesh contains invalid coordinates")
    matrix = Matrix(matrix)
    try:
        inverse = matrix.inverted()
    except ValueError:
        raise JobError("The object has a scale of zero on one axis") from None
    co = _apply(inverse, co)
    if matrix.determinant() < 0.0:                      # reverse the corners of every face
        face = np.repeat(np.arange(sizes.size), sizes)
        corners = corners[offsets[face] + offsets[face + 1] - 1 - np.arange(corners.size)]
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co))
    me.loops.add(corners.size)
    me.polygons.add(sizes.size)
    me.vertices.foreach_set('co', co.ravel())
    me.loops.foreach_set('vertex_index', np.ascontiguousarray(corners))
    me.polygons.foreach_set('loop_start', np.ascontiguousarray(offsets[:-1]))     # loop_total is read-only
    me.update(calc_edges=True)
    if me.validate(verbose=False):
        print("RetoPro: the result mesh needed repair")
    return me


# ------------------------------------------------------------------------------------------- hashing

def _hash_shape(digest, me) -> None:
    for values in (_positions(me), _corner_verts(me), _get(me.polygons, 'loop_start', 1, np.int32)):
        digest.update(len(values).to_bytes(8, 'little'))
        digest.update(values)


# Attributes that say what is selected or hidden in Edit Mode: looking at a mesh changes them, working on it need not.
_VIEW_STATE = ('.select', '.hide', '.vs.', '.es.', '.uv_select')


def work_key(obj) -> str:
    """Hash of everything that work on a mesh object leaves in its data: shape, UV maps, seams, paint and all other
    attributes, shape keys, vertex groups with their weights, and the materials. What is selected or hidden does not
    count. Reads every layer, and the weights vertex by vertex: only for a low-res, and never for draw."""
    slots = [(slot.link, slot.material.name if slot.material else None) for slot in obj.material_slots]
    return f"{obj.data.name}|{_mesh_hash(obj, _VIEW_STATE)}|{hashlib.blake2b(repr(slots).encode()).hexdigest()}"


def mesh_hash(obj) -> str:
    """Hash of everything in the base mesh. For tests that check that the source was not touched."""
    return _mesh_hash(obj, ())


def _mesh_hash(obj, skip: tuple[str, ...]) -> str:
    """`mesh_hash` without the attributes whose name begins with one of `skip`."""
    me = obj.data
    digest = hashlib.blake2b(digest_size=16)
    _hash_shape(digest, me)
    for attribute in sorted(me.attributes, key=lambda a: a.name):
        if skip and attribute.name.startswith(skip):
            continue
        digest.update(f"{attribute.name}|{attribute.data_type}|{attribute.domain}".encode())
        if attribute.data_type == 'STRING':
            digest.update(repr([item.value for item in attribute.data]).encode())
        elif attribute.data_type in _ATTRIBUTES:
            digest.update(_get(attribute.data, *_ATTRIBUTES[attribute.data_type]))
    if me.shape_keys is not None:
        for block in me.shape_keys.key_blocks:
            digest.update(f"{block.name}|{block.value}".encode())
            digest.update(_get(block.data, 'co', 3, np.float32))
    if len(obj.vertex_groups):
        digest.update(repr([g.name for g in obj.vertex_groups]).encode())
        for vertex in me.vertices:
            digest.update(repr([(g.group, g.weight) for g in vertex.groups]).encode())
    digest.update(repr([m.name if m else None for m in me.materials]).encode())
    return digest.hexdigest()


def shading_key(me, modifiers=()) -> str:
    """Hash of what decides the shading normals of a mesh besides its shape: sharp faces, sharp edges and custom
    normals, and with `modifiers` (those of its object) the modifier stack, because Shade Auto Smooth is a modifier
    ("Smooth by Angle"). A tangent-space normal map fits only the normals it was baked with. The preview's own
    subdivision is not counted, and a mesh without other modifiers has the key it has without `modifiers`."""
    digest = hashlib.blake2b(digest_size=16)
    for name in ('sharp_face', 'sharp_edge', 'custom_normal'):
        attribute = me.attributes.get(name)
        if attribute is not None and attribute.data_type in _ATTRIBUTES:
            digest.update(f"{name}|{attribute.data_type}|{attribute.domain}".encode())
            digest.update(_get(attribute.data, *_ATTRIBUTES[attribute.data_type]))
    for modifier in modifiers:
        if modifier.name == PREVIEW_MODIFIER_NAME:
            continue
        group = getattr(modifier, 'node_group', None)
        try:                                            # the inputs of a node group, where Blender keeps them here
            values = sorted((key, repr(_plain(modifier[key]))) for key in modifier.keys())
        except TypeError:
            values = []
        digest.update(repr((modifier.type, modifier.show_viewport, modifier.show_render,
                            group.name if group is not None else '', values)).encode())
    return digest.hexdigest()


def _plain(value):
    """A custom property value as something whose repr says what it holds."""
    if hasattr(value, 'to_list'):
        return value.to_list()
    if hasattr(value, 'to_dict'):
        return value.to_dict()
    return getattr(value, 'name', value)


def _used_slots(me) -> list[int]:
    """Indices of the material slots that at least one face shows."""
    count = len(me.materials)
    if not count:
        return []
    layer = me.attributes.get('material_index')
    if layer is None or layer.domain != 'FACE' or len(layer.data) != len(me.polygons):
        return [0]
    index = np.unique(_get(layer.data, 'value', 1, np.int32))
    return sorted({int(min(max(i, 0), count - 1)) for i in index})        # as Blender shows an index without a slot


def _material_look(material) -> tuple:
    """What a material shows, as far as it can be read cheaply, without its name: its viewport colour, and its nodes
    with their types and the files of their images."""
    if material is None:
        return ()
    tree = material.node_tree
    nodes = sorted((node.bl_idname, getattr(getattr(node, 'image', None), 'filepath', '') or '')
                   for node in tree.nodes) if tree is not None else []
    return tuple(round(v, 5) for v in material.diffuse_color), nodes


def color_key(obj) -> str:
    """Hash of the colour attributes of the base mesh and of the materials that its faces show: what a colour map
    shows, as far as it can be read cheaply. A material counts by its nodes and images, not by its name, and a slot
    that no face uses does not count: renaming a material or adding an empty slot changes no colour. A changed value
    inside a node is not seen."""
    me = obj.data
    digest = hashlib.blake2b(digest_size=16)
    colors = me.color_attributes
    slots = obj.material_slots
    looks = [_material_look(slots[i].material if i < len(slots) else me.materials[i]) for i in _used_slots(me)]
    digest.update(repr((colors.render_color_index, looks)).encode())
    for attribute in sorted(colors, key=lambda a: a.name):
        digest.update(f"{attribute.name}|{attribute.data_type}|{attribute.domain}".encode())
        if attribute.data_type in _ATTRIBUTES:
            digest.update(_get(attribute.data, *_ATTRIBUTES[attribute.data_type]))
    return digest.hexdigest()


def fingerprint(context, obj, *, evaluated: bool = True, uv_layer: str = '') -> str:
    """Answers "is this still the same shape". Not for draw or blocker: it reads the whole mesh.

    Local space, so moving the object changes nothing. The evaluated object is read as `world_triangles` reads it for
    the engine: a Multires sculpt at its highest level, whatever the viewport shows. So sculpting on a level that the
    viewport does not show is a change, and changing only the viewport level is none.
    """
    return _fingerprint(context, obj, evaluated, uv_layer)[0]


def evaluated_shape(context, obj) -> tuple[str, int]:
    """`fingerprint` of the evaluated object and the number of its triangles, from one read of the mesh."""
    return _fingerprint(context, obj, True, '')


def _fingerprint(context, obj, evaluated: bool, uv_layer: str) -> tuple[str, int]:
    digest = hashlib.blake2b(digest_size=16)
    triangles = 0

    def add(me) -> None:
        nonlocal triangles
        _hash_shape(digest, me)
        triangles = len(me.loops) - 2 * len(me.polygons)
        layer = me.uv_layers.get(uv_layer) if uv_layer else None
        if uv_layer:
            digest.update(uv_layer.encode())
        if layer is not None:
            digest.update(_get(layer.uv, 'vector', 2, np.float32))

    if evaluated:
        with _evaluated(context, obj, full_multires=True) as (ob_eval, _depsgraph):
            me = ob_eval.to_mesh()
            try:
                add(me)
            finally:
                ob_eval.to_mesh_clear()
    else:
        add(obj.data)
    return digest.hexdigest(), triangles
